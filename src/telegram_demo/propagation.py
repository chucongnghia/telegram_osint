"""Source-level propagation leads. Queries never write or profile individual authors."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re

from . import incitement, reviews

SCHEMA = """
CREATE TABLE IF NOT EXISTS message_forwards (
 message_row_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
 origin_peer_type TEXT NOT NULL CHECK(origin_peer_type IN ('channel','chat')),
 origin_telegram_id INTEGER NOT NULL, origin_message_id INTEGER,
 origin_entity_id INTEGER REFERENCES entities(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_forwards_origin ON message_forwards(origin_peer_type,origin_telegram_id);
CREATE INDEX IF NOT EXISTS idx_forwards_entity ON message_forwards(origin_entity_id);
CREATE TABLE IF NOT EXISTS message_fingerprints (
 message_row_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
 simhash INTEGER NOT NULL, exact_sha256 TEXT NOT NULL, length INTEGER
);
CREATE INDEX IF NOT EXISTS idx_fingerprints_exact ON message_fingerprints(exact_sha256);
"""
MASK = (1 << 64) - 1
SOURCE_SQL = "e.peer_type IN ('channel','chat') AND lower(COALESCE(e.kind,'')) NOT IN ('user','bot')"
CHAT_TYPES = ('Channel', 'ChannelForbidden', 'Chat', 'ChatForbidden')
PUBLIC_USERNAME = re.compile(r'^[A-Za-z][A-Za-z0-9_]{3,31}$')


def public_username(chat):
    if type(chat).__name__ not in CHAT_TYPES:
        return ''
    username = getattr(chat, 'username', None)
    if not username:
        username = next((getattr(item, 'username', None) for item in
                         (getattr(chat, 'usernames', None) or [])
                         if getattr(item, 'active', False) and getattr(item, 'username', None)), '')
    return str(username or '').lstrip('@')


def entity_metadata_sql():
    """Shared lookup eligibility, collection and latest discovery metadata."""
    from .storage import COLLECTED_SOURCE_SQL
    return f'''latest_search AS (
        SELECT entity_id,MAX(run_id) AS run_id FROM search_results GROUP BY entity_id
    ), entity_metadata AS (
        SELECT e.*, {COLLECTED_SOURCE_SQL} AS collected,
            (NULLIF(trim(e.username),'') IS NULL AND NOT {COLLECTED_SOURCE_SQL}
             AND s.entity_id IS NULL) AS needs_lookup, s.result_json AS latest_result
        FROM entities e LEFT JOIN latest_search l ON l.entity_id=e.id
        LEFT JOIN search_results s ON s.entity_id=l.entity_id AND s.run_id=l.run_id
    )'''


def forward_fields(message):
    """Extract source peers only; never retain a forwarded person's numeric ID."""
    forward = getattr(message, 'forward', None)
    header = getattr(message, 'fwd_from', None) or forward
    if header is None:
        return {}
    chat = getattr(forward, 'chat', None)
    result = {'forwarded_from': (getattr(forward, 'from_name', None) or
              getattr(header, 'from_name', None) or getattr(chat, 'title', None) or
              getattr(chat, 'username', None) or 'nguồn ẩn')}
    peer = getattr(header, 'from_id', None) or getattr(forward, 'from_id', None)
    kind = None
    tid = None
    if getattr(peer, 'channel_id', None) is not None:
        kind, tid = 'channel', peer.channel_id
    elif getattr(peer, 'chat_id', None) is not None:
        kind, tid = 'chat', peer.chat_id
    elif peer is None and type(chat).__name__ in ('Channel', 'ChannelForbidden', 'Chat', 'ChatForbidden'):
        kind = 'channel' if type(chat).__name__.startswith('Channel') else 'chat'
        tid = getattr(chat, 'id', None)
    if kind and type(tid) is int:
        result['forwarded_from_peer'] = {'peer_type': kind, 'telegram_id': tid}
        username = public_username(chat)
        if username and getattr(chat, 'id', None) == tid:
            result['forwarded_from_username'] = username
    post = getattr(header, 'channel_post', None)
    if post is None:
        post = getattr(forward, 'channel_post', None)
    if type(post) is int:
        result['forwarded_message_id'] = post
    return result


def normalized_text(text):
    text = incitement.no_accent(incitement.normalize(text))
    text = re.sub(r'(?:https?://|www\.)\S+|@[\w]+', ' ', text)
    return ' '.join(token for token in re.findall(r'[^\W_]+', text, re.UNICODE)
                    if not token.isdigit())


def fingerprint(text):
    text = normalized_text(text)
    if len(text) < 40:
        return None
    words = text.split()
    shingles = Counter(' '.join(words[i:i+3]) for i in range(max(1, len(words)-2)))
    weights = [0] * 64
    for shingle, count in shingles.items():
        bits = int.from_bytes(hashlib.blake2b(shingle.encode(), digest_size=8).digest(), 'big')
        for bit in range(64):
            weights[bit] += count if bits & (1 << bit) else -count
    value = sum(1 << bit for bit, weight in enumerate(weights) if weight >= 0)
    return (value if value < 1 << 63 else value - (1 << 64),
            hashlib.sha256(text.encode()).hexdigest(), len(text))


def save_derived(conn, mid, text, record, namespace='telegram'):
    value = fingerprint(text)
    if value:
        conn.execute('INSERT OR REPLACE INTO message_fingerprints VALUES(?,?,?,?)', (mid, *value))
    else:
        conn.execute('DELETE FROM message_fingerprints WHERE message_row_id=?', (mid,))
    peer = record.get('forwarded_from_peer')
    if (isinstance(peer, dict) and peer.get('peer_type') in ('channel', 'chat') and
            type(peer.get('telegram_id')) is int and 0 < peer['telegram_id'] <= 2**63-1):
        origin = conn.execute('SELECT id FROM entities WHERE namespace=? AND peer_type=? AND telegram_id=?',
                              (namespace, peer['peer_type'], str(peer['telegram_id']))).fetchone()
        post = record.get('forwarded_message_id')
        post = post if type(post) is int and 0 < post <= 2**63-1 else None
        conn.execute('INSERT OR REPLACE INTO message_forwards VALUES(?,?,?,?,?)',
                     (mid, peer['peer_type'], peer['telegram_id'], post, origin[0] if origin else None))
    else:
        conn.execute('DELETE FROM message_forwards WHERE message_row_id=?', (mid,))


def backfill(conn, batch_size=1000):
    """Bound migration memory; do not rewrite verbatim evidence or analysis."""
    cursor = 0
    while True:
        rows = conn.execute('''SELECT m.id,m.text,m.record_json,e.namespace FROM messages m
            JOIN entities e ON e.id=m.entity_id WHERE m.id>? ORDER BY m.id LIMIT ?''',
                            (cursor, batch_size)).fetchall()
        if not rows:
            break
        for row in rows:
            try:
                record = json.loads(row[2])
            except (ValueError, TypeError):
                record = {}
            save_derived(conn, row[0], row[1], record if isinstance(record, dict) else {}, row[3])
        cursor = rows[-1][0]


def supported(conn):
    return {'message_forwards', 'message_fingerprints'} <= {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _date(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('Thời gian phải là ISO 8601')
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return dt.replace(tzinfo=dt.tzinfo or timezone.utc).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError('Thời gian phải là ISO 8601') from None


def _window(since, until, default=False):
    start, end = _date(since), _date(until)
    if default and start is None:
        try:
            start = (end or datetime.now(timezone.utc)) - timedelta(days=30)
        except OverflowError:
            raise ValueError('Khoảng thời gian nằm ngoài phạm vi hỗ trợ') from None
    if start and end and start > end:
        raise ValueError('since phải trước until')
    where, args = [], []
    for op, value in (('>=', start), ('<=', end)):
        if value:
            where.append(f'julianday(m.posted_at){op}julianday(?)')
            args.append(value.isoformat())
    return ''.join(' AND ' + clause for clause in where), args


def _int(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{name} phải từ {low} đến {high}')


def _source(row):
    return {'id': row['entity_id'], 'label': row['source_title'] or row['username'] or
            f"{row['peer_type']}:{row['telegram_id'] or row['entity_id']}", 'username': row['username']}


def _select(conn):
    joins, classification = reviews._joins(conn)
    flagged, args = reviews._flagged(classification)
    return ('''SELECT m.id,m.entity_id,m.message_id,m.text,m.posted_at,m.url,e.title AS source_title,
        e.username,e.peer_type,e.telegram_id,e.namespace,COALESCE(a.score,0) AS score,
        COALESCE(''' + flagged + ',0) AS flagged' + joins + ' JOIN entities e ON e.id=m.entity_id', args)


def forward_graph(conn, since=None, until=None, min_count=1):
    _int(min_count, 'min_count', 1, 1000000000)
    window, dates = _window(since, until)
    result = {'supported': supported(conn), 'nodes': [], 'edges': []}
    if not result['supported']:
        return result
    select, args = _select(conn)
    rows = [dict(row) for row in conn.execute('WITH ' + entity_metadata_sql() + ' ' +
        select.replace(' FROM messages m', """,f.origin_peer_type,f.origin_telegram_id,
        f.origin_message_id,o.id AS origin_id,o.username AS origin_username,o.title AS origin_title,
        o.collected AS origin_collected,o.needs_lookup AS origin_needs_lookup,
        o.latest_result AS origin_result,t.latest_result AS target_result,
        CASE WHEN NULLIF(o.title,'') IS NULL AND NULLIF(o.username,'') IS NULL
             THEN m.record_json END AS origin_record
        FROM messages m""", 1) + """ JOIN message_forwards f ON f.message_row_id=m.id
        LEFT JOIN entity_metadata o ON o.namespace=e.namespace AND o.peer_type=f.origin_peer_type
        AND o.telegram_id=CAST(f.origin_telegram_id AS TEXT)
        AND lower(COALESCE(o.kind,'')) NOT IN ('user','bot')
        JOIN entity_metadata t ON t.id=e.id
        WHERE """ + SOURCE_SQL + window + ' ORDER BY julianday(m.posted_at),m.id', [*args, *dates])]
    nodes, edges, fallbacks = {}, {}, {}
    def origin_key(row):
        return (f"source:{row['origin_id']}" if row['origin_id'] else
                f"{row['namespace']}:{row['origin_peer_type']}:{row['origin_telegram_id']}")
    # Only unresolved origins need record parsing. Newest nonempty values win.
    for row in reversed(rows):
        if row['origin_record'] is None:
            continue
        fallback = fallbacks.setdefault(origin_key(row), {})
        if fallback.get('label') and fallback.get('username'):
            continue
        try:
            record = json.loads(row['origin_record'])
        except (ValueError, TypeError):
            continue
        if not isinstance(record, dict):
            continue
        label, username = record.get('forwarded_from'), record.get('forwarded_from_username')
        if isinstance(label, str) and label.strip() and label.strip() != 'nguồn ẩn':
            fallback.setdefault('label', label.strip())
        if isinstance(username, str) and PUBLIC_USERNAME.fullmatch(username):
            fallback.setdefault('username', username)
    def metadata(node, encoded, collected, needs_lookup):
        try:
            latest = json.loads(encoded)
        except (ValueError, TypeError):
            latest = {}
        latest = latest if isinstance(latest, dict) else {}
        username = node['username'] or ''
        node.update(collected=bool(collected), needs_lookup=bool(needs_lookup),
                    visibility='public' if username else 'private' if latest.get('public') is False else 'unknown',
                    subscribers=latest.get('subscribers'),
                    url='https://t.me/' + username if PUBLIC_USERNAME.fullmatch(username) else '')
        return node
    for row in rows:
        origin, target = origin_key(row), f"source:{row['entity_id']}"
        if origin not in nodes:
            fallback = fallbacks.get(origin, {})
            username = row['origin_username'] or fallback.get('username')
            nodes[origin] = metadata({'id': origin, 'entity_id': row['origin_id'],
                'peer_type': row['origin_peer_type'], 'telegram_id': row['origin_telegram_id'],
                'username': username, 'label': row['origin_title'] or fallback.get('label') or username or
                f"{row['origin_peer_type']}:{row['origin_telegram_id']}"}, row['origin_result'],
                row['origin_collected'], row['origin_id'] is None or row['origin_needs_lookup'])
        if target not in nodes:
            nodes[target] = metadata({'id': target, 'entity_id': row['entity_id'], 'peer_type': row['peer_type'],
                'telegram_id': row['telegram_id'], 'username': row['username'], 'label': _source(row)['label']},
                row['target_result'], True, False)
        nodes[target].update(collected=True, needs_lookup=False)
        edge = edges.setdefault((origin, target), {'origin': origin, 'target': target, 'count': 0,
            'flagged_count': 0, 'first_at': row['posted_at'], 'last_at': row['posted_at'],
            'origin_post_url': '', 'sample_message_id': None})
        edge['count'] += 1
        edge['flagged_count'] += int(row['flagged'])
        if edge['first_at'] is None:
            edge['first_at'] = row['posted_at']
        if row['posted_at'] is not None:
            edge['last_at'] = row['posted_at']
        if row['origin_message_id'] and nodes[origin]['url']:
            edge['origin_post_url'] = f"{nodes[origin]['url']}/{row['origin_message_id']}"
        if (row['text'] or '').strip():
            edge['sample_message_id'] = row['id']
    result['edges'] = sorted((dict(edge, flagged_share=edge['flagged_count']/edge['count'])
                              for edge in edges.values() if edge['count'] >= min_count),
                             key=lambda edge: (-edge['count'], edge['origin'], edge['target']))
    kept = {edge[key] for edge in result['edges'] for key in ('origin', 'target')}
    result['nodes'] = [nodes[key] for key in sorted(kept)]
    return result


def similar_clusters(conn, since=None, until=None, max_hamming=3, min_sources=2, limit=50):
    _int(max_hamming, 'max_hamming', 0, 3)  # 4 bands guarantee recall only up to 3 changed bits.
    _int(min_sources, 'min_sources', 2, 1000000)
    _int(limit, 'limit', 1, 500)
    window, dates = _window(since, until, default=True)
    result = {'supported': supported(conn), 'clusters': []}
    if not result['supported']:
        return result
    select, args = _select(conn)
    rows = [dict(r) for r in conn.execute(select.replace(' FROM messages m',
        ',p.simhash,p.exact_sha256 FROM messages m', 1) +
        ' JOIN message_fingerprints p ON p.message_row_id=m.id WHERE ' + SOURCE_SQL + window +
        ' ORDER BY julianday(m.posted_at),m.id', [*args, *dates])]
    if len({row['entity_id'] for row in rows}) < min_sources:
        return result
    parent = list(range(len(rows)))
    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    def union(i, j):
        a, b = root(i), root(j)
        if a != b:
            parent[max(a, b)] = min(a, b)
    # Bucket unique signatures, not every message: viral exact copies cost O(n).
    exact, signatures, bands = {}, {}, defaultdict(list)
    for i, row in enumerate(rows):
        sha, value = row['exact_sha256'], row['simhash'] & MASK
        if sha in exact:
            union(i, exact[sha])
            continue
        exact[sha] = i
        if value in signatures:
            union(i, signatures[value])
            continue
        candidates = set()
        for band in range(4):
            candidates.update(bands[(band, (value >> (band*16)) & 65535)])
        for other in candidates:
            if (value ^ (rows[other]['simhash'] & MASK)).bit_count() <= max_hamming:
                union(i, other)
        signatures[value] = i
        for band in range(4):
            bands[(band, (value >> (band*16)) & 65535)].append(i)
    groups = defaultdict(list)
    for i, row in enumerate(rows):
        groups[root(i)].append(row)
    for messages in groups.values():
        sources = {r['entity_id']: _source(r) for r in messages}
        if len(sources) < min_sources:
            continue
        first, last = messages[0], messages[-1]
        flags = sum(int(r['flagged']) for r in messages)
        result['clusters'].append({'id': first['id'], 'representative_text': first['text'],
            'first_appearance': {'source': _source(first), 'posted_at': first['posted_at']},
            'sources': list(sources.values()), 'source_count': len(sources), 'message_count': len(messages),
            'max_heuristic_score': max(r['score'] for r in messages), 'flagged_count': flags,
            'flagged_share': flags/len(messages), 'rank': len(sources)*flags/len(messages),
            'time_to_spread_minutes': (_date(last['posted_at'])-_date(first['posted_at'])).total_seconds()/60,
            'timeline': [{'source': _source(r), 'posted_at': r['posted_at'], 'message_id': r['message_id'],
                          'message_row_id': r['id']} for r in messages]})
    result['clusters'].sort(key=lambda c: (-c['rank'], -c['source_count'], c['id']))
    result['clusters'] = result['clusters'][:limit]
    return result
