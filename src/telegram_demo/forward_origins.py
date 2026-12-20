"""Resolve forwarded chat origins through messages the session can already read."""
from __future__ import annotations

import asyncio

from . import content_search, propagation


def pending(conn, limit=50):
    propagation._int(limit, 'limit', 1, 200)
    if not propagation.supported(conn):
        return []
    rows = conn.execute('WITH ' + propagation.entity_metadata_sql() + ''',
        origins AS (
            SELECT f.origin_peer_type AS peer_type,f.origin_telegram_id AS telegram_id,COUNT(*) AS count
            FROM message_forwards f JOIN messages m ON m.id=f.message_row_id
            JOIN entities e ON e.id=m.entity_id
            LEFT JOIN entity_metadata o ON o.namespace=e.namespace AND o.peer_type=f.origin_peer_type
                AND o.telegram_id=CAST(f.origin_telegram_id AS TEXT)
                AND lower(COALESCE(o.kind,'')) NOT IN ('user','bot')
            WHERE e.namespace='telegram' AND ''' + propagation.SOURCE_SQL + '''
                AND (o.id IS NULL OR o.needs_lookup)
            GROUP BY f.origin_peer_type,f.origin_telegram_id
            ORDER BY count DESC,peer_type,telegram_id LIMIT ?
        ), candidates AS (
            SELECT o.*,e.peer_type AS source_peer_type,e.telegram_id AS source_telegram_id,
                e.username AS source_username,m.message_id,
                ROW_NUMBER() OVER (PARTITION BY o.peer_type,o.telegram_id
                    ORDER BY julianday(m.posted_at) DESC,m.id DESC) AS rank
            FROM origins o JOIN message_forwards f ON f.origin_peer_type=o.peer_type
                AND f.origin_telegram_id=o.telegram_id
            JOIN messages m ON m.id=f.message_row_id JOIN entities e ON e.id=m.entity_id
            WHERE e.namespace='telegram' AND ''' + propagation.SOURCE_SQL + '''
        ) SELECT * FROM candidates WHERE rank<=3 ORDER BY count DESC,peer_type,telegram_id,rank''', (limit,))
    origins = {}
    for raw in rows:
        row = dict(raw)
        key = row['peer_type'], row['telegram_id']
        origin = origins.setdefault(key, {'peer_type': key[0], 'telegram_id': key[1],
                                         'count': row['count'], 'candidates': []})
        origin['candidates'].append({'peer_type': row['source_peer_type'],
            'telegram_id': row['source_telegram_id'], 'username': row['source_username'],
            'message_id': row['message_id']})
    return list(origins.values())


async def _source_peer(client, source, types):
    kind, tid = source['peer_type'], int(source.get('telegram_id') or 0)
    if kind not in ('channel', 'chat') or tid <= 0:
        raise ValueError('Nguồn không có ID nhóm/kênh hợp lệ')
    peer = types.PeerChannel(tid) if kind == 'channel' else types.PeerChat(tid)
    try:
        resolved = await client.get_input_entity(peer)
    except Exception as exc:
        if content_search._error(exc)['code'] == 'flood_wait' or not source.get('username'):
            raise
        resolved = await client.get_input_entity(source['username'])
    if content_search._peer(resolved) != (kind, tid):
        raise ValueError('Username không còn thuộc nguồn nhóm/kênh đã lưu')
    return resolved


async def resolve(client, origins, *, pause=0):
    from telethon import functions, types

    origins = list(origins)
    result = {'rows': [], 'checked': 0, 'unavailable': 0, 'remaining': len(origins), 'error': None}
    # Unlike content search, this job must surface even short waits immediately.
    previous_threshold = getattr(client, 'flood_sleep_threshold', None)
    client.flood_sleep_threshold = 0
    try:
        for origin in origins:
            chat = None
            for source in origin['candidates']:
                try:
                    peer = await _source_peer(client, source, types)
                    message = await client.get_messages(peer, ids=int(source['message_id']))
                    candidate = getattr(getattr(message, 'forward', None), 'chat', None)
                    name = type(candidate).__name__
                    if (name in propagation.CHAT_TYPES and getattr(candidate, 'id', None) == origin['telegram_id']
                            and ('channel' if name.startswith('Channel') else 'chat') == origin['peer_type']):
                        chat = candidate
                        break
                except Exception as exc:
                    if content_search._error(exc)['code'] == 'flood_wait':
                        raise
            if chat is None:
                result['unavailable'] += 1
            else:
                username = propagation.public_username(chat)
                row = {'username': username, 'name': getattr(chat, 'title', None) or username or '',
                       'kind': 'channel' if getattr(chat, 'broadcast', False) else 'group',
                       'telegram_id': origin['telegram_id'], 'peer_type': origin['peer_type'],
                       'subscribers': None, 'public': bool(username), 'keywords': ['nguồn gốc chuyển tiếp']}
                result['rows'].append(row)
            result['checked'] += 1
            result['remaining'] -= 1
            if chat is not None and username:
                try:
                    full = await client(functions.channels.GetFullChannelRequest(username))
                    row['subscribers'] = getattr(getattr(full, 'full_chat', None), 'participants_count', None)
                except Exception as exc:
                    if content_search._error(exc)['code'] == 'flood_wait':
                        raise
            if pause and result['remaining']:
                await asyncio.sleep(pause)
    except Exception as exc:
        result['error'] = content_search._error(exc)
    finally:
        if previous_threshold is not None:
            client.flood_sleep_threshold = previous_threshold
    return result
