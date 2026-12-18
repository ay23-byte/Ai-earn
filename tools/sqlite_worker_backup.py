"""Explicit, verified backup/restore-copy tool for SQLite CloudWorker stores.

Examples:
  python -m tools.sqlite_worker_backup --state-db /private/state.sqlite3 \
      --destination /private/backups/state.worker-20261211.sqlite3 --confirm
  python -m tools.sqlite_worker_backup --source /private/backups/state.worker.sqlite3 \
      --destination /private/restore/state.worker.sqlite3 --confirm
  python -m tools.sqlite_worker_backup --verify /private/backups/state.worker.sqlite3

This tool copies only the worker companion database. Stop the API and worker
before making a coordinated state/worker/artifact backup or restoring it.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Sequence

from ai_earn.worker.backup import (
    WorkerBackupError,
    backup_worker_store,
    verify_worker_store,
    worker_store_path_for_state,
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify or copy a SQLite CloudWorker companion database.")
    source_group = parser.add_mutually_exclusive_group()
    source_group.add_argument("--state-db", default=os.environ.get("AI_EARN_STATE_DB"), help="Main state DB; derives its .worker.sqlite3 companion path.")
    source_group.add_argument("--source", type=Path, help="Explicit worker DB source (also use for restore copies).")
    operation_group = parser.add_mutually_exclusive_group(required=True)
    operation_group.add_argument("--destination", type=Path, help="New private path; never overwritten.")
    operation_group.add_argument("--verify", type=Path, help="Read-only validation of an existing worker DB.")
    parser.add_argument("--confirm", action="store_true", help="Confirm a backup/restore copy to a new path.")
    args = parser.parse_args(argv)

    try:
        if args.verify is not None:
            print(json.dumps(verify_worker_store(args.verify), sort_keys=True))
            return 0
        if args.confirm is not True:
            raise WorkerBackupError("Pass --confirm to create a worker backup or restore copy.")
        if args.source is not None:
            source = args.source
        elif args.state_db:
            source = worker_store_path_for_state(Path(args.state_db))
        else:
            raise WorkerBackupError("Pass --state-db, --source, or set AI_EARN_STATE_DB.")
        report = backup_worker_store(source, args.destination, confirmed=True)
        print(json.dumps(report, sort_keys=True))
        return 0
    except (WorkerBackupError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
