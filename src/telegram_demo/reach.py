"""Read-only channel reach leads for reviewers, never proof of bought traffic."""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
import json
from math import ceil
from statistics import median

from .propagation import SOURCE_SQL, _date, _int, _source, _window

_THRESHOLDS = {
    'ghost_audience': {'min_subscribers': 1000, 'max_reach_ratio': 0.03},
    'over_reach': {'min_reach_ratio': 1.5},
    'flat_views': {'min_posts': 10, 'min_median_views': 100, 'max_spread_ratio': 0.15},
    'no_forwards': {'min_posts': 20, 'min_median_views': 1000, 'max_forwards': 0},
    'subscriber_jump': {'max_days': 3, 'min_growth_ratio': 0.30, 'min_growth': 1000},
}


def _time(value):
    try:
        return _date(value)
    except ValueError:
        return None


def _number(value):
    return f'{value:,}'.removesuffix('.0').translate(str.maketrans(',.', '.,'))


def _snapshots(conn, tables, sources):
    history = defaultdict(list)
    if 'profile_snapshots' not in tables or not sources:
        return history
    at = 'COALESCE(p.fetched_at,r.created_at)' if 'runs' in tables else 'p.fetched_at'
    join = ' LEFT JOIN runs r ON r.id=p.run_id' if 'runs' in tables else ''
    rows = conn.execute(f'''SELECT p.entity_id,p.profile_json,{at} AS at
        FROM profile_snapshots p{join} ORDER BY julianday({at}),p.run_id''')
    for row in rows:
        if row['entity_id'] not in sources:
            continue
        try:
            profile = json.loads(row['profile_json'])
        except (ValueError, TypeError):
            continue
        if not isinstance(profile, dict):
            continue
        count = next((profile[key] for key in ('subscribers', 'participants_count', 'members')
                      if type(profile.get(key)) is int and profile[key] > 0), None)
        if count is not None:
            history[row['entity_id']].append({'at': row['at'], 'subscribers': count})
    return history


def _flags(item, history, forwards):
    flags = []

    def add(code, label, detail, severity='warning'):
        flags.append({'code': code, 'label': label, 'detail': detail, 'severity': severity})

    subscribers = item['subscribers']
    if subscribers is None:
        add('no_subscribers', 'Chưa có số người theo dõi',
            'Thu thập lại nguồn để lưu số người theo dõi.', 'info')
    if item['insufficient']:
        return flags
    n, views, ratio = item['posts'], item['median_views'], item['reach_ratio']
    if ratio is not None:
        percent = f'{ratio * 100:.1f}'.replace('.', ',')
        comparison = (f'Trung vị {_number(views)} lượt xem / {_number(subscribers)} người theo dõi '
                      f'({percent}%).')
        if (subscribers >= _THRESHOLDS['ghost_audience']['min_subscribers'] and
                ratio < _THRESHOLDS['ghost_audience']['max_reach_ratio']):
            add('ghost_audience', 'Người theo dõi ảo?', comparison)
        if ratio > _THRESHOLDS['over_reach']['min_reach_ratio']:
            add('over_reach', 'Lượt xem vượt số người theo dõi',
                comparison + ' Có thể mua lượt xem, hoặc bài được chia sẻ rộng.')
    flat = _THRESHOLDS['flat_views']
    if (n >= flat['min_posts'] and views >= flat['min_median_views'] and
            (item['p90_views'] - item['p10_views']) / views < flat['max_spread_ratio']):
        add('flat_views', 'Lượt xem đều bất thường',
            f'{n} bài: P10 {_number(item["p10_views"])}, P90 {_number(item["p90_views"])} lượt xem; '
            f'trung vị {_number(views)}. Lượt xem từ bot thường gần giống nhau.')
    sharing = _THRESHOLDS['no_forwards']
    if (n >= sharing['min_posts'] and views >= sharing['min_median_views'] and
            forwards == sharing['max_forwards']):
        add('no_forwards', 'Không ai chia sẻ',
            f'{n} bài có trung vị {_number(views)} lượt xem nhưng tổng lượt chuyển tiếp bằng 0.', 'info')
    jump = _THRESHOLDS['subscriber_jump']
    # Detect on all observations, before display deduplication/truncation. A
    # repeated count just before a jump still establishes the three-day window.
    for before, after in zip(history, history[1:]):
        start, end = _time(before['at']), _time(after['at'])
        growth = after['subscribers'] - before['subscribers']
        if (start is not None and end is not None and
                timedelta(0) <= end - start <= timedelta(days=jump['max_days']) and
                growth >= jump['min_growth'] and
                growth >= before['subscribers'] * jump['min_growth_ratio']):
            add('subscriber_jump', 'Người theo dõi tăng đột biến',
                f'{_number(before["subscribers"])} → {_number(after["subscribers"])} người theo dõi '
                f'từ {before["at"]} đến {after["at"]}.')
            break
    return flags


