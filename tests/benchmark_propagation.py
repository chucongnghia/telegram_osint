"""Manual 100k-row migration benchmark; writes a synthetic database only in /tmp.

Run from the checkout: python3 tests/benchmark_propagation.py
Every 154-character message is distinct; the reported duration includes schema
creation, batched backfill, indexes, version update and commit, excluding seeding.
"""
import json
from pathlib import Path
import sys
import tempfile
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from telegram_demo.storage import Database, search_text

# Every message has a different alphabetic suffix: no repeated-text cache shortcut.
def suffix(i):
    value = ''
    for _ in range(6):
        value += chr(97 + i % 26)
        i //= 26
    return value

def main():
    root = Path(tempfile.mkdtemp(prefix='spread-backfill-', dir='/tmp'))
    path = root / 'synthetic.sqlite3'
    base = ('Thông báo về hoạt động cộng đồng trong tuần này và các thông tin chi tiết '
            'được chia sẻ cho mọi người theo dõi để cùng chuẩn bị tốt cho chương trình ')
    with Database(path) as db:
        db.save_payload({'posts': [{'channel':'benchmark', 'chat_id':10, 'peer_type':'channel',
            'message_id':1, 'text':'seed'}]})
        db.conn.execute('DELETE FROM messages')
        def rows():
            for i in range(100000):
                text = base + suffix(i)
                yield (1,str(i),text,search_text(text),'2026-12-01T00:00:00Z',json.dumps({'text':text}))
        db.conn.executemany('INSERT INTO messages(entity_id,message_id,text,search_text,posted_at,record_json) VALUES(?,?,?,?,?,?)', rows())
        db.conn.commit()
        db.conn.executescript('DROP TABLE message_fingerprints; DROP TABLE message_forwards; PRAGMA user_version=10;')
    started = time.perf_counter()
    with Database(path) as db:
        elapsed = time.perf_counter() - started
        count = db.conn.execute('SELECT COUNT(*) FROM message_fingerprints').fetchone()[0]
        unique = db.conn.execute('SELECT COUNT(DISTINCT exact_sha256) FROM message_fingerprints').fetchone()[0]
    print(json.dumps({'database':str(path),'rows':count,'unique_texts':unique,'raw_text_chars':len(base)+6,
        'migration_seconds':round(elapsed,3),'rows_per_second':round(count/elapsed),'schema_version':11},indent=2),flush=True)


if __name__ == '__main__':
    main()
