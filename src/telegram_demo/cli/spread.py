"""Read-only, source-level propagation analysis."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

from .. import propagation
from ..storage import APPLICATION_ID, DEFAULT_DB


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
    args = parser.parse_args(argv)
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