def reach_audit(conn, since=None, until=None, min_posts=5, min_age_hours=24, limit=200):
    """Compare latest collected views with channel subscriber snapshots."""
    _int(min_posts, 'min_posts', 1, 1000)
    _int(min_age_hours, 'min_age_hours', 0, 720)
    _int(limit, 'limit', 1, 500)
    window, dates = _window(since, until, default=False)
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    result = {'supported': {'messages', 'entities'} <= tables, 'items': [],
              'coverage': {'channels': 0, 'with_subscribers': 0},
              'thresholds': {'min_posts': min_posts, 'min_age_hours': min_age_hours,
                             **{key: dict(value) for key, value in _THRESHOLDS.items()},
                             'history_limit': 30, 'warning_score': 2, 'info_score': 1}}
    if not result['supported']:
        return result
    # One message scan, JSON counters extracted by SQLite. Guard malformed legacy
    # records and reject strings, floats and booleans as view counts.
    rows = conn.execute('''SELECT m.entity_id,e.title AS source_title,e.username,e.peer_type,e.telegram_id,
        m.posted_at,COALESCE(m.collected_at,json_extract(m.record,'$.collected_at')) AS collected_at,
        json_extract(m.record,'$.views') AS views,
        CASE WHEN json_type(m.record,'$.forwards')='integer'
             THEN json_extract(m.record,'$.forwards') END AS forwards,
        CASE WHEN json_type(m.record,'$.replies')='integer'
             THEN json_extract(m.record,'$.replies') END AS replies
        FROM (SELECT *,CASE WHEN json_valid(record_json) THEN record_json ELSE '{}' END AS record
              FROM messages) m JOIN entities e ON e.id=m.entity_id WHERE ''' + SOURCE_SQL + '''
        AND e.peer_type='channel' AND m.deleted_at IS NULL
        AND json_type(m.record,'$.views')='integer' AND json_extract(m.record,'$.views')>0''' + window, dates)
    sources = {}
    min_age = timedelta(hours=min_age_hours)
    for row in rows:
        if type(row['views']) is not int:
            continue
        group = sources.setdefault(row['entity_id'], {'source': _source(row), 'views': [],
                                                     'forwards': 0, 'replies': 0, 'has_replies': False})
        posted, collected = _time(row['posted_at']), _time(row['collected_at'])
        if posted is not None and collected is not None and collected - posted < min_age:
            continue
        group['views'].append(row['views'])
        if type(row['forwards']) is int and row['forwards'] >= 0:
            group['forwards'] += row['forwards']
        if type(row['replies']) is int and row['replies'] >= 0:
            group['replies'] += row['replies']
            group['has_replies'] = True
    histories = _snapshots(conn, tables, sources)
    result['coverage']['channels'] = len(sources)
    for sid, group in sources.items():
        values = sorted(group['views'])
        n, total = len(values), sum(values)
        history = histories[sid]
        latest = history[-1] if history else {}
        subscribers = latest.get('subscribers')
        result['coverage']['with_subscribers'] += int(subscribers is not None)
        points = []
        for point in history:
            if not points or points[-1]['subscribers'] != point['subscribers']:
                points.append(point)
        middle = median(values) if n else None
        item = {'source': group['source'], 'subscribers': subscribers, 'subscribers_at': latest.get('at'),
                'posts': n, 'median_views': middle,
                'p10_views': values[ceil(n * 0.1) - 1] if n else None,
                'p90_views': values[ceil(n * 0.9) - 1] if n else None,
                'reach_ratio': middle / subscribers if n and subscribers else None,
                'forwards_per_1k': 1000 * group['forwards'] / total if total else None,
                'replies_per_1k': 1000 * group['replies'] / total if total and group['has_replies'] else None,
                'subscriber_history': points[-30:], 'insufficient': n < min_posts}
        item['flags'] = _flags(item, history, group['forwards'])
        item['score'] = sum(2 if flag['severity'] == 'warning' else 1 for flag in item['flags'])
        result['items'].append(item)
    result['items'].sort(key=lambda item: (-item['score'], item['reach_ratio'] is None,
                                         item['reach_ratio'] or 0, item['source']['label']))
    result['items'] = result['items'][:limit]
    return result
