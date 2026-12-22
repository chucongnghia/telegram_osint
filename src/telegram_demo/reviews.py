"""Human review validation and queries shared by storage and read-only clients."""
from __future__ import annotations

import hashlib

from . import incitement

STATUSES = ('confirmed', 'false_positive', 'needs_more_info', 'escalated', 'dismissed')

REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS message_reviews (
    id INTEGER PRIMARY KEY,
    message_row_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('confirmed','false_positive','needs_more_info','escalated','dismissed')),
    label TEXT,
    flag INTEGER CHECK(flag IS NULL OR flag IN (0,1)),
    note TEXT NOT NULL DEFAULT '' CHECK(length(note)<=2000),
    reviewer TEXT NOT NULL CHECK(length(reviewer) BETWEEN 1 AND 64),
    created_at TEXT NOT NULL,
    heuristic_score INTEGER, heuristic_category TEXT, analyzer_version TEXT,
    jev_label TEXT, text_sha256 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_message_reviews_message ON message_reviews(message_row_id,id);
"""


def supported(conn):
    return (conn.execute('PRAGMA user_version').fetchone()[0] >= 8 and
            conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='message_reviews'").fetchone() is not None)


def positive_id(value, name='message_row_id'):
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise ValueError(f'{name} phải là số nguyên dương hợp lệ')
    return value


def validate_review(*, status, label=None, flag=None, note='', reviewer):
    if not isinstance(status, str) or status not in STATUSES:
        raise ValueError('Trạng thái duyệt không hợp lệ')
    if label is not None and (not isinstance(label, str) or label not in incitement.LABELS):
        raise ValueError('Nhãn duyệt phải thuộc incitement.LABELS')
    if flag is not None and (type(flag) not in (int, bool) or flag not in (0, 1)):
        raise ValueError('Cờ duyệt phải là 0/1 hoặc true/false')
    if not isinstance(note, str) or len(note) > 2000 or '\x00' in note:
        raise ValueError('Ghi chú duyệt phải là chuỗi tối đa 2000 ký tự, không chứa NUL')
    if (not isinstance(reviewer, str) or not 1 <= len(reviewer) <= 64 or
            not reviewer.strip() or any(ord(c) < 32 or ord(c) == 127 for c in reviewer)):
        raise ValueError('Người duyệt phải là chuỗi từ 1 đến 64 ký tự, không chứa ký tự điều khiển')
    return reviewer.strip()


def history(conn, message_row_id):
    positive_id(message_row_id)
    return [dict(row) for row in conn.execute(
        'SELECT * FROM message_reviews WHERE message_row_id=? ORDER BY id DESC', (message_row_id,))]


def current_reviews(conn, message_ids, *, include_stale=False):
    if not message_ids or not supported(conn):
        return {}
    placeholders = ','.join('?' for _ in message_ids)
    rows = conn.execute(f"""
        SELECT r.*,m.text AS current_text FROM message_reviews r JOIN messages m ON m.id=r.message_row_id WHERE r.message_row_id IN ({placeholders})
        AND r.id=(SELECT MAX(r2.id) FROM message_reviews r2 WHERE r2.message_row_id=r.message_row_id)
        """, message_ids)
    result = {}
    for raw in rows:
        row = dict(raw)
        text = row.pop('current_text')
        if include_stale:
            row['stale'] = row['text_sha256'] != hashlib.sha256(text.encode()).hexdigest()
        result[row['message_row_id']] = row
    return result


#: Canonical heuristic category of the latest analysis ``a``: prefer analysis keys,
#: as analyzer.analysis_category does; older snapshots may have only a display name.
HEURISTIC_CATEGORY_SQL = """CASE WHEN json_valid(a.analysis_json) THEN
        COALESCE(json_extract(a.analysis_json,'$.incitement_category'),
                 json_extract(a.analysis_json,'$.scam_category'),a.category)
        ELSE a.category END"""


def _joins(conn, *, classifications=True):
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    joins = """ FROM messages m
        LEFT JOIN analyses a ON a.message_id=m.id AND a.run_id=(
            SELECT MAX(a2.run_id) FROM analyses a2 WHERE a2.message_id=m.id)"""
    columns = {row[1] for row in conn.execute('PRAGMA table_info(analyses)')}
    if not columns:
        joins = ' FROM messages m LEFT JOIN (SELECT NULL AS score,NULL AS category,NULL AS analysis_json) a ON 0'
    elif 'analysis_json' not in columns:
        joins = joins.replace('LEFT JOIN analyses a', 'LEFT JOIN (SELECT *,NULL AS analysis_json FROM analyses) a')
    if classifications and 'message_classifications' in tables:
        joins += """ LEFT JOIN message_classifications c ON c.id=(
            SELECT MAX(c2.id) FROM message_classifications c2 WHERE c2.message_row_id=m.id)"""
    return joins, 'message_classifications' in tables


def _heuristic_flagged():
    labels = sorted(label for label in incitement.LABELS
                    if incitement.is_flagged(incitement.THRESHOLD_SUSPICIOUS, label))
    categories = labels + [incitement.LABELS_VI[label] for label in labels]
    category = HEURISTIC_CATEGORY_SQL
    sql = '(a.score>=? AND (' + category + ') IN (' + ','.join('?' for _ in categories) + '))'
    args = [incitement.THRESHOLD_SUSPICIOUS, *categories]
    return sql, args


def _jev_flagged(has_classifications):
    labels = sorted(incitement.FLAGGED_LABELS)
    return (('c.label IN (' + ','.join('?' for _ in labels) + ')', labels)
            if has_classifications else ('0', []))


def _flagged(has_classifications):
    heuristic, args = _heuristic_flagged()
    jev, labels = _jev_flagged(has_classifications)
    return f'({heuristic} OR {jev})', args + labels


def flagged_counts(conn):
    """Same latest machine decisions as the queue, including reviewed messages.

    Breakdowns overlap: a message can be flagged by both heuristic and Jev.
    As in the queue, the latest Jev label is used regardless of input staleness.
    """
    joins, has_classifications = _joins(conn)
    expressions, args = [], []
    for name, (sql, values) in (
            ('flagged', _flagged(has_classifications)),
            ('flagged_heuristic', _heuristic_flagged()),
            ('flagged_jev', _jev_flagged(has_classifications))):
        expressions.append(f'COALESCE(SUM(CASE WHEN {sql} THEN 1 ELSE 0 END),0) AS {name}')
        args.extend(values)
    row = conn.execute('SELECT ' + ','.join(expressions) + joins, args).fetchone()
    return dict(zip(('flagged', 'flagged_heuristic', 'flagged_jev'), row))


def queue_query(conn, *, status='pending', entity_id=None, min_score=None):
    """Return message IDs, usable as a subquery by any message presentation layer."""
    if not isinstance(status, str) or status not in ('pending', 'all', *STATUSES):
        raise ValueError('Trạng thái hàng đợi không hợp lệ')
    if entity_id is not None:
        positive_id(entity_id, 'entity_id')
    if min_score is not None and (type(min_score) is not int or not 0 <= min_score <= 100):
        raise ValueError('Điểm tối thiểu phải là số nguyên từ 0 đến 100')
    joins, has_classifications = _joins(conn)
    available = supported(conn)
    where, args = [], []
    if available:
        joins += """ LEFT JOIN message_reviews r ON r.id=(
            SELECT MAX(r2.id) FROM message_reviews r2 WHERE r2.message_row_id=m.id)"""
    if status == 'pending':
        flagged, flags = _flagged(has_classifications)
        where.append(flagged)
        args.extend(flags)
        if available:
            where.append('r.id IS NULL')
    elif status != 'all':
        where.append('r.status=?' if available else '0')
        if available:
            args.append(status)
    if entity_id is not None:
        where.append('m.entity_id=?')
        args.append(entity_id)
    if min_score is not None:
        where.append('a.score>=?')
        args.append(min_score)
    return 'SELECT m.id' + joins + (' WHERE ' + ' AND '.join(where) if where else ''), args


def queue_order(order):
    if order == 'score':
        return 'a.score DESC,m.posted_at DESC,m.id DESC'
    if order == 'recent':
        return 'COALESCE(m.posted_at,m.collected_at) DESC,m.id DESC'
    raise ValueError('Thứ tự hàng đợi phải là score hoặc recent')


def pagination(limit, offset):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('limit phải là số nguyên từ 1 đến 100')
    if type(offset) is not int or not 0 <= offset <= 10000000:
        raise ValueError('offset phải là số nguyên từ 0 đến 10000000')


def stats(conn):
    counts = dict.fromkeys(STATUSES, 0)
    if supported(conn):
        counts.update({row[0]: row[1] for row in conn.execute("""
            SELECT r.status,COUNT(*) FROM message_reviews r WHERE r.id=(
                SELECT MAX(r2.id) FROM message_reviews r2 WHERE r2.message_row_id=r.message_row_id)
            GROUP BY r.status""")})
    query, args = queue_query(conn)
    counts['pending'] = conn.execute('SELECT COUNT(*) FROM (' + query + ')', args).fetchone()[0]
    return counts
