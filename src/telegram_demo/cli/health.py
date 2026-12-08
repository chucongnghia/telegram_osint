"""Read-only health command, with monitoring-friendly exit codes."""
import argparse
import json

from ..health import collect_health, EXIT_CODES
from ..storage import DEFAULT_DB


def main(argv=None):
    parser = argparse.ArgumentParser(description='Tình trạng hệ thống: 0 tốt, 1 cảnh báo, 2 lỗi.')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--db', default=str(DEFAULT_DB))
    args = parser.parse_args(argv)
    result = collect_health(args.db)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for check in result['checks']:
            print(f"[{check['status']}] {check['message']}")
    return EXIT_CODES[result['status']]
