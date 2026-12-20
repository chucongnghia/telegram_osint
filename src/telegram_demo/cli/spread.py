"""Source propagation views and read-only Telegram content discovery."""
import argparse
import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys

from .. import propagation, content_search, forward_origins
from ..storage import APPLICATION_ID, DEFAULT_DB, Database


def main(argv=None):
    parser = argparse.ArgumentParser(description='Lan truyền giữa kênh/nhóm; tín hiệu cần người duyệt')
    parser.add_argument('--db', default=os.environ.get('TELEGRAM_DB_PATH') or str(DEFAULT_DB))
    commands = parser.add_subparsers(dest='view', required=True)
    for name in ('graph', 'clusters'):
        sub = commands.add_parser(name)
        sub.add_argument('--db', default=argparse.SUPPRESS)
        sub.add_argument('--since')
        sub.add_argument('--until')
        sub.add_argument('--min-count', type=int, default=1)
        sub.add_argument('--min-sources', type=int, default=2)
        sub.add_argument('--max-hamming', type=int, default=3)
        sub.add_argument('--limit', type=int, default=50)
        sub.add_argument('--json', action='store_true')
    sub = commands.add_parser('search', help='Tìm nơi khác có cùng tin')
    sub.add_argument('--db', default=argparse.SUPPRESS)
    sub.add_argument('--message', type=int, required=True)
    sub.add_argument('--scope', action='append', choices=('joined', 'public'))
    sub.add_argument('--limit', type=int, default=50)
    sub.add_argument('--query')
    sub.add_argument('--since')
    sub.add_argument('--until')
    sub.add_argument('--save', action=argparse.BooleanOptionalAction, default=True)
    sub.add_argument('--session', default='')
    sub.add_argument('--json', action='store_true')
    sub = commands.add_parser('quota', help='Xem lượt tìm kênh công khai miễn phí')
    sub.add_argument('--session', default='')
    sub.add_argument('--json', action='store_true')
    sub = commands.add_parser('origins', help='Tra nguồn gốc chuyển tiếp mà không tham gia nhóm/kênh')
    sub.add_argument('--db', default=argparse.SUPPRESS)
    sub.add_argument('--session', default='')
    sub.add_argument('--limit', type=int, default=50)
    sub.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    if args.view == 'origins':
        try:
            return _origins_command(args)
        except (ValueError, OSError, sqlite3.Error) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    if args.view in ('search', 'quota'):
        try:
            return asyncio.run(_telegram_command(args))
        except (ValueError, OSError, sqlite3.Error) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    try:
        with closing(sqlite3.connect(Path(args.db).expanduser().resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA query_only=ON')
            if conn.execute('PRAGMA application_id').fetchone()[0] != APPLICATION_ID:
                raise ValueError('Database không thuộc ứng dụng')
            if args.view == 'graph':
                result = propagation.forward_graph(conn, args.since, args.until, args.min_count)
            else:
                result = propagation.similar_clusters(conn, args.since, args.until,
                    args.max_hamming, args.min_sources, args.limit)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif not result['supported']:
            print('Chưa hỗ trợ: cần nâng cấp database bằng CLI thu thập hoặc db stats.')
        elif args.view == 'graph':
            labels = {node['id']: node['label'] for node in result['nodes']}
            print('Nguồn gốc → Nguồn chuyển tiếp\tSố tin\tTỷ lệ cần duyệt\tĐầu tiên\tCuối cùng')
            for edge in result['edges']:
                print(f"{labels[edge['origin']]} → {labels[edge['target']]}\t{edge['count']}\t{edge['flagged_share']:.0%}\t{edge['first_at']}\t{edge['last_at']}")
        else:
            print('Cụm\tSố nguồn\tTin cần duyệt\tLan truyền (phút)\tNội dung đại diện')
            for cluster in result['clusters']:
                snippet = ' '.join(cluster['representative_text'].split())[:160]
                print(f"{cluster['id']}\t{cluster['source_count']}\t{cluster['flagged_count']}\t{cluster['time_to_spread_minutes']:.1f}\t{snippet}")
        return 0
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))


ERRORS = {
    'client_unavailable': 'Thiếu Telethon. Chạy bằng .venv-api/bin/python main.py spread …',
    'session_unauthorized': 'Phiên chưa đăng nhập (session_unauthorized); đăng nhập bằng CLI api trước.',
    'session_unavailable': 'Không tìm thấy phiên Telegram; đăng nhập bằng CLI api trước.',
    'credentials_unavailable': 'Chưa cấu hình api_id / api_hash cho Telegram.',
    'public_quota_exhausted': 'Đã hết lượt tìm kênh công khai miễn phí (public_quota_exhausted).',
    'flood_wait': 'Telegram yêu cầu chờ (flood_wait).',
    'telegram_error': 'Không hoàn tất yêu cầu Telegram (telegram_error).',
}


