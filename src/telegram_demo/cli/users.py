"""Quản lý tài khoản dashboard và đọc nhật ký kiểm toán."""
from __future__ import annotations

import argparse
import getpass
import json
import sqlite3
import sys

from ..paths import DATA_DIR
from ..dashboard_core.accounts import AccountStore, ROLES
from ..dashboard_core.common import DashboardError


def _password(stdin):
    if stdin:
        return sys.stdin.readline().rstrip("\r\n")
    password = getpass.getpass("Mật khẩu: ")
    if password != getpass.getpass("Nhập lại mật khẩu: "):
        raise DashboardError("Hai mật khẩu không khớp.")
    return password


def main(argv=None):
    parser = argparse.ArgumentParser(description="Quản lý tài khoản, phân quyền và nhật ký dashboard.")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="Tạo tài khoản (mật khẩu ít nhất 10 ký tự)")
    add.add_argument("name", metavar="NAME")
    add.add_argument("--role", choices=ROLES, default="viewer", help="vai trò, mặc định viewer")
    add.add_argument("--password-stdin", action="store_true", help="đọc mật khẩu từ một dòng stdin, không in ra")
    commands.add_parser("list", help="Liệt kê tài khoản và trạng thái")
    role = commands.add_parser("set-role", help="Đổi vai trò tài khoản")
    role.add_argument("name", metavar="NAME")
    role.add_argument("role", metavar="ROLE", choices=ROLES)
    for action, help_text in (("disable", "Vô hiệu hóa tài khoản và xóa phiên"),
                              ("enable", "Kích hoạt tài khoản"), ("reset-password", "Đặt lại mật khẩu và xóa phiên")):
        command = commands.add_parser(action, help=help_text)
        command.add_argument("name", metavar="NAME")
        if action == "reset-password":
            command.add_argument("--password-stdin", action="store_true", help="đọc mật khẩu từ stdin")
    audit = commands.add_parser("audit", help="Đọc nhật ký kiểm toán, mới nhất trước")
    audit.add_argument("--limit", type=int, default=100, help="số dòng từ 1 đến 1000")
    audit.add_argument("--user", help="lọc tên tài khoản")
    audit.add_argument("--action", help="lọc hành động")
    args = parser.parse_args(argv)
    try:
        store = AccountStore(DATA_DIR / "dashboard.sqlite3")
        if args.command == "list":
            for user in store.users():
                print(f"{user['username']}\t{user['role']}\t{'disabled' if user['disabled'] else 'enabled'}")
        elif args.command == "audit":
            for row in store.audit_rows(args.limit, username=args.user, action=args.action):
                print(json.dumps(row, ensure_ascii=False))
        elif args.command == "add":
            store.add(args.name, _password(args.password_stdin), args.role)
            print("Đã tạo tài khoản.")
        else:
            value = args.role if args.command == "set-role" else _password(args.password_stdin) if args.command == "reset-password" else None
            store.change(args.name, args.command, value)
            print("Đã cập nhật tài khoản.")
    except (DashboardError, OSError, sqlite3.Error, EOFError) as exc:
        # Storage errors may embed SQL/data; print only safe domain errors.
        print(f"[!] {exc}" if isinstance(exc, DashboardError) else "[!] Không xử lý được tài khoản hoặc nhật ký.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
