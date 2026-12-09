"""SQLite connection setup for the isolated development-engine metadata store."""

from __future__ import annotations

from pathlib import Path
import sqlite3


class DevelopmentSQLiteBackend:
    """Keep SQLite-specific connection and durability settings in the storage layer."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA synchronous=FULL")
        return connection

    @staticmethod
    def enable_write_ahead_logging(connection: sqlite3.Connection) -> None:
        connection.execute("PRAGMA journal_mode=WAL")
