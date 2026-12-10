"""PostgreSQL DatabaseBackend, pooled Auth/State storage, and SKIP LOCKED queue claims."""

from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager
import os
import secrets
import time
from typing import Any, Callable, Iterator, Sequence

from ..postgres_adapter import PostgresAdapterUnavailable, set_owner_sql
from .backend import adapt_sql, validate_sql_identifier
from .postgres_schema import PostgresSchema, build_postgres_schema


# Shared transaction-scoped lock for the pilot account cap across API replicas.
_PILOT_REGISTRATION_LOCK_KEY = 0x41494541524E5049


def _normalize_cell(value: Any) -> Any:
    if isinstance(value, memoryview):
        return bytes(value)
    return value


def _adapt_pg_param(value: Any) -> Any:
    # All SQLite 0/1 flag columns are BIGINT in PostgreSQL (zero BOOLEAN columns);
    # normalize Python bools to 1/0 so psycopg3 never sends a PG boolean literal.
    if isinstance(value, bool):
        return 1 if value else 0
    return value


class HybridRow:
    """sqlite3.Row-compatible row supporting positional, named, dict(), and tuple unpacking."""

    __slots__ = ("_columns", "_index", "_values")

    def __init__(self, columns: Sequence[str], values: Sequence[Any]) -> None:
        self._columns = tuple(str(c) for c in columns)
        self._values = tuple(_normalize_cell(v) for v in values)
        self._index = {col: idx for idx, col in enumerate(self._columns)}

    def keys(self) -> tuple[str, ...]:
        return self._columns

    def get(self, key: str, default: Any = None) -> Any:
        idx = self._index.get(key)
        if idx is None:
            return default
        return self._values[idx]

    def __getitem__(self, key: int | slice | str) -> Any:
        if isinstance(key, str):
            return self._values[self._index[key]]
        return self._values[key]

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, HybridRow):
            return self._columns == other._columns and self._values == other._values
        if isinstance(other, tuple):
            return self._values == other
        return NotImplemented

    def __repr__(self) -> str:
        items = ", ".join(f"{k}={v!r}" for k, v in zip(self._columns, self._values))
        return f"HybridRow({items})"


class PostgresCursorAdapter:
    """Wraps a psycopg cursor so fetchone/fetchall/iter yield HybridRow."""

    def __init__(self, raw_cursor: Any) -> None:
        self._cursor = raw_cursor
        self._columns: tuple[str, ...] | None = None

    def _column_names(self) -> tuple[str, ...]:
        if self._columns is not None:
            return self._columns
        desc = getattr(self._cursor, "description", None)
        if not desc:
            self._columns = ()
            return self._columns
        names: list[str] = []
        for idx, col in enumerate(desc):
            name = getattr(col, "name", None)
            if name is None and isinstance(col, (tuple, list)) and col:
                name = col[0]
            names.append(str(name if name is not None else f"col_{idx}"))
        self._columns = tuple(names)
        return self._columns

    def _wrap(self, row: Any) -> Any:
        if row is None or isinstance(row, HybridRow):
            return row
        cols = self._column_names()
        if isinstance(row, dict):
            if not cols:
                cols = tuple(str(k) for k in row.keys())
            return HybridRow(cols, tuple(row[c] for c in cols))
        if not cols:
            cols = tuple(f"col_{i}" for i in range(len(row)))
        return HybridRow(cols, tuple(row))

    @property
    def description(self) -> Any:
        return getattr(self._cursor, "description", None)

    @property
    def rowcount(self) -> int:
        return int(getattr(self._cursor, "rowcount", -1))

    def fetchone(self) -> HybridRow | None:
        return self._wrap(self._cursor.fetchone())

    def fetchall(self) -> list[HybridRow]:
        return [self._wrap(row) for row in self._cursor.fetchall()]

    def __iter__(self) -> Iterator[HybridRow]:
        for row in self._cursor:
            yield self._wrap(row)


