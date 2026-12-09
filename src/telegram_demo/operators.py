"""Source-only shared-contact leads; never resolve or profile contact handles."""
from __future__ import annotations

from collections import defaultdict
import json
import re

from .propagation import SOURCE_SQL, _int, _source, _window

_USERNAME = re.compile(r'[A-Za-z][A-Za-z0-9_]{3,30}[A-Za-z0-9]', re.ASCII)
_MENTION = re.compile(r'(?<![\w@])@([A-Za-z][A-Za-z0-9_]{3,30}[A-Za-z0-9])(?!\w|\.[A-Za-z])')
_LINK = re.compile(r'''(?<![\w@./-])(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/([^\s<>"']+)''', re.I)
_TOKEN = re.compile(r'[A-Za-z0-9_-]+', re.ASCII)
_RESERVED = {'joinchat', 'addstickers', 'addemoji', 'share', 'proxy', 'socks', 'c', 's',
             'iv', 'login', 'setlanguage', 'contact', 'boost', 'addlist', 'm'}


def _handle(name):
    name = name.lower()
    return ('bot' if name.endswith('bot') else 'username', name)


def extract_contacts(text: str) -> set[tuple[str, str]]:
    """Extract published contacts, excluding email addresses and post references."""
    contacts = set()
    for match in _LINK.finditer(text):
        path = re.split(r'[?#]', match[1], maxsplit=1)[0].rstrip('.,!;:)]}').rstrip('/')
        parts = path.split('/')
        token = (parts[0][1:] if len(parts) == 1 and parts[0].startswith('+') else
                 parts[1] if len(parts) == 2 and parts[0].lower() == 'joinchat' else None)
        if token and _TOKEN.fullmatch(token):
            kind = 'phone' if len(parts) == 1 and token.isascii() and token.isdigit() else 'invite'
            contacts.add((kind, token))
            continue
        if len(parts) == 2 and parts[0].lower() == 's':
            parts = parts[1:]
        if len(parts) == 1 and parts[0].lower() not in _RESERVED and _USERNAME.fullmatch(parts[0]):
            contacts.add(_handle(parts[0]))
    # Do not interpret mentions embedded in URLs (including post URLs) as contacts.
    for match in _MENTION.finditer(_LINK.sub(' ', text)):
        contacts.add(_handle(match[1]))
    return contacts


