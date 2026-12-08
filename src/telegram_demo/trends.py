"""Read-only collection-cohort statistics; no schema upgrades or persisted text.

Windows are [since, until) in UTC. Week buckets start on Monday and may be
partial at window edges. Reviews/analyses are the latest decisions *now*, not
historical snapshots. Rising-term support counts distinct messages, not repeats.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, time, timedelta, timezone
import re

from . import incitement, reviews

STOPWORDS = frozenset(incitement.no_accent(word) for word in '''
và là của có cho các những một này đó với trong ở từ đến để được bị đã đang sẽ
thì mà cũng như về vào ra lên xuống trên dưới qua lại hay hoặc nhưng nếu vì nên
do bởi khi lúc còn rất quá hơn nhất mọi mỗi nào gì ai sao đâu đây kia ấy vậy
tôi ta chúng mình bạn anh chị em ông bà họ nó hắn người nhé nha ạ ơi à ừ
không chưa chẳng chứ rồi thôi luôn vẫn chỉ cùng cả phải hãy đừng xin the and
'''.split())
# Đại từ/hư từ khẩu ngữ so khớp CÓ dấu: bỏ dấu thì "tao" trùng "tạo", "mày" trùng "máy".
SPOKEN_STOPWORDS = frozenset('''
tao mày mi tụi bọn chúng_mày bay hả hở nhỉ đi thế này kìa cái con mấy đấy đó
'''.replace('_', ' ').split())

IDENTIFIERS = re.compile(
    r'\b[\w.+-]+@[\w.-]+|(?:[a-z][a-z0-9+.-]*://|www\.)\S*|'
    r'\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?(?:[/?:#]\S*)?|'
    r'\b[\w-]+(?:\.[\w-]+)*\.[a-z\u00c0-\uffff]{2,}(?:[/?:#]\S*)?|'
    r'[@#][\w.]+|\b\w*[\d_]\w*\b', re.IGNORECASE)


def columns(conn, table):
    # Table names are internal constants throughout this module.
    return {row[1] for row in conn.execute(f'PRAGMA table_info({table})')}


def boundary(value):
    if not isinstance(value, str) or not re.fullmatch(
            r'\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})?)?', value):
        raise ValueError('Mốc thời gian cần là ngày hoặc ISO 8601 hợp lệ.')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except ValueError:
        raise ValueError('Mốc thời gian không hợp lệ.') from None


def window(since=None, until=None, days=30):
    if type(days) is not int or not 1 <= days <= 366:
        raise ValueError('days phải từ 1 đến 366.')
    end = boundary(until) if until is not None else datetime.combine(
        datetime.now(timezone.utc).date() + timedelta(days=1), time(), timezone.utc)
    start = boundary(since) if since is not None else end - timedelta(days=days)
    if not timedelta(0) < end - start <= timedelta(days=366):
        raise ValueError('Cửa sổ phải tăng dần và tối đa 366 ngày.')
    try:
        start - (end - start)
    except OverflowError:
        raise ValueError('Cửa sổ trước nằm ngoài khoảng ngày hợp lệ.') from None
    return start, end


def _bucket(day, bucket):
    return day - timedelta(days=day.weekday()) if bucket == 'week' else day


def _snapshot(conn, start, end, source):
    cols = columns(conn, 'messages')
    joins, classified = reviews._joins(conn)
    fields, args = [], []
    for name, (sql, values) in (
            ('flagged', reviews._flagged(classified)),
            ('flagged_heuristic', reviews._heuristic_flagged()),
            ('flagged_jev', reviews._jev_flagged(classified))):
        fields.append(f'CASE WHEN {sql} THEN 1 ELSE 0 END AS {name}')
        args.extend(values)
    timestamp = "COALESCE(NULLIF(m.collected_at,''),m.posted_at)" if 'collected_at' in cols and 'posted_at' in cols else (
        'm.collected_at' if 'collected_at' in cols else 'm.posted_at' if 'posted_at' in cols else 'NULL')
    label = "CASE WHEN c.status='success' AND c.input_text=m.text THEN c.label END" if classified else 'NULL'
    review = 'NULL'
    if reviews.supported(conn):
        joins += ' LEFT JOIN message_reviews r ON r.id=(SELECT MAX(r2.id) FROM message_reviews r2 WHERE r2.message_row_id=m.id)'
        review = 'r.status'
    fields += [f'julianday({timestamp}) AS at', 'm.entity_id AS source', 'm.text', 'a.score',
               f'{label} AS label', f'{review} AS review']
    for name in ('deleted', 'edited'):
        fields.append((f"CASE WHEN m.{name}_at IS NOT NULL AND m.{name}_at<>'' THEN 1 ELSE 0 END"
                       if f'{name}_at' in cols else '0') + f' AS {name}')
    where = f' WHERE julianday({timestamp})>=julianday(?) AND julianday({timestamp})<julianday(?)'
    args += [start.isoformat(), end.isoformat()]
    if source is not None:
        where += ' AND m.entity_id=?'
        args.append(source)
    return 'WITH snapshot AS (SELECT ' + ','.join(fields) + joins + where + ') ', args


def _aggregate(conn, cte, args, where, values, group=''):
    fields = ['COUNT(*) AS collected', 'COALESCE(AVG(score),0) AS mean_score',
              'COALESCE(MAX(score),0) AS max_score',
              f'COALESCE(SUM(CASE WHEN score>={incitement.THRESHOLD_HIGH_RISK} THEN 1 ELSE 0 END),0) AS high_risk']
    fields += [f'COALESCE(SUM({name}),0) AS {name}' for name in (
        'flagged', 'flagged_heuristic', 'flagged_jev', 'deleted', 'edited')]
    fields += [f"COALESCE(SUM(CASE WHEN review='{status}' THEN 1 ELSE 0 END),0) AS {status}" for status in reviews.STATUSES]
    select_group = group + ',' if group else ''
    sql = cte + 'SELECT ' + select_group + ','.join(fields) + ' FROM snapshot WHERE ' + where
    if group:
        sql += ' GROUP BY ' + group
    cursor = conn.execute(sql, [*args, *values])
    names = [field[0] for field in cursor.description]
    result = []
    for raw in cursor:
        row = dict(zip(names, raw))
        row['review_outcomes'] = {status: row.pop(status) for status in reviews.STATUSES}
        row['reviewed'] = sum(row['review_outcomes'].values())
        row['confirmed_rate'] = row['review_outcomes']['confirmed'] / row['reviewed'] if row['reviewed'] else None
        row['jev_labels'] = {}
        result.append(row)
    return result


def _terms(text, excluded):
    # Remove the whole identifier; never turn a phone, URL or username into words.
    text = IDENTIFIERS.sub(' | ', incitement.normalize(text or ''))
    previous = None
    terms = set()
    for token in re.findall(r'[^\W\d_]+|[^\s\w]', text):
        folded = incitement.no_accent(token)
        if not token.isalpha() or not 2 <= len(token) <= 32 or folded in STOPWORDS or token.lower() in SPOKEN_STOPWORDS\
                or folded in excluded:
            previous = None
            continue
        terms.add(token)
        if previous:
            terms.add(previous + ' ' + token)
        previous = token
    return terms


def query(conn, *, since=None, until=None, days=30, bucket='day', source=None, min_support=3, limit=10):
    if bucket not in ('day', 'week'):
        raise ValueError('bucket phải là day hoặc week.')
    if source is not None:
        reviews.positive_id(source, 'source')
    if type(min_support) is not int or not 2 <= min_support <= 10000:
        raise ValueError('min_support phải từ 2 đến 10000.')
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError('limit phải từ 1 đến 50.')
    start, end = window(since, until, days)
    previous = start - (end - start)
    cte, args = _snapshot(conn, previous, end, source)
    current = 'at>=julianday(?)'
    values = [start.isoformat()]
    totals = _aggregate(conn, cte, args, current, values)[0]
    # SQLite julianday normalizes offsets; date grouping therefore always uses UTC.
    day_sql = "date(at)" if bucket == 'day' else "date(at,'-6 days','weekday 1')"
    rows = _aggregate(conn, cte, args, current, values, day_sql)
    by_day = {row.pop(day_sql): row for row in rows}
    empty = _aggregate(conn, cte, args, '0', [])[0]
    buckets = []
    cursor = _bucket(start.date(), bucket)
    last = _bucket((end - timedelta(microseconds=1)).date(), bucket)
    while cursor <= last:
        buckets.append({'day': cursor.isoformat(), **by_day.get(cursor.isoformat(), empty), 'jev_labels': {}})
        cursor += timedelta(days=7 if bucket == 'week' else 1)
    sources = _aggregate(conn, cte, args, current, values, 'source')
    source_map = {row['source']: row for row in sources}
    bucket_map = {row['day']: row for row in buckets}
    # Valid current Jev labels, separate from the queue's latest-label flag rule.
    for raw in conn.execute(cte + f'SELECT {day_sql},source,label,COUNT(*) FROM snapshot WHERE {current} AND label IS NOT NULL GROUP BY 1,2,3', [*args, *values]):
        day, sid, label, count = raw
        totals['jev_labels'][label] = totals['jev_labels'].get(label, 0) + count
        for item in (bucket_map[day], source_map[sid]):
            item['jev_labels'][label] = item['jev_labels'].get(label, 0) + count
    old = {row[0]: row[1] for row in conn.execute(cte + 'SELECT source,SUM(flagged) FROM snapshot WHERE at<julianday(?) GROUP BY source', [*args, *values])}
    titles, excluded = {}, set()
    entity_cols = columns(conn, 'entities')
    for table in ('entities', 'entity_aliases', 'entity_alias_history'):
        if 'username' in columns(conn, table):
            excluded.update(incitement.no_accent(incitement.normalize(row[0]).lstrip('@'))
                            for row in conn.execute(f'SELECT username FROM {table} WHERE username IS NOT NULL'))
    if 'title' in entity_cols:
        title = "COALESCE(NULLIF(title,''),username)" if 'username' in entity_cols else 'title'
        titles = dict(conn.execute('SELECT id,' + title + ' FROM entities'))
    for row in sources:
        row['title'] = titles.get(row['source']) or f'Nguồn #{row["source"]}'
        row['previous_flagged'] = old.get(row['source'], 0)
        row['growth'] = row['flagged'] - row['previous_flagged']
        row['growth_rate'] = row['growth'] / row['previous_flagged'] if row['previous_flagged'] else None
    rising_sources = sorted((row for row in sources if row['growth'] > 0), key=lambda row: (-row['growth'], -row['flagged'], row['source']))[:limit]
    now_terms, old_terms = Counter(), Counter()
    # Also suppress bare repetitions of handles mentioned in these windows,
    # including handles that were never collected as an entity.
    for row in conn.execute(cte + "SELECT text FROM snapshot WHERE instr(text,'@')>0", args):
        excluded.update(incitement.no_accent(incitement.normalize(handle))
                        for handle in re.findall(r'@([A-Za-z0-9_]+)', incitement.normalize(row[0] or '')))
    for text, is_current in conn.execute(cte + 'SELECT text,at>=julianday(?) FROM snapshot WHERE flagged=1', [*args, *values]):
        (now_terms if is_current else old_terms).update(_terms(text, excluded))
    terms = [{'term': term, 'current': count, 'previous': old_terms[term], 'growth': count - old_terms[term]}
             for term, count in now_terms.items() if count >= min_support and count > old_terms[term]]
    terms.sort(key=lambda row: (-row['growth'], -row['current'], row['term']))
    return {'since': start.isoformat(), 'until': end.isoformat(), 'previous_since': previous.isoformat(),
            'bucket': bucket, 'source': source, 'totals': totals, 'buckets': buckets,
            'sources': sorted(sources, key=lambda row: (-row['flagged'], row['source'])),
            'rising_sources': rising_sources, 'rising_terms': terms[:limit], 'min_support': min_support}
