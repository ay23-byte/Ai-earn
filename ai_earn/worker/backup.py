"""Verified copy/restore helpers for SQLite CloudWorker companion stores.

The worker queue database is separate from ``StateStorage`` in SQLite mode. This
module copies only that single database; it cannot make an atomic snapshot with
the state DB, artifact store, or auth DB. Operators must quiesce the API/worker
and back up the related files as one maintenance set before relying on a restore.
"""

from __future__ import annotations

from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
import time
from typing import Any

from ..auth_storage import StorageError
from ..state_storage import StateStorageError, _PrivateFiles
from ..storage.backend import table_columns
from ..storage.sqlite_backend import sqlite_has_foreign_key_violations, sqlite_quick_check, sqlite_user_table_names


_REQUIRED_COLUMNS = {
    "agent_schedules": frozenset(
        {
            "id",
            "owner_id",
            "job_type",
            "payload_json",
            "interval_seconds",
            "paused",
            "next_run_at",
            "last_run_at",
            "last_status",
            "last_error",
            "created_at",
            "updated_at",
        }
    ),
    "worker_jobs": frozenset(
        {
            "id",
            "owner_id",
            "schedule_id",
            "job_type",
            "payload_json",
            "status",
            "lease_id",
            "lease_until",
            "attempts",
            "max_attempts",
            "available_at",
            "approval_id",
            "failure_class",
            "error_detail",
            "result_json",
            "created_at",
            "updated_at",
        }
    ),
}


class WorkerBackupError(RuntimeError):
    """The SQLite worker store is unsafe, invalid, or could not be copied."""


def worker_store_path_for_state(state_path: Path) -> Path:
    """Return the companion worker DB path used by ``CloudWorker`` in SQLite mode."""
    return Path(state_path).expanduser().with_suffix(".worker.sqlite3")


def _table_counts(connection: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in _REQUIRED_COLUMNS:
        count = connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()
        counts[table] = int(count[0])
    return counts


def _validate_connection(connection: sqlite3.Connection) -> dict[str, int]:
    if sqlite_quick_check(connection) != ("ok",):
        raise WorkerBackupError("Worker database failed SQLite quick_check.")
    if sqlite_has_foreign_key_violations(connection):
        raise WorkerBackupError("Worker database failed SQLite foreign_key_check.")

    tables = set(sqlite_user_table_names(connection))
    missing = sorted(set(_REQUIRED_COLUMNS) - tables)
    if missing:
        raise WorkerBackupError("Worker database is missing required tables: " + ", ".join(missing))
    for table, required in _REQUIRED_COLUMNS.items():
        columns = set(table_columns(connection, table))
        missing_columns = sorted(required - columns)
        if missing_columns:
            raise WorkerBackupError(
                f"Worker database table {table} is missing required columns: " + ", ".join(missing_columns)
            )
    return _table_counts(connection)


def _validate_path(path: Path) -> Path:
    candidate = Path(path).expanduser()
    try:
        files = _PrivateFiles(candidate)
        files._ensure_file()
        return files.path
    except (StateStorageError, StorageError, OSError) as exc:
        raise WorkerBackupError("Worker database path is missing or not private.") from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_worker_store(path: Path) -> dict[str, Any]:
    """Read-only check of a SQLite worker store; does not repair or mutate it."""
    candidate = _validate_path(path)
    try:
        with closing(
            sqlite3.connect(candidate.as_uri() + "?mode=ro", uri=True, isolation_level=None, timeout=5)
        ) as connection:
            counts = _validate_connection(connection)
    except (sqlite3.Error, OSError, WorkerBackupError) as exc:
        if isinstance(exc, WorkerBackupError):
            raise
        raise WorkerBackupError("Worker database could not be verified.") from exc
    return {
        "ok": True,
        "path": str(candidate),
        "bytes": candidate.stat().st_size,
        "sha256": _sha256_file(candidate),
        "table_counts": counts,
    }


def backup_worker_store(
    source_path: Path,
    destination_path: Path,
    *,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Copy or restore a SQLite worker store to a new private path, never overwrite.

    ``confirmed`` must be the literal boolean ``True``. The SQLite online-backup
    API provides a consistent snapshot of this one file; it does not coordinate
    with the main state DB or artifact store.
    """
    if confirmed is not True:
        raise WorkerBackupError("Explicit confirmation is required for worker backup or restore.")
    source = _validate_path(source_path)
    destination = Path(destination_path).expanduser()
    if not destination.is_absolute():
        raise WorkerBackupError("Worker backup destination must be an absolute path.")
    try:
        same_path = source.resolve(strict=True) == destination.resolve(strict=False)
    except OSError as exc:
        raise WorkerBackupError("Worker backup path could not be resolved safely.") from exc
    if same_path or destination.exists():
        raise WorkerBackupError("Worker backup destination must be a new, different path; never overwrite.")

    try:
        target = _PrivateFiles(destination)
    except (StateStorageError, StorageError, OSError) as exc:
        raise WorkerBackupError("Worker backup destination parent is not private or available.") from exc
    started = time.monotonic()
    try:
        with closing(
            sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, isolation_level=None, timeout=5)
        ) as source_connection:
            source_connection.execute("BEGIN")
            source_counts = _validate_connection(source_connection)
            target.create_exclusive()
            with closing(
                sqlite3.connect(target.path.as_uri() + "?mode=rw", uri=True, timeout=5)
            ) as destination_connection:
                source_connection.backup(destination_connection)
                destination_counts = _validate_connection(destination_connection)
        if source_counts != destination_counts:
            raise WorkerBackupError("Worker backup row counts differ from the source snapshot.")
        size_bytes = target.path.stat().st_size
        return {
            "ok": True,
            "source": str(source),
            "destination": str(target.path),
            "bytes": size_bytes,
            "sha256": _sha256_file(target.path),
            "table_counts": destination_counts,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
    except (StateStorageError, StorageError, sqlite3.Error, OSError, WorkerBackupError) as exc:
        if isinstance(exc, WorkerBackupError):
            raise
        # Preserve a partial newly-created destination for operator inspection;
        # it must not be used unless verify_worker_store passes.
        raise WorkerBackupError("Worker backup failed; inspect the new file and do not use it.") from exc
