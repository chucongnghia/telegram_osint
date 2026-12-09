"""Read-only Telegram content discovery. Telegram dependencies are loaded on use.

Results are review leads, not evidence that two sources coordinate. No DM or
sender numeric ID is retained in results, records, or the search database.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import unicodedata

from . import propagation, trends, incitement
from .time_range import as_utc, in_range, parse_range

SCHEMA = """
CREATE TABLE IF NOT EXISTS content_searches (
 id INTEGER PRIMARY KEY, message_row_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
 created_at TEXT, finished_at TEXT, status TEXT CHECK(status IN ('running','done','partial','error')),
 error_code TEXT, scopes TEXT NOT NULL, queries_json TEXT NOT NULL, limit_per_scope INTEGER,
 saved_run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL, public_quota_json TEXT,
 stats_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_content_search_origin ON content_searches(message_row_id,id);
CREATE TABLE IF NOT EXISTS content_search_hits (
 id INTEGER PRIMARY KEY, search_id INTEGER REFERENCES content_searches(id) ON DELETE CASCADE,
 scopes TEXT, peer_type TEXT, telegram_id INTEGER, username TEXT, title TEXT, is_broadcast INTEGER,
 message_id INTEGER, posted_at TEXT, url TEXT, similarity TEXT CHECK(similarity IN ('exact','near','partial')),
 hamming INTEGER, containment REAL, same_sender INTEGER, same_sender_basis TEXT, is_forward INTEGER,
 snippet TEXT, entity_id INTEGER REFERENCES entities(id) ON DELETE CASCADE,
 saved_message_row_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
 UNIQUE(search_id,peer_type,telegram_id,message_id)
);
CREATE INDEX IF NOT EXISTS idx_content_hits_entity ON content_search_hits(entity_id);
CREATE INDEX IF NOT EXISTS idx_content_hits_message ON content_search_hits(saved_message_row_id);
"""


class SearchQueries(list):
    """A list of at most two word queries, with the free hashtag alternatives."""
    def __init__(self, values, hashtags):
        super().__init__(values)
        self.hashtags = hashtags


def derive_queries(text) -> list[str]:
    original = unicodedata.normalize('NFC', str(text or '')).lower()
    hashtags = list(dict.fromkeys(re.findall(r'(?<!\w)#([^\W]+)', original)))[:2]
    words = [w for w in re.findall(r'[^\W\d_]+', trends.IDENTIFIERS.sub(' ', original))
             if incitement.no_accent(w) not in trends.STOPWORDS and w not in trends.SPOKEN_STOPWORDS]
    if not words:
        raise ValueError('Tin quá ngắn để tìm')
    if len(words) < 3:
        return SearchQueries([' '.join(words)[:120]], hashtags)
    def best(excluded=(), minimum=1):
        choices = []
        for start in range(len(words)):
            for size in range(minimum, min(6, len(words)-start)+1):
                indexes = set(range(start, start+size))
                value = ' '.join(words[start:start+size])
                if not indexes.intersection(excluded) and len(value) <= 120:
                    choices.append((sum(len(w) for w in words[start:start+size]), size, -start, value, indexes))
        return max(choices, default=None, key=lambda c: c[:3])
    first = best()
    if first is None:
        return SearchQueries([words[0][:120]], hashtags)
    second = best(first[4], 4)
    return SearchQueries(list(dict.fromkeys([first[3]] + ([second[3]] if second else []))), hashtags)


def similarity(original_text, found_text):
    original, found = map(propagation.normalized_text, (original_text, found_text))
    def shingles(text):
        words = text.split()
        return {' '.join(words[i:i+3]) for i in range(len(words)-2)} if len(words) >= 3 else set(words)
    a, b = (set(original.split()), set(found.split())) if len(original.split()) < 3 else (shingles(original), shingles(found))
    containment = len(a & b) / len(a) if a else 0.0
    fa, fb = propagation.fingerprint(original_text), propagation.fingerprint(found_text)
    hamming = ((fa[0] & propagation.MASK) ^ (fb[0] & propagation.MASK)).bit_count() if fa and fb else None
    exact = bool(original) and hashlib.sha256(original.encode()).digest() == hashlib.sha256(found.encode()).digest()
    kind = ('exact' if exact else 'near' if (hamming is not None and hamming <= 3) or containment >= .8
            else 'partial' if containment >= .5 else None)
    return {'kind': kind, 'hamming': hamming, 'containment': containment}


def _peer(peer):
    if getattr(peer, 'channel_id', None) is not None:
        return 'channel', peer.channel_id
    if getattr(peer, 'chat_id', None) is not None:
        return 'chat', peer.chat_id
    return None, None


def _display(sender):
    return (' '.join(p for p in (getattr(sender, 'first_name', None), getattr(sender, 'last_name', None)) if p)
            or getattr(sender, 'title', None) or getattr(sender, 'username', None) or '')


def _error(exc):
    # Telethon sleeps through a short FloodWait and, when its retries are used up,
    # raises ValueError("Request was unsuccessful …") from the flood error.
    cause = getattr(exc, '__cause__', None)
    if isinstance(exc, ValueError) and cause is not None and 'Flood' in type(cause).__name__:
        exc = cause
    seconds = getattr(exc, 'seconds', None)
    if type(exc).__name__ == 'FloodWaitError' or (seconds is not None and 'Flood' in type(exc).__name__):
        return {'code': 'flood_wait', 'seconds': seconds}
    code = str(exc) if isinstance(exc, RuntimeError) and str(exc) in (
        'session_unauthorized', 'session_unavailable', 'credentials_unavailable', 'client_unavailable') else 'telegram_error'
    result = {'code': code}
    # Keep Telegram's own RPC error name (e.g. PREMIUM_ACCOUNT_REQUIRED) so the UI can explain it.
    rpc = getattr(exc, 'message', None)
    if code == 'telegram_error' and isinstance(rpc, str) and re.fullmatch(r'[A-Z][A-Z0-9_]{2,63}', rpc):
        result['rpc'] = rpc
    return result


def quota_record(value):
    result = {key: getattr(value, key, None) for key in
              ('total_daily', 'remains', 'stars_amount', 'query_is_free', 'wait_till')}
    wait = result['wait_till']
    if type(wait) in (int, float):
        wait = datetime.fromtimestamp(wait, timezone.utc)
    else:
        wait = as_utc(wait)
    result['wait_till'] = wait.isoformat() if wait else None
    return result


def search_options(text, scopes, limit, query=None, since=None, until=None):
    if not isinstance(scopes, (set, frozenset, list, tuple)) or not scopes or set(scopes) - {'joined', 'public'}:
        raise ValueError('Chọn phạm vi joined hoặc public')
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('limit phải từ 1 đến 200')
    if query is not None and (not isinstance(query, str) or not query.strip() or len(query) > 200):
        raise ValueError('Từ khoá tự chọn cần từ 1 đến 200 ký tự')
    start, end = parse_range(since, until)
    try:
        derived = derive_queries(text)
    except ValueError:
        if not query:
            raise
        derived = SearchQueries([], list(dict.fromkeys(re.findall(r'(?<!\w)#([^\W]+)', str(text).lower())))[:2])
    return ([query.strip()] if query else list(derived)), derived.hashtags, start, end


async def run_search(client, origin, *, scopes=frozenset({'joined', 'public'}), limit=50,
                     query=None, since=None, until=None, clock=lambda: datetime.now(timezone.utc)):
    queries, hashtags, start, end = search_options(origin['text'], scopes, limit, query, since, until)
    from telethon import functions, types, utils
    from .cli.demo_telegram_api import to_record
    from .analyzer import analyze
    result = {'queries': queries, 'hashtags': hashtags, 'scopes': sorted(scopes), 'hits': [],
              'public_quota': None, 'errors': {}, 'stats': {'raw': {}, 'scopes_done': []},
              'created_at': clock().isoformat()}
    entity = origin.get('entity') or origin
    origin_key = (entity.get('peer_type'), int(entity.get('telegram_id') or 0), int(origin['message_id']))
    if origin_key[0] not in ('channel', 'chat'):
        raise ValueError('Chỉ tìm tin gốc từ nhóm/kênh Telegram')
    origin_sender = None
    try:
        # Prefer the stable peer ID; a recycled username must never make us read a DM.
        if origin_key[1] > 0:
            target = types.PeerChannel(origin_key[1]) if origin_key[0] == 'channel' else types.PeerChat(origin_key[1])
        else:
            target = await client.get_input_entity(entity.get('username') or '')
            kind, tid = _peer(target)
            if kind not in ('channel', 'chat'):
                raise ValueError('Tin gốc không còn là nhóm/kênh')
            origin_key = (kind, tid, origin_key[2])
        msg = await client.get_messages(target, ids=origin_key[2])
        origin_sender = getattr(getattr(msg, 'from_id', None), 'user_id', None)
    except Exception as exc:
        if _error(exc)['code'] == 'flood_wait':
            result['stats']['origin_sender_error'] = _error(exc)
    hits = {}
    def accept(page, scope, remaining):
        entities = {}
        chats = {}
        for obj in [*getattr(page, 'users', []), *getattr(page, 'chats', [])]:
            try:
                entities[utils.get_peer_id(obj)] = obj
            except (TypeError, ValueError):
                pass
            name = type(obj).__name__
            if name in ('Channel', 'ChannelForbidden', 'Chat', 'ChatForbidden'):
                chats[('channel' if name.startswith('Channel') else 'chat', obj.id)] = obj
        messages = list(getattr(page, 'messages', []))[:remaining]
        for msg in messages:
            kind, tid = _peer(getattr(msg, 'peer_id', None))
            if kind is None or type(msg).__name__ in ('MessageEmpty', 'MessageService') or getattr(msg, 'action', None):
                continue
            key = kind, tid, msg.id
            if key == origin_key or not in_range(getattr(msg, 'date', None), start, end):
                continue
            text = getattr(msg, 'message', None) or ''
            match = similarity(origin['text'], text)
            if not match['kind']:
                continue
            if key in hits:
                if scope not in hits[key]['scopes']:
                    hits[key]['scopes'].append(scope)
                continue
            chat = chats.get((kind, tid))
            if chat is None:
                continue
            if (not origin_key[1] and entity.get('username') and
                    str(getattr(chat, 'username', '') or '').lower() == entity['username'].lower() and
                    msg.id == origin_key[2]):
                continue
            finish = getattr(msg, '_finish_init', None)
            if finish:
                finish(client, entities, None)
            sender = getattr(msg, 'sender', None)
            sender_id = getattr(getattr(msg, 'from_id', None), 'user_id', None)
            same, basis = None, None
            if sender_id is not None and origin_sender is not None:
                same, basis = sender_id == origin_sender, 'telegram_id'
            elif origin_sender is None and getattr(msg, 'from_id', None) is not None:
                name, author = _display(sender).strip(), str(origin.get('author') or '').strip()
                if name and author and name == author:
                    same, basis = True, 'display_name'
            record = to_record(msg, chat)
            record.pop('_msg_ref', None)
            record['analysis'] = analyze(record, ocr_text=record.get('ocr_text', ''))
            username = getattr(chat, 'username', None) or ''
            url = (f'https://t.me/{username}/{msg.id}' if username else
                   f'https://t.me/c/{tid}/{msg.id}' if kind == 'channel' else '')
            record['url'] = url
            date = as_utc(getattr(msg, 'date', None))
            record['posted_at'] = date.isoformat() if date else None
            hits[key] = {'scopes': [scope], 'peer_type': kind, 'telegram_id': tid, 'username': username,
                         'title': getattr(chat, 'title', None) or username or str(tid),
                         'is_broadcast': bool(getattr(chat, 'broadcast', False)), 'message_id': msg.id,
                         'posted_at': date.isoformat() if date else None, 'url': url,
                         'similarity': match['kind'], 'hamming': match['hamming'], 'containment': match['containment'],
                         'same_sender': same, 'same_sender_basis': basis,
                         'is_forward': bool(getattr(msg, 'fwd_from', None)), 'snippet': text[:280], 'record': record}
        return messages
    for scope in ('joined', 'public'):
        if scope not in scopes:
            continue
        raw = 0
        try:
            if scope == 'joined':
                for q in queries:
                    if raw >= limit:
                        break
                    offset_rate, offset_peer, offset_id = 0, types.InputPeerEmpty(), 0
                    seen_offsets = set()
                    while raw < limit:
                        page = await client(functions.messages.SearchGlobalRequest(
                            q=q, filter=types.InputMessagesFilterEmpty(), min_date=start, max_date=end,
                            offset_rate=offset_rate, offset_peer=offset_peer, offset_id=offset_id, limit=min(100, limit-raw)))
                        messages = accept(page, scope, limit-raw)
                        raw += len(messages)
                        rate = getattr(page, 'next_rate', None)
                        if not messages or rate is None:
                            break
                        last = messages[-1]
                        marker = rate, str(getattr(last, 'peer_id', '')), last.id
                        if marker in seen_offsets:
                            break
                        seen_offsets.add(marker)
                        # Resolve the pagination peer only through Telegram's returned entities/session cache.
                        offset_peer = await client.get_input_entity(last.peer_id)
                        offset_rate, offset_id = rate, last.id
                    if sum('joined' in h['scopes'] for h in hits.values()) >= 3:
                        break
            else:
                quota = quota_record(await client(functions.channels.CheckSearchPostsFloodRequest(query=queries[0])))
                result['public_quota'] = quota
                exhausted = (quota['remains'] or 0) <= 0 and not quota['query_is_free']
                if exhausted:
                    result['errors'][scope] = {'code': 'public_quota_exhausted',
                                               'wait_till': quota['wait_till'], 'total_daily': quota['total_daily']}
                else:
                    page = await client(functions.channels.SearchPostsRequest(
                        offset_rate=0, offset_peer=types.InputPeerEmpty(), offset_id=0,
                        limit=min(100, limit-raw), query=queries[0]))
                    raw += len(accept(page, scope, limit-raw))
                # Free hashtag mode never needs or authorizes Stars. Exhaustion skips all SearchPosts.
                if not exhausted:
                    for hashtag in hashtags:
                        if raw >= limit:
                            break
                        page = await client(functions.channels.SearchPostsRequest(
                            offset_rate=0, offset_peer=types.InputPeerEmpty(), offset_id=0,
                            limit=min(100, limit-raw), hashtag=hashtag))
                        raw += len(accept(page, scope, limit-raw))
            if scope not in result['errors']:
                result['stats']['scopes_done'].append(scope)
        except Exception as exc:
            result['errors'][scope] = _error(exc)
        finally:
            result['stats']['raw'][scope] = raw
    result['hits'] = list(hits.values())
    errors = result['errors']
    result['status'] = ('partial' if result['hits'] or result['stats']['scopes_done'] else 'error') if errors else 'done'
    result['error_code'] = next((error['code'] for error in errors.values()), None)
    result['stats']['errors'] = errors
    result['finished_at'] = clock().isoformat()
    return result


async def connect(session=''):
    from pathlib import Path
    from types import SimpleNamespace
    from .cli import demo_telegram_api as api
    if api.TelegramClient is None:
        raise RuntimeError('client_unavailable')
    api_id, api_hash = api.load_credentials(SimpleNamespace(api_id=None, api_hash=None))
    if not api_id or not api_hash:
        raise RuntimeError('credentials_unavailable')
    path = api.session_path(session)
    if not Path(path + '.session').is_file():
        raise RuntimeError('session_unavailable')
    # request_retries=0 means ONE attempt in Telethon: a short FloodWait would be slept
    # through and then surface as ValueError instead of being retried. Allow two retries.
    client = api.TelegramClient(path, api_id, api_hash, flood_sleep_threshold=30,
                                request_retries=2, connection_retries=2, retry_delay=1)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise RuntimeError('session_unauthorized')
    except BaseException:
        await disconnect(client)
        raise
    return client


async def disconnect(client):
    import asyncio
    try:
        await asyncio.wait_for(client.disconnect(), timeout=5)
    except Exception:
        pass


def supported(conn):
    return {'content_searches', 'content_search_hits'} <= {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def load_origin(conn, message_id):
    row = conn.execute('''SELECT m.id,m.text,m.message_id,m.record_json,e.peer_type,e.telegram_id,e.username,e.namespace
        FROM messages m JOIN entities e ON e.id=m.entity_id WHERE m.id=?''', (message_id,)).fetchone()
    if not row:
        raise ValueError('Không tìm thấy tin gốc')
    origin = dict(row)
    if origin['peer_type'] not in ('chat', 'channel') or origin['namespace'] != 'telegram':
        raise ValueError('Chỉ tìm tin gốc từ nhóm/kênh Telegram thực')
    origin['author'] = json.loads(origin.pop('record_json')).get('author', '')
    return origin


def start_search(db, origin, scopes, limit, query=None, since=None, until=None):
    queries, _, _, _ = search_options(origin['text'], scopes, limit, query, since, until)
    now = datetime.now(timezone.utc)
    with db.transaction():
        db.conn.execute("""UPDATE content_searches SET status='error',error_code='interrupted',finished_at=?
            WHERE status='running' AND julianday(created_at)<julianday(?)""",
            (now.isoformat(), (now-timedelta(hours=2)).isoformat()))
        return db.conn.execute('''INSERT INTO content_searches
            (message_row_id,created_at,status,scopes,queries_json,limit_per_scope) VALUES(?,?,'running',?,?,?)''',
            (origin['id'], now.isoformat(), json.dumps(sorted(scopes)), json.dumps(queries, ensure_ascii=False), limit)).lastrowid


# A place counts as collected only through normal collection or a group summary:
# copies saved by content searches alone keep it marked as a new place.
COLLECTED_PLACE_SQL = """(
    EXISTS (SELECT 1 FROM messages cm WHERE cm.entity_id=e.id AND cm.id NOT IN (
        SELECT rm.message_id FROM run_messages rm JOIN runs r ON r.id=rm.run_id WHERE r.tool='content_search'))
    OR EXISTS (SELECT 1 FROM group_summaries gs WHERE gs.entity_id=e.id)
)"""


def finish_search(db, search_id, result, save=True):
    records = [h['record'] for h in result['hits'] if h['similarity'] in ('exact', 'near')]
    places = set()
    for hit in result['hits']:
        known = db.conn.execute("SELECT 1 FROM entities e WHERE e.namespace='telegram' AND e.peer_type=? AND e.telegram_id=? AND " + COLLECTED_PLACE_SQL,
                                (hit['peer_type'], str(hit['telegram_id']))).fetchone()
        if not known:
            places.add((hit['peer_type'], hit['telegram_id']))
    result['stats']['new_places'] = len(places)
    origin_id = db.conn.execute('SELECT message_row_id FROM content_searches WHERE id=?', (search_id,)).fetchone()[0]
    # A search holds no record JSON; only normal collection runs retain saved copies.
    run_id = db.save_payload({'backend': 'telethon-content-search', 'posts': records}, tool='content_search',
                                 source=f'tìm lan truyền tin #{origin_id}') if save and records else None
    with db.transaction():
        for hit in result['hits']:
            row = db.conn.execute('''SELECT e.id,m.id FROM entities e LEFT JOIN messages m ON m.entity_id=e.id
                AND m.message_id=? WHERE e.namespace='telegram' AND e.peer_type=? AND e.telegram_id=?''',
                (str(hit['message_id']), hit['peer_type'], str(hit['telegram_id']))).fetchone()
            hit['entity_id'], hit['saved_message_row_id'] = (row[0], row[1]) if row else (None, None)
            columns = ('scopes','peer_type','telegram_id','username','title','is_broadcast','message_id','posted_at','url',
                       'similarity','hamming','containment','same_sender','same_sender_basis','is_forward','snippet',
                       'entity_id','saved_message_row_id')
            db.conn.execute('INSERT INTO content_search_hits(search_id,'+','.join(columns)+') VALUES('+','.join('?' for _ in range(19))+')',
                            [search_id, json.dumps(hit['scopes']), *[hit.get(k) for k in columns[1:]]])
        result['stats']['saved'] = len(records) if run_id else 0
        db.conn.execute('''UPDATE content_searches SET finished_at=?,status=?,error_code=?,saved_run_id=?,
            public_quota_json=?,stats_json=? WHERE id=?''', (result['finished_at'], result['status'], result.get('error_code'),
            run_id, json.dumps(result.get('public_quota')), json.dumps(result['stats']), search_id))
    return run_id


def searches(conn, message_id=None, limit=20, search_id=None):
    result = {'supported': supported(conn)}
    if not result['supported']:
        return result
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('limit phải từ 1 đến 200')
    where, values = '', []
    if search_id is not None:
        where, values = ' WHERE s.id=?', [search_id]
    elif message_id is not None:
        where, values = ' WHERE s.message_row_id=?', [message_id]
    rows = conn.execute('''SELECT s.*,
        (SELECT COUNT(*) FROM content_search_hits h WHERE h.search_id=s.id AND h.similarity='exact') AS exact_count,
        (SELECT COUNT(*) FROM content_search_hits h WHERE h.search_id=s.id AND h.similarity='near') AS near_count,
        (SELECT COUNT(*) FROM content_search_hits h WHERE h.search_id=s.id AND h.similarity='partial') AS partial_count
        FROM content_searches s''' + where + ' ORDER BY s.id DESC LIMIT ?', [*values, limit]).fetchall()
    def decode(row):
        value = dict(row)
        for key in ('queries_json', 'stats_json', 'public_quota_json', 'scopes'):
            value[key.removesuffix('_json')] = json.loads(value.pop(key) or 'null')
        return value
    result['searches'] = [decode(row) for row in rows]
    if search_id is not None:
        result['search'] = result['searches'][0] if rows else None
        result['hits'] = []
        for row in conn.execute('''SELECT h.*,e.id AS live_entity_id,m.id AS live_message_id,CASE WHEN e.id IS NOT NULL AND '''+COLLECTED_PLACE_SQL+'''
            THEN 1 ELSE 0 END AS collected_source FROM content_search_hits h LEFT JOIN entities e
            ON e.namespace='telegram' AND e.peer_type=h.peer_type AND e.telegram_id=CAST(h.telegram_id AS TEXT)
            LEFT JOIN messages m ON m.entity_id=e.id AND m.message_id=CAST(h.message_id AS TEXT)
            WHERE h.search_id=? ORDER BY CASE h.similarity WHEN 'exact' THEN 0 WHEN 'near' THEN 1 ELSE 2 END,h.id''', (search_id,)):
            hit = dict(row)
            hit['scopes'] = json.loads(hit['scopes'])
            hit['entity_id'] = hit.pop('live_entity_id')
            hit['saved_message_row_id'] = hit.pop('live_message_id')
            hit['saved'] = hit['saved_message_row_id'] is not None
            hit['collected_source'] = bool(hit['collected_source'])
            hit['same_sender'] = bool(hit['same_sender']) if hit['same_sender'] is not None else None
            result['hits'].append(hit)
    return result
