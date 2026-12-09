"""Command-line entry point for generated projects."""
from __future__ import annotations

import argparse
from getpass import getpass
import json
import sys

from . import database
from .security import create_user
from .server import serve
from .settings import APP, HOST, PORT


def _new_user(email: str, role: str) -> int:
    if role not in APP["roles"] or role == "visitor":
        print("Role is not supported by this template.", file=sys.stderr)
        return 2
    name = input("Display name: ").strip()
    password = getpass("Password (12-128 characters): ")
    confirmation = getpass("Confirm password: ")
    if password != confirmation:
        print("Passwords did not match.", file=sys.stderr)
        return 2
    try:
        database.initialize()
        account = create_user(email, name, password, role=role)
    except Exception as exc:
        print(f"Could not create account ({type(exc).__name__}).", file=sys.stderr)
        return 1
    print(json.dumps({"created": True, "email": account["email"], "role": account["role"]}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=f"{APP['site_title']} generated application")
    subcommands = parser.add_subparsers(dest="command")
    serve_parser = subcommands.add_parser("serve", help="start the local development server")
    serve_parser.add_argument("--host", default=HOST)
    serve_parser.add_argument("--port", type=int, default=PORT)
    admin_parser = subcommands.add_parser("create-admin", help="create an administrator using a hidden password prompt")
    admin_parser.add_argument("email")
    user_parser = subcommands.add_parser("create-user", help="create an account with an explicit template role")
    user_parser.add_argument("email")
    user_parser.add_argument("--role", required=True, choices=[role for role in APP["roles"] if role != "visitor"])
    args = parser.parse_args(argv)
    if args.command == "create-admin":
        if not APP["auth_enabled"] or "admin" not in APP["roles"]:
            parser.error("This template does not support an administrator role.")
        return _new_user(args.email, "admin")
    if args.command == "create-user":
        return _new_user(args.email, args.role)
    if args.command not in {None, "serve"}:
        parser.error("Unsupported command.")
    try:
        serve(getattr(args, "host", HOST), getattr(args, "port", PORT))
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Could not start server: {exc}", file=sys.stderr)
        return 1
    return 0
