"""SQLite connection management, versioned migrations, and safe sample catalog."""
from __future__ import annotations

import hashlib
import sqlite3
import time
from pathlib import Path

from .settings import APP, DATABASE_PATH, PROJECT_DIR


MIGRATIONS_DIR = Path(__file__).with_name("migrations")


class _ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def connect() -> sqlite3.Connection:
    parent = DATABASE_PATH.parent
    parent_existed = parent.exists()
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not parent.is_symlink() and (not parent_existed or parent == PROJECT_DIR / "data"):
        try:
            parent.chmod(0o700)
        except OSError:
            pass
    connection = sqlite3.connect(
        str(DATABASE_PATH), timeout=5, isolation_level=None, factory=_ClosingConnection
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=5000")
    connection.execute("PRAGMA journal_mode=WAL")
    try:
        DATABASE_PATH.chmod(0o600)
    except OSError:
        pass
    return connection


def initialize() -> None:
    with connect() as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL CHECK(applied_at>=0))"
        )
        for migration in sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql")):
            version = int(migration.name.split("_", 1)[0])
            exists = connection.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone()
            if exists:
                continue
            sql = migration.read_text(encoding="utf-8")
            script = (
                "BEGIN IMMEDIATE;\n" + sql +
                f"\nINSERT INTO schema_migrations(version,applied_at) VALUES({version},{int(time.time())});\nCOMMIT;"
            )
            try:
                connection.executescript(script)
            except sqlite3.Error:
                if connection.in_transaction:
                    connection.rollback()
                raise
        _seed_catalog(connection)


def _seed_catalog(connection: sqlite3.Connection) -> None:
    now = int(time.time())
    for record in APP.get("seed_records", []):
        kind, name, description = record["kind"], record["name"], record["description"]
        identifier = hashlib.sha256(f"{APP['id']}:{kind}:{name}".encode("utf-8")).hexdigest()[:32]
        connection.execute(
            "INSERT OR IGNORE INTO app_records(id,owner_id,kind,name,description,is_sample,created_at) "
            "VALUES(?,NULL,?,?,?,1,?)",
            (identifier, kind, name, description, now),
        )


def health() -> dict[str, object]:
    initialize()
    with connect() as connection:
        check = connection.execute("PRAGMA quick_check").fetchone()[0]
        versions = [row[0] for row in connection.execute("SELECT version FROM schema_migrations ORDER BY version")]
    if check != "ok" or not versions:
        raise RuntimeError("Application database failed its integrity check.")
    return {"status": "ok", "database": "sqlite", "migration_version": versions[-1]}
