#!/usr/bin/env python3
"""PostgreSQL PITR readiness & disposable backup-restore verification drill (PR #107).

Usage:
  AI_EARN_POSTGRES_DSN=... python -m tools.postgres_backup_drill --json
  AI_EARN_POSTGRES_ADMIN_DSN=... python -m tools.postgres_backup_drill --full-restore-drill --json

Never logs DSNs, passwords, tokens, or S3 credentials.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
from typing import Any, Mapping
from urllib.parse import urlsplit, urlunsplit

from ai_earn.state_storage import LATEST_SCHEMA_VERSION
from ai_earn.storage.backend import validate_sql_identifier
from ai_earn.storage.postgres_schema import build_postgres_schema


def redact_dsn(dsn: str) -> str:
    """Return scheme/host/db summary without userinfo/password."""
    try:
        parts = urlsplit(dsn)
        host = parts.hostname or "unknown"
        port = f":{parts.port}" if parts.port else ""
        return urlunsplit((parts.scheme, f"{host}{port}", parts.path, "", ""))
    except Exception:
        return "<redacted>"


def verify_postgres_backup_readiness(
    conn: Any,
    *,
    require_archive_mode: bool = False,
) -> dict[str, Any]:
    """Verify PostgreSQL WAL level, schema version, and FORCE ROW LEVEL SECURITY parity."""
    wal_level = str(conn.execute("SHOW wal_level").fetchone()[0])
    archive_mode = str(conn.execute("SHOW archive_mode").fetchone()[0])
    ver_row = conn.execute("SELECT MAX(version) FROM state_migrations").fetchone()
    schema_ver = int(ver_row[0]) if ver_row and ver_row[0] is not None else 0

    expected_rls = set(build_postgres_schema().tenant_tables)
    rls_rows = conn.execute(
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'r'"
    ).fetchall()
    active_rls = {
        str(r[0]) for r in rls_rows if bool(r[1]) and bool(r[2])
    }
    present_tables = {str(r[0]) for r in rls_rows}
    extra_rls_tables = {
        "worker_jobs",
        "agent_schedules",
        "local_agent_pairing_codes",
        "local_agents",
        "local_agent_jobs",
    } & present_tables
    expected_rls = expected_rls | extra_rls_tables
    missing_rls = sorted(expected_rls - active_rls)

    issues: list[str] = []
    if wal_level not in {"replica", "logical"}:
        issues.append(f"wal_level is '{wal_level}'; expected 'replica' or 'logical' for PITR.")
    if require_archive_mode and archive_mode not in {"on", "always"}:
        issues.append(f"archive_mode is '{archive_mode}'; expected 'on' for continuous WAL archiving.")
    if schema_ver != LATEST_SCHEMA_VERSION:
        issues.append(f"schema_version is {schema_ver}; expected {LATEST_SCHEMA_VERSION}.")
    if missing_rls:
        issues.append(f"Missing FORCE ROW LEVEL SECURITY on {len(missing_rls)} tables.")

    return {
        "ok": not issues,
        "wal_level": wal_level,
        "archive_mode": archive_mode,
        "schema_version": schema_ver,
        "expected_schema_version": LATEST_SCHEMA_VERSION,
        "rls_enforced_tables": len(active_rls),
        "expected_rls_tables": len(expected_rls),
        "missing_rls_tables": missing_rls,
        "issues": issues,
    }


def _collect_table_counts(conn: Any) -> dict[str, int]:
    tables = [
        "accounts",
        "sessions",
        "products",
        "factory_jobs",
        "worker_jobs",
        "state_audit",
        "state_operations",
        "local_agents",
        "local_agent_jobs",
    ]
    counts: dict[str, int] = {}
    for tbl in tables:
        safe_tbl = validate_sql_identifier(tbl)
        exists = conn.execute("SELECT to_regclass(%s)", (f"public.{safe_tbl}",)).fetchone()
        if exists and exists[0] is not None:
            counts[safe_tbl] = int(conn.execute(f"SELECT COUNT(*) FROM {safe_tbl}").fetchone()[0])
    return counts


def run_disposable_pg_restore_drill(
    admin_dsn: str,
    *,
    require_archive_mode: bool = False,
) -> dict[str, Any]:
    """Dump *admin_dsn* via pg_dump, restore into a fresh disposable DB, verify, and drop."""
    if not shutil.which("pg_dump") or not shutil.which("psql"):
        raise RuntimeError("pg_dump and psql CLI binaries are required for --full-restore-drill.")
    psycopg = __import__("psycopg")

    drill_db = validate_sql_identifier(f"ai_earn_drill_{secrets.token_hex(4)}")
    parts = urlsplit(admin_dsn)
    drill_dsn = urlunsplit((parts.scheme, parts.netloc, f"/{drill_db}", parts.query, ""))

    with psycopg.connect(admin_dsn, autocommit=True) as admin_conn:
        primary_report = verify_postgres_backup_readiness(
            admin_conn, require_archive_mode=require_archive_mode
        )
        primary_counts = _collect_table_counts(admin_conn)
        server_ver = int(getattr(getattr(admin_conn, "info", None), "server_version", 160000) or 160000)
        admin_conn.execute(f"CREATE DATABASE {drill_db}")

    try:
        dump = subprocess.run(
            ["pg_dump", "--no-owner", "--no-privileges", admin_dsn],
            capture_output=True,
            check=True,
            timeout=120,
        )
        dump_sql = dump.stdout
        if server_ver < 170000:
            dump_sql = b"\n".join(
                line for line in dump_sql.splitlines()
                if not line.strip().startswith(b"SET transaction_timeout =")
            ) + b"\n"
        subprocess.run(
            ["psql", "-v", "ON_ERROR_STOP=1", drill_dsn],
            input=dump_sql,
            capture_output=True,
            check=True,
            timeout=120,
        )
        with psycopg.connect(drill_dsn) as restored_conn:
            restored_report = verify_postgres_backup_readiness(
                restored_conn, require_archive_mode=require_archive_mode
            )
            restored_counts = _collect_table_counts(restored_conn)
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as cleanup_conn:
            cleanup_conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                (drill_db,),
            )
            cleanup_conn.execute(f"DROP DATABASE IF EXISTS {drill_db}")

    parity_ok = primary_counts == restored_counts and restored_report["ok"]
    return {
        "ok": parity_ok and primary_report["ok"],
        "source": redact_dsn(admin_dsn),
        "primary": primary_report,
        "restored": restored_report,
        "row_counts_match": primary_counts == restored_counts,
        "primary_counts": primary_counts,
        "restored_counts": restored_counts,
    }


def main(argv: list[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify PostgreSQL PITR readiness and restore parity.")
    parser.add_argument("--full-restore-drill", action="store_true", help="Run pg_dump + restore into disposable DB.")
    parser.add_argument("--require-archive-mode", action="store_true", help="Require archive_mode=on.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    args = parser.parse_args(argv)

    env = os.environ if environ is None else environ
    dsn = (env.get("AI_EARN_POSTGRES_ADMIN_DSN") or env.get("AI_EARN_POSTGRES_DSN") or "").strip()
    if not dsn:
        err = {"ok": False, "error": "AI_EARN_POSTGRES_DSN or AI_EARN_POSTGRES_ADMIN_DSN is required."}
        print(json.dumps(err), file=sys.stderr)
        return 2

    try:
        if args.full_restore_drill:
            report = run_disposable_pg_restore_drill(dsn, require_archive_mode=args.require_archive_mode)
        else:
            psycopg = __import__("psycopg")
            with psycopg.connect(dsn) as conn:
                report = verify_postgres_backup_readiness(
                    conn, require_archive_mode=args.require_archive_mode
                )
    except subprocess.CalledProcessError as exc:
        stderr_txt = (exc.stderr or b"").decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or "")
        safe_detail = stderr_txt.strip().splitlines()[-1][:240] if stderr_txt.strip() else ""
        if "://" in safe_detail:
            safe_detail = "<redacted>"
        print(json.dumps({"ok": False, "error": type(exc).__name__, "detail": safe_detail}), file=sys.stderr)
        return 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__, "detail": str(exc)[:200]}), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"ok={report['ok']} schema_version={report.get('schema_version')}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