class PostgresConnectionAdapter:
    """DBConnection adapter translating '?' placeholders and providing schema metadata."""

    def __init__(self, raw_conn: Any) -> None:
        self._conn = raw_conn
        self._bound_owner: str | None = None

    def execute(self, sql: str, params: Sequence[Any] = ()) -> PostgresCursorAdapter:
        pg_sql = adapt_sql(sql, dialect="postgres")
        cur = self._conn.execute(pg_sql, tuple(_adapt_pg_param(p) for p in params))
        return PostgresCursorAdapter(cur)

    def executemany(self, sql: str, seq_of_params: Sequence[Sequence[Any]]) -> None:
        pg_sql = adapt_sql(sql, dialect="postgres")
        with self._conn.cursor() as cur:
            cur.executemany(
                pg_sql,
                [tuple(_adapt_pg_param(p) for p in row) for row in seq_of_params],
            )

    def bind_owner(self, owner_id: str) -> None:
        sql, params = set_owner_sql(owner_id)
        self._conn.execute(sql, params)
        self._bound_owner = owner_id

    @property
    def bound_owner(self) -> str | None:
        return self._bound_owner

    def schema_version(self) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM state_migrations"
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def table_columns(self, table: str) -> list[str]:
        safe_table = validate_sql_identifier(table)
        rows = self._conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s "
            "ORDER BY ordinal_position",
            (safe_table,),
        ).fetchall()
        return [str(row[0]) for row in rows]

    def table_exists(self, table: str) -> bool:
        safe_table = validate_sql_identifier(table)
        row = self._conn.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_name = %s",
            (safe_table,),
        ).fetchone()
        return row is not None

    def check_integrity(self) -> str:
        ver = self.schema_version()
        if ver <= 0:
            return "missing_schema"
        return "ok"

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()


def _require_postgres_dsn(dsn: str | None) -> str:
    resolved = (dsn if dsn is not None else os.environ.get("AI_EARN_POSTGRES_DSN", "")).strip()
    if not resolved:
        raise PostgresAdapterUnavailable(
            "No Postgres DSN configured; refusing to fall back to SQLite."
        )
    return resolved


def _import_psycopg() -> Any:
    try:
        return __import__("psycopg")
    except ImportError as exc:
        raise PostgresAdapterUnavailable(
            "psycopg is not installed; Postgres persistence is unavailable."
        ) from exc


class _ConnectionManager:
    """Manages optional psycopg_pool.ConnectionPool or explicit connection_factory."""

    def __init__(
        self,
        *,
        dsn: str | None = None,
        connection_factory: Callable[[str], Any] | None = None,
        use_pool: bool = True,
        min_size: int = 1,
        max_size: int = 8,
    ) -> None:
        self._factory = connection_factory
        if connection_factory is not None:
            self._dsn = dsn or ""
            self._pool: Any = None
            return
        self._dsn = _require_postgres_dsn(dsn)
        _import_psycopg()
        self._pool = None
        if use_pool:
            try:
                pool_mod = __import__("psycopg_pool")
                self._pool = pool_mod.ConnectionPool(
                    conninfo=self._dsn,
                    min_size=min_size,
                    max_size=max_size,
                    open=True,
                )
            except ImportError:
                self._pool = None

    @contextmanager
    def connection(self) -> Iterator[Any]:
        if self._factory is not None:
            conn = self._factory(self._dsn)
            try:
                yield conn
            finally:
                conn.close()
            return
        if self._pool is not None:
            with self._pool.connection() as conn:
                yield conn
            return
        psycopg = _import_psycopg()
        conn = psycopg.connect(self._dsn)
        try:
            yield conn
        finally:
            conn.close()

    def close(self) -> None:
        if self._pool is not None:
            self._pool.close()
            self._pool = None


