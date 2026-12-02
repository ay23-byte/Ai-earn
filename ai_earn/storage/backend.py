"""Backend-neutral database protocols, SQL dialect helpers, and engine selection.

Supports local-first SQLite by default while allowing explicit opt-in to
PostgreSQL (implemented incrementally across Phase 5 PRs #104-#105). Never
silently falls back from PostgreSQL to SQLite when PostgreSQL is requested.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
import re
from typing import Any, Mapping, Protocol, runtime_checkable


SUPPORTED_STORAGE_BACKENDS = frozenset({"sqlite", "postgres"})
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class StorageBackendError(RuntimeError):
    """Raised when a requested storage backend is invalid or unavailable."""


@runtime_checkable
class DBCursor(Protocol):
    """Minimal DB-API cursor surface used across ai_earn domain modules."""

    def fetchone(self) -> Any: ...
    def fetchall(self) -> list[Any]: ...


@runtime_checkable
class DBConnection(Protocol):
    """Minimal DB-API connection surface shared by SQLite and Postgres adapters."""

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...


@runtime_checkable
class AuthStoreProtocol(Protocol):
    """Abstract authentication store interface."""

    def transaction(self) -> AbstractContextManager[Any]: ...


@runtime_checkable
class StateStoreProtocol(Protocol):
    """Abstract state store interface."""

    def transaction(self) -> AbstractContextManager[Any]: ...


@runtime_checkable
class DatabaseBackend(Protocol):
    """Backend abstraction coordinating auth and state transactions."""

    @property
    def backend_name(self) -> str: ...

    def auth_transaction(self) -> AbstractContextManager[Any]: ...

    def state_transaction(self) -> AbstractContextManager[Any]: ...

    def schema_version(self, conn: Any) -> int: ...

    def table_columns(self, conn: Any, table: str) -> list[str]: ...


def validate_sql_identifier(name: str) -> str:
    """Validate an unquoted SQL identifier (table or column name)."""
    if not isinstance(name, str) or not _IDENT_RE.fullmatch(name):
        raise StorageBackendError("Invalid SQL identifier.")
    return name


def adapt_sql(sql: str, *, dialect: str) -> str:
    """Adapt SQLite-style '?' placeholders for the target dialect.

    When dialect == 'sqlite', returns *sql* unchanged.
    When dialect == 'postgres', converts unquoted '?' parameter placeholders
    to '%s' while leaving single- and double-quoted SQL literals untouched.
    """
    if dialect == "sqlite":
        return sql
    if dialect != "postgres":
        raise StorageBackendError(f"Unsupported SQL dialect: {dialect}")

    out: list[str] = []
    in_single = False
    in_double = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'" and not in_double:
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("''")
                i += 2
                continue
            in_single = not in_single
            out.append(ch)
        elif ch == '"' and not in_single:
            if in_double and i + 1 < n and sql[i + 1] == '"':
                out.append('""')
                i += 2
                continue
            in_double = not in_double
            out.append(ch)
        elif ch == "?" and not in_single and not in_double:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def schema_version(conn: Any) -> int:
    """Return the active state schema version without leaking PRAGMA to callers.

    Backends may provide a ``schema_version()`` method or attribute; SQLite
    connections fall back to ``PRAGMA user_version``.
    """
    provider = getattr(conn, "schema_version", None)
    if callable(provider):
        return int(provider())
    if isinstance(provider, int):
        return provider
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row is not None else 0


def table_columns(conn: Any, table: str) -> list[str]:
    """Return ordered column names for *table* using backend metadata."""
    safe_table = validate_sql_identifier(table)
    provider = getattr(conn, "table_columns", None)
    if callable(provider):
        return [str(col) for col in provider(safe_table)]
    rows = conn.execute(f"PRAGMA table_info({safe_table})").fetchall()
    return [str(row[1]) for row in rows]


def check_integrity(conn: Any) -> str:
    """Run backend-appropriate database integrity check ('ok' when healthy)."""
    provider = getattr(conn, "check_integrity", None)
    if callable(provider):
        return str(provider())
    row = conn.execute("PRAGMA integrity_check").fetchone()
    return str(row[0]) if row is not None else "unknown"


def sqlite_application_id(conn: Any) -> int | None:
    """Return SQLite application_id when backed by SQLite, else None."""
    provider = getattr(conn, "application_id", None)
    if callable(provider):
        val = provider()
        return int(val) if val is not None else None
    row = conn.execute("PRAGMA application_id").fetchone()
    return int(row[0]) if row is not None else None


def resolve_storage_backend(environ: Mapping[str, str]) -> str:
    """Resolve and fail-closed validate AI_EARN_STORAGE_BACKEND.

    Defaults to 'sqlite'. If 'postgres' is requested, both psycopg and
    AI_EARN_POSTGRES_DSN must be present; never silently falls back to SQLite.
    """
    backend = environ.get("AI_EARN_STORAGE_BACKEND", "sqlite")
    if backend not in SUPPORTED_STORAGE_BACKENDS:
        raise StorageBackendError("Invalid AI_EARN_STORAGE_BACKEND; allowed: sqlite, postgres.")
    if backend == "postgres":
        dsn = environ.get("AI_EARN_POSTGRES_DSN", "").strip()
        if not dsn:
            raise StorageBackendError(
                "AI_EARN_STORAGE_BACKEND=postgres requires AI_EARN_POSTGRES_DSN; refusing to fall back to SQLite."
            )
        try:
            __import__("psycopg")
        except ImportError as exc:
            raise StorageBackendError(
                "AI_EARN_STORAGE_BACKEND=postgres requires psycopg; refusing to fall back to SQLite."
            ) from exc
    return backend
