# Offline rotation: source excerpt, not a command

These functions document the original schema-specific transaction and backup. The host checks are replaced by an unconditional stop; do not remove it. Build your own offline adapter only after the checks in skill/SKILL.md. Imports from archive.py plus datetime as dt, uuid and standard library modules are assumed.

```python
def msk(ms):
    return dt.datetime.fromtimestamp(ms / 1000).strftime('%d.%m.%Y %H:%M') if ms else None

def rw(path):
    con = sqlite3.connect(path, timeout=300, isolation_level=None)
    con.execute('pragma foreign_keys=off')
    return con

def sid_of(con, session_key):
    row = con.execute('select current_session_id from session_nodes where session_key=?', (session_key,)).fetchone()
    if not row or not row[0]:
        raise Abort('нет сессии с ключом %s' % session_key)
    return row[0]

def header_of(con, sid):
    rows = con.execute('select seq, event_json from transcript_events where session_id=? and event_json like \'{"type":"session"%\' order by seq', (sid,)).fetchall()
    if not rows:
        return None
    if len(rows) > 1:
        raise Abort('в транскрипте %d заголовка session — нужно разбираться вручную' % len(rows))
    try:
        ver = json.loads(rows[0][1]).get('version')
    except ValueError:
        ver = None
    return (rows[0][0], ver)

def head_stats(con, sid, cut):
    return con.execute('select count(*), coalesce(sum(coalesce(event_utf8_bytes,length(event_json))),0), min(created_at), max(created_at) from transcript_events where session_id=? and seq>0 and seq<?', (sid, cut)).fetchone()

def tail_stats(con, sid, cut):
    return con.execute('select count(*), coalesce(sum(coalesce(event_utf8_bytes,length(event_json))),0), min(created_at), max(created_at) from transcript_events where session_id=? and seq>=?', (sid, cut)).fetchone()

def stats_text(con, sid, cut):
    h = head_stats(con, sid, cut)
    t = tail_stats(con, sid, cut)
    return 'граница seq=%d | остаётся %d соб. / %.1f МБ (%s → %s) | в архив %d соб. / %.1f МБ (%s → %s)' % (cut, t[0] + 1, t[1] / 1048576.0, msk(t[2]), msk(t[3]), h[0], h[1] / 1048576.0, msk(h[2]), msk(h[3]))

def verify(con, sid, strict=False):
    bad = []
    hdr = header_of(con, sid)
    if not hdr:
        bad.append('нет заголовка сессии {type:session,version:3}')
    elif (hdr[1] or 1) < 3:
        bad.append('заголовок версии %s < 3' % hdr[1])
    elif hdr[0] != con.execute('select min(seq) from transcript_events where session_id=?', (sid,)).fetchone()[0]:
        bad.append('заголовок не является первым событием')
    checks = [('событий без identity', 'select count(*) from transcript_events e where e.session_id=? and not exists (select 1 from transcript_event_identities i where i.session_id=e.session_id and i.seq=e.seq)'), ('identity без события', 'select count(*) from transcript_event_identities i where i.session_id=? and not exists (select 1 from transcript_events e where e.session_id=i.session_id and e.seq=i.seq)'), ('active без события', 'select count(*) from session_transcript_active_events a where a.session_id=? and not exists (select 1 from transcript_events e where e.session_id=a.session_id and e.seq=a.event_seq)'), ('событий без active (кроме заголовка)', 'select count(*) from transcript_events e where e.session_id=? and e.seq>0 and not exists (select 1 from session_transcript_active_events a where a.session_id=e.session_id and a.event_seq=e.seq)'), ('facts без active', 'select count(*) from session_transcript_active_event_facts f where f.session_id=? and not exists (select 1 from session_transcript_active_events a where a.session_id=f.session_id and a.event_seq=f.seq)'), ('fts_rows без identity', 'select count(*) from session_transcript_fts_rows r where r.session_id=? and not exists (select 1 from transcript_event_identities i where i.session_id=r.session_id and i.event_id=r.message_id)'), ('fts-строк без записи в fts_rows', 'select count(*) from session_transcript_fts where session_transcript_fts.session_id=? and session_transcript_fts.rowid not in (select id from session_transcript_fts_rows where session_id=?)'), ('записей fts_rows без fts-строки', 'select count(*) from session_transcript_fts_rows r where r.session_id=? and not exists (select 1 from session_transcript_fts where rowid=r.id and session_transcript_fts.session_id=r.session_id)'), ('дыр в active_position', 'select (select max(active_position) from session_transcript_active_events where session_id=?) - (select count(*) from session_transcript_active_events where session_id=?) + 1 + (select count(*) from session_transcript_active_events where session_id=? and active_position=0) - 1'), ('дыр в message_position', 'select (select coalesce(max(message_position),-1) from session_transcript_active_events where session_id=?) - (select count(*) from session_transcript_active_events where session_id=? and message_position is not null) + 1')]
    for what, sql in checks:
        n = con.execute(sql, (sid,) * sql.count('?')).fetchone()[0]
        if n:
            bad.append('%s: %d' % (what, n))
    st = con.execute('select indexed_seq, leaf_event_id, needs_rebuild, active_event_count, active_message_count from session_transcript_index_state where session_id=?', (sid,)).fetchone()
    if not st:
        bad.append('нет строки session_transcript_index_state')
    else:
        maxseq = con.execute('select max(seq) from transcript_events where session_id=?', (sid,)).fetchone()[0]
        n_act = con.execute('select count(*) from session_transcript_active_events where session_id=?', (sid,)).fetchone()[0]
        n_msg = con.execute('select count(*) from session_transcript_active_events where session_id=? and message_position is not null', (sid,)).fetchone()[0]
        leaf_ok = con.execute('select count(*) from transcript_event_identities where session_id=? and event_id=?', (sid, st[1])).fetchone()[0] if st[1] else 0
        if st[0] != maxseq:
            bad.append('indexed_seq %s != max(seq) %s' % (st[0], maxseq))
        if not leaf_ok:
            bad.append('leaf_event_id не указывает на существующее событие')
        if st[2]:
            bad.append('needs_rebuild=%s' % st[2])
        if st[3] != n_act:
            bad.append('active_event_count %s != %s' % (st[3], n_act))
        if st[4] != n_msg:
            bad.append('active_message_count %s != %s' % (st[4], n_msg))
    wm = con.execute('select generation from transcript_rewrite_watermarks where session_id=?', (sid,)).fetchone()
    if not wm or len(wm[0]) != 32 or any((c not in '0123456789abcdef' for c in wm[0])):
        bad.append('generation отсутствует или не в формате 32 hex')
    row = con.execute('select row_transcript_json from session_windows where session_id=?', (sid,)).fetchone()
    try:
        idx = json.loads(row[0]).get('indexedSeq') if row and row[0] else None
    except ValueError:
        idx = None
    if st and idx is not None and (idx != st[0]):
        if strict:
            bad.append('row_transcript_json.indexedSeq %s != indexed_seq %s' % (idx, st[0]))
        else:
            print('заметка: row_transcript_json.indexedSeq %s отстаёт от indexed_seq %s — живая запись шлюза, не ошибка' % (idx, st[0]))
    return bad

def post_checks(con, sid):
    out = {}
    out['quick_check'] = con.execute('pragma quick_check').fetchone()[0]
    fk = con.execute('pragma foreign_key_check').fetchall()
    out['foreign_key_check'] = 'ok' if not fk else '%d нарушений' % len(fk)
    try:
        con.execute("insert into session_transcript_fts(session_transcript_fts, rank) values('integrity-check', 1)")
        out['fts_integrity'] = 'ok'
    except sqlite3.Error as exc:
        out['fts_integrity'] = 'ОШИБКА: %s' % exc
    return out

def copy_db(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    s = ro(src)
    d = sqlite3.connect(dst)
    try:
        s.backup(d)
        ok = d.execute('pragma quick_check').fetchone()[0]
    finally:
        d.close()
        s.close()
    if ok != 'ok':
        raise Abort('копия не прошла quick_check: %s' % ok)
    return os.path.getsize(dst)

def cmd_trim(args):
    if not os.path.exists(args.db):
        raise Abort('нет файла: %s' % args.db)
    # Site-specific ownership, exclusive offline access and approval gates omitted.
    raise Abort('Reference only: no host adapter. Never run against a live database.')
    con = rw(args.db)
    if con.execute('pragma foreign_keys').fetchone()[0]:
        raise Abort('foreign_keys включён: каскады удалят лишнее')
    sid = sid_of(con, args.session_key)
    hdr = header_of(con, sid)
    if not hdr or (hdr[1] or 1) < 3 or hdr[0] >= args.cut_seq:
        raise Abort('заголовок сессии отсутствует, старой версии или попадает под обрезку: %s' % (hdr,))
    missing, n_missing, n_extra = archive_missing(args.archive, con, sid, args.cut_seq)
    if missing:
        raise Abort('архив не покрывает голову: нет %d seq (первый %s); обрезка отменена' % (len(missing), missing[:5]))
    n_diff = archive_mismatches(args.archive, con, sid, args.cut_seq)
    if n_diff:
        raise Abort('архив расходится с живой головой в %d записях (живая база менялась после сбора архива); обрезка отменена' % n_diff)
    print('архив покрывает голову: не хватает %d, лишних %d, расхождений по содержимому %d' % (n_missing, n_extra, n_diff))
    print('до:  ' + stats_text(con, sid, args.cut_seq))
    old_gen = con.execute('select generation from transcript_rewrite_watermarks where session_id=?', (sid,)).fetchone()
    t0 = time.time()
    con.execute('begin immediate')
    try:
        links = con.execute('select child.seq, child.event_id, child.parent_id, e.event_json,\n                                  f.dependency_navigation_json, e.navigation_json\n            from transcript_event_identities child\n            join transcript_event_identities parent on parent.session_id=child.session_id and parent.event_id=child.parent_id\n            join transcript_events e on e.session_id=child.session_id and e.seq=child.seq\n            left join session_transcript_active_event_facts f on f.session_id=child.session_id and f.seq=child.seq\n            where child.session_id=? and child.seq>=? and parent.seq>0 and parent.seq<?', (sid, args.cut_seq, args.cut_seq)).fetchall()
        for seq, eid, old_parent, body, fact, nav in links:
            if seq != args.cut_seq or not body or (not fact) or (nav is not None):
                raise Abort('неподдерживаемая ссылка через границу: seq=%s' % seq)
            entry, dependency = (json.loads(body), json.loads(fact))
            if not isinstance(entry, dict) or entry.get('id') != eid or entry.get('parentId') != old_parent:
                raise Abort('неподдерживаемая форма записи на границе: seq=%s (event_json)' % seq)
            if isinstance(dependency, dict) and dependency:
                if dependency.get('id') not in (None, eid) or dependency.get('parentId') not in (None, old_parent):
                    raise Abort('неподдерживаемая форма зависимости на границе: seq=%s' % seq)
                if 'parentId' in dependency:
                    dependency['parentId'] = None
            else:
                dependency = {}
            entry['parentId'] = None
            payload = json.dumps(entry, ensure_ascii=False, separators=(',', ':'))
            size = len(payload.encode('utf-8'))
            con.execute('update transcript_events set event_json=?, event_utf8_bytes=? where session_id=? and seq=?', (payload, size, sid, seq))
            con.execute('update transcript_event_identities set parent_id=NULL where session_id=? and seq=?', (sid, seq))
            con.execute('update session_transcript_active_event_facts set dependency_navigation_json=?, serialized_bytes=? where session_id=? and seq=?', (json.dumps(dependency, ensure_ascii=False, separators=(',', ':')), size, sid, seq))
        print('согласовано ссылок parentId на границе: %d' % len(links))
        n_fts = con.execute('delete from session_transcript_fts_rows where session_id=? and message_id in (select event_id from transcript_event_identities where session_id=? and seq>0 and seq<?)', (sid, sid, args.cut_seq)).rowcount
        n_facts = con.execute('delete from session_transcript_active_event_facts where session_id=? and seq>0 and seq<?', (sid, args.cut_seq)).rowcount
        n_act_head = con.execute('select count(*) from session_transcript_active_events where session_id=? and event_seq>0 and event_seq<?', (sid, args.cut_seq)).fetchone()[0]
        active = con.execute('select event_seq, message_position is not null, context_eligible from session_transcript_active_events where session_id=? and event_seq>=? order by event_seq', (sid, args.cut_seq)).fetchall()
        con.execute('delete from session_transcript_active_events where session_id=?', (sid,))
        pos = mpos = 0
        data = []
        for seq, is_msg, elig in active:
            data.append((sid, pos, seq, mpos if is_msg else None, elig))
            pos += 1
            if is_msg:
                mpos += 1
        con.executemany('insert into session_transcript_active_events(session_id,active_position,event_seq,message_position,context_eligible) values(?,?,?,?,?)', data)
        n_ident = con.execute('delete from transcript_event_identities where session_id=? and seq>0 and seq<?', (sid, args.cut_seq)).rowcount
        n_ev = con.execute('delete from transcript_events where session_id=? and seq>0 and seq<?', (sid, args.cut_seq)).rowcount
        n_orph = con.execute('delete from session_transcript_fts_rows where session_id=? and message_id not in (select event_id from transcript_event_identities where session_id=?)', (sid, sid)).rowcount
        indexed = con.execute('select max(seq) from transcript_events where session_id=?', (sid,)).fetchone()[0]
        leaf = con.execute('select event_id from transcript_event_identities where session_id=? order by seq desc limit 1', (sid,)).fetchone()[0]
        now = int(time.time() * 1000)
        con.execute('insert into session_transcript_index_state(session_id,indexed_seq,leaf_event_id,needs_rebuild,active_event_count,active_message_count,updated_at) values(?,?,?,0,?,?,?) on conflict(session_id) do update set indexed_seq=excluded.indexed_seq, leaf_event_id=excluded.leaf_event_id, needs_rebuild=0, active_event_count=excluded.active_event_count, active_message_count=excluded.active_message_count, updated_at=excluded.updated_at', (sid, indexed, leaf, pos, mpos, now))
        new_gen = uuid.uuid4().hex
        con.execute('insert into transcript_rewrite_watermarks(session_id,generation,updated_at) values(?,?,?) on conflict(session_id) do update set generation=excluded.generation, updated_at=excluded.updated_at', (sid, new_gen, now))
        row = con.execute('select row_transcript_json from session_windows where session_id=?', (sid,)).fetchone()
        if row and row[0]:
            try:
                j = json.loads(row[0])
            except ValueError:
                j = None
            if isinstance(j, dict) and 'indexedSeq' in j:
                j['indexedSeq'] = indexed
                con.execute('update session_windows set row_transcript_json=? where session_id=?', (json.dumps(j, ensure_ascii=False, separators=(',', ':')), sid))
        problems = verify(con, sid, strict=True)
        if problems:
            con.execute('rollback')
            raise Abort('после правок не сходится — ROLLBACK: ' + '; '.join(problems))
        con.execute('commit')
    except Exception:
        try:
            con.execute('rollback')
        except sqlite3.Error:
            pass
        raise
    print('удалено: событий %d, identities %d, active %d, facts %d, fts_rows %d (+сирот %d) за %.1f с' % (n_ev, n_ident, n_act_head, n_facts, n_fts, n_orph, time.time() - t0))
    before = os.path.getsize(args.db)
    con.execute('pragma wal_checkpoint(truncate)')
    t1 = time.time()
    con.execute('vacuum')
    after = os.path.getsize(args.db)
    print('vacuum: %.1f → %.1f МБ за %.1f с' % (before / 1048576.0, after / 1048576.0, time.time() - t1))
    problems = verify(con, sid, strict=True)
    first = con.execute('select min(seq) from transcript_events where session_id=? and seq>0', (sid,)).fetchone()[0]
    print('после: ' + stats_text(con, sid, first))
    print('generation: %s → %s' % (old_gen[0] if old_gen else None, new_gen))
    print('инварианты: ' + ('ВСЕ СХОДИТСЯ' if not problems else 'ПРОБЛЕМЫ: ' + '; '.join(problems)))
    results = post_checks(con, sid)
    for k, v in results.items():
        print('  %s: %s' % (k, v))
    con.close()
    return 0 if not problems and all((v == 'ok' for v in results.values())) else 1
```