class PostgresAuthStorage:
    """Pre-auth PostgreSQL storage implementing AuthStoreProtocol (no RLS on auth tables)."""

    def __init__(
        self,
        *,
        dsn: str | None = None,
        connection_factory: Callable[[str], Any] | None = None,
        use_pool: bool = True,
        min_size: int = 1,
        max_size: int = 8,
    ) -> None:
        self._manager = _ConnectionManager(
            dsn=dsn,
            connection_factory=connection_factory,
            use_pool=use_pool,
            min_size=min_size,
            max_size=max_size,
        )

    def lock_account_registration_capacity(self, conn: PostgresConnectionAdapter) -> None:
        """Serialize capped registration across replicas on the PostgreSQL server.

        Use READ COMMITTED so the account count statement sees commits made while
        waiting for the advisory lock, even if the database default is stricter.
        This must be the first SQL executed in the surrounding transaction.
        """
        conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        conn.execute("SELECT pg_advisory_xact_lock(?)", (_PILOT_REGISTRATION_LOCK_KEY,))

    def ensure_schema(self, schema: PostgresSchema | None = None) -> PostgresSchema:
        compiled = schema if schema is not None else build_postgres_schema()
        with self.transaction() as conn:
            for stmt in compiled.auth_statements:
                conn.execute(stmt)
        return compiled

    @contextmanager
    def transaction(self) -> Iterator[PostgresConnectionAdapter]:
        with self._manager.connection() as raw_conn:
            try:
                with raw_conn.transaction():
                    yield PostgresConnectionAdapter(raw_conn)
            except Exception:
                try:
                    raw_conn.rollback()
                except Exception:
                    pass
                raise

    def close(self) -> None:
        self._manager.close()


