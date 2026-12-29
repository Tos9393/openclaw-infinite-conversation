"""Synthetic data only. No argument, network, gateway or live database needed."""
import hashlib, json, sqlite3, tempfile
from pathlib import Path
import archive as a


def check(ok):
    if not ok:
        raise RuntimeError('Unexpected result')


def demo(folder):
    src, dst = folder / 'source.sqlite', str(folder / 'history.sqlite')
    db = sqlite3.connect(src)
    db.execute('CREATE TABLE transcript_events(session_id, seq, created_at, message_role, navigation_type, navigation_custom_type, event_json, event_zstd, event_utf8_bytes)')
    for sid, seq, text in [('sample',0,'header'), ('sample',1,'orchard'), ('sample',3,'apricot'), ('sample',4,'retained'), ('other',1,'unrelated')]:
        body = json.dumps({'message': {'role':'user', 'content':text}})
        z = a.zstandard.ZstdCompressor().compress(body.encode()) if seq == 3 and a.zstandard else None
        db.execute('INSERT INTO transcript_events VALUES (?,?,?,?,?,?,?,?,?)', (sid,seq,seq*1000,'user',None,None,None if z else body,z,len(body)))
    db.commit()
    db.close()
    original = hashlib.sha256(src.read_bytes()).digest()
    con = a.ro(src)
    cut = a.choose_cut(con,'sample',1,None)
    check(cut == 4)
    check(a.build_archive(src,'sample',cut,dst,'demo','example') == 2)
    check(a.archive_missing(dst,con,'sample',cut) == ([],0,0))
    check(a.archive_mismatches(dst,con,'sample',cut) == 0)
    for word, expected in [('orchard',[1]), ('apricot',[3]), ('header',[]), ('unrelated',[]), ('retained',[])]:
        check([row[0] for row in a.search(dst,word,10,0)] == expected)
    try:
        a.build_archive(src,'sample',cut,dst,'demo','example')
    except a.Abort:
        pass
    else:
        raise RuntimeError('Overwrite not blocked')
    # Corrupt only the temporary synthetic archive to exercise the guards.
    tmp = sqlite3.connect(dst)
    tmp.execute("UPDATE events SET body='wrong' WHERE seq=1")
    tmp.commit()
    check(a.archive_mismatches(dst,con,'sample',cut) == 1)
    tmp.execute('DELETE FROM events WHERE seq=3')
    tmp.commit()
    tmp.close()
    check(a.archive_missing(dst,con,'sample',cut) == ([3],1,0))
    con.close()
    check(hashlib.sha256(src.read_bytes()).digest() == original)
    print('PASS: isolated archive, lookup, no overwrite, mismatch and omission detected, source unchanged. zstd:',bool(a.zstandard))

if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder:
        demo(Path(folder))
