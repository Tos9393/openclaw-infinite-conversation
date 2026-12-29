"""Extracted offline archive and search routines. See README before adapting."""
import os, json, sqlite3, time, hashlib
from pathlib import Path
try:
    import zstandard
except ImportError:
    zstandard = None

def ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)

class Abort(Exception):
    pass

def choose_cut(con, sid, keep_events, target_mb):
    rows = [(s, b or 0) for s, b in con.execute('select seq, coalesce(event_utf8_bytes,length(event_json)) from transcript_events where session_id=? and seq>0 order by seq', (sid,))]
    if not rows:
        raise Abort('в транскрипте нет событий, кроме заголовка')
    if target_mb:
        acc, cut = (0, rows[0][0])
        for s, b in reversed(rows):
            if acc + b > target_mb * 1048576:
                break
            acc += b
            cut = s
        return cut
    return rows[-min(keep_events, len(rows))][0]

def decompress_body(event_json, event_zstd):
    if event_json is not None:
        return event_json
    if event_zstd is None:
        return None
    if zstandard is None:
        raise Abort('события в event_zstd, а модуль zstandard не установлен')
    return zstandard.ZstdDecompressor().decompressobj().decompress(bytes(event_zstd)).decode('utf-8')

def build_archive(src, sid, cut, out, label, agent):
    if os.path.exists(out):
        raise Abort('файл уже есть: %s' % out)
    con = ro(src)
    rows = con.execute('select seq, created_at, message_role, navigation_type, navigation_custom_type, event_json, event_zstd from transcript_events where session_id=? and seq>0 and seq<? order by seq', (sid, cut)).fetchall()
    first, last, total_bytes = con.execute('select min(created_at), max(created_at), sum(coalesce(event_utf8_bytes,length(event_json))) from transcript_events where session_id=? and seq>0 and seq<?', (sid, cut)).fetchone()
    con.close()
    if not rows:
        raise Abort('архивировать нечего')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    a = sqlite3.connect(out)
    a.execute('pragma journal_mode=delete')
    a.execute('pragma synchronous=full')
    a.execute('create table meta(key text primary key, value text)')
    a.execute('create table events(seq integer primary key, created_at integer, role text, nav_type text, nav_custom_type text, body text)')
    t0 = time.time()
    a.executemany('insert into events values(?,?,?,?,?,?)', [(seq, ts, role, nav, navc, decompress_body(js, z)) for seq, ts, role, nav, navc, js, z in rows])
    a.execute("create virtual table fts using fts5(body, content='events', content_rowid='seq', tokenize='unicode61')")
    a.execute("insert into fts(fts) values('rebuild')")
    meta = {'source_agent': agent, 'source_session_id': sid, 'cutoff_seq': cut, 'event_count': len(rows), 'first_created_at': first, 'last_created_at': last, 'source_bytes': total_bytes, 'built_at': int(time.time() * 1000), 'label': label, 'header_kept_in_live_db': True}
    a.executemany('insert into meta values(?,?)', [(k, json.dumps(v)) for k, v in meta.items()])
    a.commit()
    a.execute('vacuum')
    a.close()
    print('архив: %s — %d соб., %.1f МБ исходника → %.1f МБ на диске, %.1f с' % (out, len(rows), (total_bytes or 0) / 1048576.0, os.path.getsize(out) / 1048576.0, time.time() - t0))
    return len(rows)

def archive_mismatches(archive_path, con_src, sid, cut):
    a = ro(archive_path)
    have = {r[0]: r[1:] for r in a.execute('select seq, created_at, role, nav_type, nav_custom_type, body from events')}
    a.close()
    bad = 0
    for seq, ts, role, nav, navc, js, z in con_src.execute('select seq, created_at, message_role, navigation_type, navigation_custom_type, event_json, event_zstd from transcript_events where session_id=? and seq>0 and seq<? order by seq', (sid, cut)):
        row = have.get(seq)
        if row is None or row != (ts, role, nav, navc, decompress_body(js, z)):
            bad += 1
    return bad

def archive_missing(archive_path, con_src, sid, cut):
    a = ro(archive_path)
    have = {r[0] for r in a.execute('select seq from events')}
    a.close()
    need = {r[0] for r in con_src.execute('select seq from transcript_events where session_id=? and seq>0 and seq<?', (sid, cut))}
    return (sorted(need - have), len(need - have), len(have - need))
def fts_query(q):
    words = [w for w in ''.join((c if c.isalnum() or c.isspace() else ' ' for c in q)).split() if w]
    if not words:
        return (None, None)
    strict = ' '.join(('"%s"' % w for w in words))
    loose = ' OR '.join(('"%s"' % w for w in words))
    return (strict, loose)

def extract_text(body):
    try:
        d = json.loads(body)
    except (ValueError, TypeError):
        return (None, body)
    msg = d.get('message') or {}
    if not isinstance(msg, dict):
        return (None, body)
    role = msg.get('role') or d.get('message_role')
    content = msg.get('content')
    parts = []
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                t = item.get('text') or item.get('content')
                if isinstance(t, str):
                    parts.append(t)
            elif isinstance(item, str):
                parts.append(item)
    elif isinstance(content, dict):
        t = content.get('text')
        if isinstance(t, str):
            parts.append(t)
    text = '\n'.join((p for p in parts if p)).strip()
    if not text:
        for key in ('text', 'content', 'summary'):
            v = d.get(key) or msg.get(key)
            if isinstance(v, str) and v.strip():
                return (role, v)
        return (role, '')
    return (role, text)

def _unpack(body):
    if isinstance(body, (bytes, bytearray, memoryview)):
        b = bytes(body)
        if b[:4] == b'(\xb5/\xfd':
            try:
                import zstandard
                b = zstandard.ZstdDecompressor().decompress(b, max_output_size=64 * 1024 * 1024)
            except Exception:
                return ''
        return b.decode('utf-8', 'replace')
    return body

def _as_text(text):
    if isinstance(text, bytes):
        return text.decode('utf-8', 'replace')
    if text is None or isinstance(text, str):
        return text
    return json.dumps(text, ensure_ascii=False)

def event_key(ts, role, body):
    text = extract_text(_unpack(body))[1]
    return (ts, role, hashlib.md5(text.encode('utf-8', 'replace')).hexdigest() if text else '')

def search(path, query, limit, context, seen=None, stats=None):
    strict, loose = fts_query(query)
    if not strict:
        return []
    con = ro(path)
    try:
        for expr in (strict, loose):
            try:
                cur = con.execute('select e.seq, e.created_at, e.role, e.body\n                       from fts f join events e on e.seq = f.rowid\n                       where fts match ? order by e.created_at desc', (expr,))
            except sqlite3.Error:
                continue
            rows = []
            for seq, ts, role, body in cur:
                if seen is not None:
                    key = event_key(ts, role, body)
                    if key in seen:
                        if stats is not None:
                            stats['dups'] += 1
                        continue
                    seen.add(key)
                rows.append((seq, ts, role, body))
                if len(rows) >= limit:
                    break
            if rows:
                return rows
        return []
    finally:
        con.close()