def _object(raw):
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def operator_network(conn, since=None, until=None, min_sources=2, include_posts=True, limit=100):
    """Read collected source evidence and group sources by shared contacts."""
    _int(min_sources, 'min_sources', 2, 1000)
    _int(limit, 'limit', 1, 500)
    if type(include_posts) is not bool:
        raise ValueError('include_posts phải là boolean')
    window, dates = _window(since, until, default=False)
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    result = {'supported': {'messages', 'entities'} <= tables, 'contacts': [], 'clusters': [],
              'coverage': {'sources': 0, 'with_about': 0}}
    if not result['supported']:
        return result
    profiles = 'profile_snapshots' in tables
    has_profile = (' OR EXISTS (SELECT 1 FROM profile_snapshots p WHERE p.entity_id=e.id)'
                   if profiles else '')
    rows = conn.execute('''SELECT e.id AS entity_id,e.title AS source_title,e.username,
        e.peer_type,e.telegram_id FROM entities e WHERE ''' + SOURCE_SQL + ''' AND
        (EXISTS (SELECT 1 FROM messages m WHERE m.entity_id=e.id)''' + has_profile + ') ORDER BY e.id')
    sources = {row['entity_id']: _source(row) for row in rows}
    result['coverage']['sources'] = len(sources)
    own_names = {sid: {s['username'].lstrip('@').lower()} if s['username'] else set()
                 for sid, s in sources.items()}
    if 'entity_aliases' in tables:
        for row in conn.execute('SELECT entity_id,username FROM entity_aliases'):
            if row['entity_id'] in own_names and row['username']:
                own_names[row['entity_id']].add(row['username'].lstrip('@').lower())
    evidence = defaultdict(dict)

    def entry(sid, contact):
        kind, value = contact
        if kind != 'invite' and value in own_names[sid]:
            return None
        return evidence[contact].setdefault(sid, {**sources[sid], 'in_about': False,
                                                 'posts': 0, 'sample_message_ids': []})

    if profiles:
        rows = conn.execute('''SELECT entity_id,profile_json FROM (
            SELECT entity_id,profile_json,ROW_NUMBER() OVER (PARTITION BY entity_id
                ORDER BY julianday(fetched_at) DESC,run_id DESC) AS rank
            FROM profile_snapshots) WHERE rank=1''')
        for row in rows:
            sid = row['entity_id']
            if sid not in sources:
                continue
            profile = _object(row['profile_json'])
            about = next((profile.get(key) for key in ('about', 'bio', 'description')
                          if isinstance(profile.get(key), str) and profile[key].strip()), '')
            if about:
                result['coverage']['with_about'] += 1
            for contact in extract_contacts(about):
                item = entry(sid, contact)
                if item is not None:
                    item['in_about'] = True
    if include_posts:
        rows = conn.execute('''SELECT m.id,m.entity_id,m.text,m.record_json FROM messages m
            JOIN entities e ON e.id=m.entity_id WHERE ''' + SOURCE_SQL + ''' AND m.deleted_at IS NULL
            AND (m.text LIKE '%@%' OR m.text LIKE '%t.me/%' OR m.text LIKE '%telegram.me/%'
                 OR m.text LIKE '%telegram.dog/%')''' + window +
            ' ORDER BY julianday(m.posted_at) DESC,m.id DESC', dates)
        for row in rows:
            record = _object(row['record_json'])
            if record.get('forwarded_from') or record.get('forwarded_from_peer'):
                continue
            for contact in extract_contacts(row['text']):
                item = entry(row['entity_id'], contact)
                if item is not None:
                    item['posts'] += 1
                    if len(item['sample_message_ids']) < 3:
                        item['sample_message_ids'].append(row['id'])
    targets = {}
    for source in sources.values():
        if source['username']:
            targets.setdefault(source['username'].lstrip('@').lower(), source)
    for (kind, value), by_source in evidence.items():
        count = len(by_source)
        if count < min_sources:
            continue
        items = [by_source[sid] for sid in sorted(by_source)]
        result['contacts'].append({
            'kind': kind, 'value': value, 'display': f't.me/+{value}' if kind in {'invite', 'phone'} else f'@{value}',
            'common': count >= 5 and count * 2 >= len(sources),
            'strength': sum(3 if s['in_about'] else 1 + int(s['posts'] >= 3) for s in items),
            'target_source': targets.get(value) if kind != 'invite' else None, 'sources': items})
    result['contacts'].sort(key=lambda c: (-c['strength'], -len(c['sources']), c['value'], c['kind']))

    parent = {}

    def root(sid):
        parent.setdefault(sid, sid)
        while parent[sid] != sid:
            parent[sid] = parent[parent[sid]]
            sid = parent[sid]
        return sid

    links = [c for c in result['contacts'] if not c['common']]
    for contact in links:
        ids = [s['id'] for s in contact['sources']]
        for sid in ids[1:]:
            a, b = root(ids[0]), root(sid)
            parent[max(a, b)] = min(a, b)
    components = defaultdict(list)
    for sid in parent:
        components[root(sid)].append(sid)
    joining = defaultdict(list)
    for contact in links:
        joining[root(contact['sources'][0]['id'])].append(contact['display'])
    for key, ids in components.items():
        if len(ids) >= 2:
            result['clusters'].append({'sources': [sources[sid] for sid in sorted(ids)],
                                       'contacts': joining[key]})
    result['clusters'].sort(key=lambda c: (-len(c['sources']), c['sources'][0]['id']))
    result['contacts'] = result['contacts'][:limit]
    return result