def _origins_command(args):
    # Read and validate before creating an event loop or connecting to Telegram.
    propagation._int(args.limit, 'limit', 1, 200)
    with closing(sqlite3.connect(Path(args.db).expanduser().resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only=ON')
        if conn.execute('PRAGMA application_id').fetchone()[0] != APPLICATION_ID:
            raise ValueError('Database không thuộc ứng dụng')
        origins = forward_origins.pending(conn, args.limit)
    result = (asyncio.run(_resolve_origins(args.session, origins)) if origins else
              {'rows': [], 'checked': 0, 'unavailable': 0, 'remaining': 0, 'error': None})
    if result['rows']:
        with Database(args.db) as db:
            db.save_payload({'usernames': result['rows'], 'source': 'forward-origins',
                             'backend': 'telethon-forward-origins'},
                            tool='forward_origins', source='forward-origins')
    result['public'] = sum(row['public'] for row in result['rows'])
    result['no_public_username'] = len(result['rows']) - result['public']
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if not origins:
            print('Không có nguồn gốc chuyển tiếp cần tra cứu.')
        for row in result['rows']:
            name = ' '.join(row['name'].split())
            username = '@' + row['username'] if row['username'] else 'không có username công khai'
            subscribers = row['subscribers'] if row['subscribers'] is not None else '—'
            print(f'{name}\t{username}\t{subscribers} người theo dõi')
        print(f"Đã kiểm tra {result['checked']}; công khai: {result['public']}; "
              f"không có username công khai: {result['no_public_username']}; "
              f"không đọc được: {result['unavailable']}; còn lại: {result['remaining']}.")
    if result['error']:
        error = result['error']
        print(ERRORS.get(error['code'], error['code']) +
              (f" {error['seconds']} giây" if 'seconds' in error else '') +
              (f" [{error['rpc']}]" if error.get('rpc') else ''), file=sys.stderr)
    return 1 if result['error'] else 0


async def _resolve_origins(session, origins):
    client = None
    result = {'rows': [], 'checked': 0, 'unavailable': 0, 'remaining': len(origins), 'error': None}
    try:
        client = await content_search.connect(session)
        result = await forward_origins.resolve(client, origins, pause=0.3)
    except Exception as exc:
        result['error'] = content_search._error(exc)
    finally:
        if client:
            try:
                await content_search.disconnect(client)
            except Exception as exc:
                result['error'] = result['error'] or content_search._error(exc)
    return result


async def _telegram_command(args):
    client = None
    if args.view == 'quota':
        try:
            client = await content_search.connect(args.session)
            from telethon import functions
            result = content_search.quota_record(await client(functions.channels.CheckSearchPostsFloodRequest()))
            if args.json:
                print(json.dumps(result, ensure_ascii=False))
            else:
                print(f"Còn {result['remains']}/{result['total_daily']} lượt hôm nay; đặt lại: {result['wait_till'] or '—'}; giá Stars: {result['stars_amount']} (không trả Stars).")
            return 0
        except Exception as exc:
            error = content_search._error(exc)
            print(ERRORS.get(error['code'], error['code']) + (f" {error['seconds']} giây" if 'seconds' in error else '')
                  + (f" [{error['rpc']}]" if error.get('rpc') else ''), file=sys.stderr)
            return 1
        finally:
            if client:
                await content_search.disconnect(client)
    scopes = set(args.scope or ('joined', 'public'))
    # Validate before opening the writable database or connecting to Telegram.
    with closing(sqlite3.connect(Path(args.db).expanduser().resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        if conn.execute('PRAGMA application_id').fetchone()[0] != APPLICATION_ID:
            raise ValueError('Database không thuộc ứng dụng')
        origin = content_search.load_origin(conn, args.message)
        content_search.search_options(origin['text'], scopes, args.limit, args.query, args.since, args.until)
    with Database(args.db) as db:
        search_id = content_search.start_search(db, origin, scopes, args.limit, args.query, args.since, args.until)
        try:
            client = await content_search.connect(args.session)
            result = await content_search.run_search(client, origin, scopes=scopes, limit=args.limit,
                query=args.query, since=args.since, until=args.until)
        except Exception as exc:
            error = content_search._error(exc)
            result = {'status': 'error', 'error_code': error['code'], 'hits': [], 'public_quota': None,
                      'stats': {'errors': {'connection': error}},
                      'finished_at': content_search.datetime.now(content_search.timezone.utc).isoformat()}
        finally:
            if client:
                await content_search.disconnect(client)
        content_search.finish_search(db, search_id, result, args.save)
        data = content_search.searches(db.conn, search_id=search_id)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print('Mức khớp\tNguồn\tThời gian\tCùng người gửi\tLink')
        labels = {'exact': 'Trùng khớp', 'near': 'Gần giống', 'partial': 'Một phần'}
        for hit in data['hits']:
            source = ' '.join((str(hit.get('title') or ''), '@'+hit['username'] if hit['username'] else '')).replace('\n', ' ').replace('\t', ' ')
            source += ' · ' + ('Kênh' if hit['is_broadcast'] else 'Nhóm') + ' · ' + ('đã thu thập' if hit['collected_source'] else 'mới')
            sender = ('cùng tài khoản' if hit['same_sender_basis'] == 'telegram_id' else 'trùng tên hiển thị') if hit['same_sender'] else '—'
            print(f"{labels[hit['similarity']]}\t{source}\t{hit['posted_at'] or '—'}\t{sender}\t{hit['url']}")
        new = result['stats']['new_places']
        quota = result.get('public_quota')
        print(f"{new} nơi mới; {result['stats']['saved']} tin đã lưu; quota công khai còn lại: " + (f"{quota['remains']}/{quota['total_daily']} (trước tìm)" if quota else '—'))
        for error in result['stats'].get('errors', {}).values():
            print(ERRORS.get(error['code'], error['code']) + (f" {error['seconds']} giây" if 'seconds' in error else '')
                  + (f" [{error['rpc']}]" if error.get('rpc') else '') + (f" Đặt lại: {error['wait_till']}" if error.get('wait_till') else ''))
    return 0 if result['status'] == 'done' else 1