class PostgresStateStorage:
    """Owner-isolated PostgreSQL state store with current schema parity, RLS, and SKIP LOCKED claims."""

    def __init__(
        self,
        *,
        dsn: str | None = None,
        admin_dsn: str | None = None,
        connection_factory: Callable[[str], Any] | None = None,
        use_pool: bool = True,
        min_size: int = 1,
        max_size: int = 8,
    ) -> None:
        self._manager = _ConnectionManager(
            dsn=dsn,
            connection_factory=connection_factory,
            use_pool=use_pool,
            min_size=min_size,
            max_size=max_size,
        )
        self._admin_dsn = admin_dsn
        self._factory = connection_factory

    def ensure_schema(
        self,
        *,
        apply_rls: bool = True,
        schema: PostgresSchema | None = None,
    ) -> PostgresSchema:
        compiled = schema if schema is not None else build_postgres_schema()
        if self._admin_dsn is not None and self._factory is None:
            admin_mgr = _ConnectionManager(dsn=self._admin_dsn, use_pool=False)
            try:
                with admin_mgr.connection() as raw_conn:
                    self._apply_schema_on_connection(raw_conn, compiled, apply_rls=apply_rls)
            finally:
                admin_mgr.close()
        else:
            with self._manager.connection() as raw_conn:
                self._apply_schema_on_connection(raw_conn, compiled, apply_rls=apply_rls)
        return compiled

    @staticmethod
    def _apply_schema_on_connection(
        raw_conn: Any,
        compiled: PostgresSchema,
        *,
        apply_rls: bool,
    ) -> None:
        now = int(time.time())
        with raw_conn.transaction():
            for stmt in compiled.state_statements:
                raw_conn.execute(stmt)
            for stmt in compiled.deferred_constraints:
                raw_conn.execute(stmt)
            raw_conn.execute(
                "INSERT INTO state_migrations(version, applied_at) VALUES (%s, %s) "
                "ON CONFLICT (version) DO NOTHING",
                (compiled.state_version, now),
            )
            raw_conn.execute(
                "INSERT INTO state_meta(key, value) VALUES ('storage_backend', 'postgres') "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
            )
            if apply_rls:
                for stmt in compiled.rls_statements:
                    raw_conn.execute(stmt)

    @contextmanager
    def transaction(self, *, owner_id: str | None = None) -> Iterator[PostgresConnectionAdapter]:
        with self._manager.connection() as raw_conn:
            adapter = PostgresConnectionAdapter(raw_conn)
            try:
                with raw_conn.transaction():
                    if owner_id is not None:
                        adapter.bind_owner(owner_id)
                    yield adapter
            except Exception:
                try:
                    raw_conn.rollback()
                except Exception:
                    pass
                raise

    def claim_next_queued_task(
        self,
        *,
        now: int,
        lease_seconds: int,
        owner_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Atomically claim the next eligible queued task using FOR UPDATE SKIP LOCKED."""
        if not isinstance(lease_seconds, int) or not 1 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 1 and 3600.")
        with self.transaction(owner_id=owner_id) as conn:
            managed_filter = (
                "AND NOT EXISTS (SELECT 1 FROM task_associations a JOIN managed_task_pairs m "
                "ON m.id = a.id AND m.owner_id = a.owner_id "
                "WHERE a.queue_id = task_queue.id AND a.owner_id = task_queue.owner_id) "
            )
            if owner_id is not None:
                row = conn.execute(
                    "SELECT id, owner_id, title, priority, attempts, max_attempts, available_at, deadline_at "
                    "FROM task_queue "
                    "WHERE owner_id = %s AND status = 'queued' AND available_at <= %s "
                    "AND (deadline_at = 0 OR deadline_at > %s) "
                    "AND attempts < max_attempts "
                    + managed_filter
                    + "ORDER BY priority DESC, available_at ASC, id ASC "
                    "FOR UPDATE OF task_queue SKIP LOCKED LIMIT 1",
                    (owner_id, now, now),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, owner_id, title, priority, attempts, max_attempts, available_at, deadline_at "
                    "FROM task_queue "
                    "WHERE status = 'queued' AND available_at <= %s "
                    "AND (deadline_at = 0 OR deadline_at > %s) "
                    "AND attempts < max_attempts "
                    + managed_filter
                    + "ORDER BY priority DESC, available_at ASC, id ASC "
                    "FOR UPDATE OF task_queue SKIP LOCKED LIMIT 1",
                    (now, now),
                ).fetchone()
            if row is None:
                return None

            task_id = str(row["id"])
            task_owner = str(row["owner_id"])
            deadline_at = int(row["deadline_at"])
            lease_id = secrets.token_hex(16)
            lease_until = min(int(now) + int(lease_seconds), deadline_at) if deadline_at else int(now) + int(lease_seconds)
            new_attempts = int(row["attempts"]) + 1

            conn.execute(
                "INSERT INTO queue_leases(id, owner_id, queue_id, attempt, lease_until) "
                "VALUES (%s, %s, %s, %s, %s)",
                (lease_id, task_owner, task_id, new_attempts, lease_until),
            )
            conn.execute(
                "UPDATE task_queue SET status = 'leased', current_lease_id = %s, lease_until = %s, "
                "attempts = %s, updated_at = %s WHERE id = %s AND owner_id = %s",
                (lease_id, lease_until, new_attempts, now, task_id, task_owner),
            )
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) "
                "VALUES (%s, %s, 'queue_leased', 'task_queue', %s)",
                (now, task_owner, task_id),
            )
            return {
                "id": task_id,
                "owner_id": task_owner,
                "title": str(row["title"]),
                "lease_id": lease_id,
                "lease_until": lease_until,
                "attempts": new_attempts,
            }

    def close(self) -> None:
        self._manager.close()


class PostgresDatabaseBackend:
    """DatabaseBackend implementation backed by PostgresAuthStorage and PostgresStateStorage."""

    def __init__(self, auth_store: PostgresAuthStorage, state_store: PostgresStateStorage) -> None:
        self._auth_store = auth_store
        self._state_store = state_store

    @property
    def backend_name(self) -> str:
        return "postgres"

    def auth_transaction(self) -> AbstractContextManager[PostgresConnectionAdapter]:
        return self._auth_store.transaction()

    def state_transaction(self, *, owner_id: str | None = None) -> AbstractContextManager[PostgresConnectionAdapter]:
        return self._state_store.transaction(owner_id=owner_id)

    def schema_version(self, conn: Any) -> int:
        return int(conn.schema_version())

    def table_columns(self, conn: Any, table: str) -> list[str]:
        return [str(c) for c in conn.table_columns(table)]
