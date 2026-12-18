"""SQLite-backed DatabaseBackend and session-bound UnitOfWork."""

from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager
import os
from typing import Any, Iterator

from .backend import AuthStoreProtocol, StateStoreProtocol, schema_version, table_columns


def sqlite_quick_check(connection: Any) -> tuple[str, ...]:
    """Run SQLite's quick structural check through the SQLite storage boundary."""
    return tuple(str(row[0]) for row in connection.execute("PRAGMA quick_check").fetchall())


def sqlite_has_foreign_key_violations(connection: Any) -> bool:
    """Return whether SQLite reports a foreign-key violation."""
    return connection.execute("PRAGMA foreign_key_check").fetchone() is not None


def sqlite_user_table_names(connection: Any) -> tuple[str, ...]:
    """List user-defined SQLite tables without exposing catalog SQL to callers."""
    rows = connection.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return tuple(str(row[0]) for row in rows)


class SqliteDatabaseBackend:
    """DatabaseBackend wrapping local AuthStorage and StateStorage instances."""

    def __init__(self, auth_store: AuthStoreProtocol, state_store: StateStoreProtocol) -> None:
        self._auth_store = auth_store
        self._state_store = state_store

    @property
    def backend_name(self) -> str:
        return "sqlite"

    def auth_transaction(self) -> AbstractContextManager[Any]:
        return self._auth_store.transaction()

    def state_transaction(self) -> AbstractContextManager[Any]:
        return self._state_store.transaction()

    def schema_version(self, conn: Any) -> int:
        return schema_version(conn)

    def table_columns(self, conn: Any, table: str) -> list[str]:
        return table_columns(conn, table)


class UnitOfWork:
    """Session-bound unit of work coordinating auth verification and state mutation.

    Works with local SQLite stores (preserving strict lock ordering and
    same-file rejection) as well as abstract backend implementations.
    """

    def __init__(self, auth: Any, state: Any) -> None:
        self._auth = auth
        self._state = state

    @contextmanager
    def authorized_transaction(self, token: str) -> Iterator[tuple[Any, str, int]]:
        from ..auth import AccessDenied, _token_hash
        from ..state_storage import SUPPORTED_STATE_VERSIONS, StateStorageError

        digest = _token_hash(token)
        if digest is None:
            raise AccessDenied("Authentication required.")

        auth_path = getattr(self._auth.storage, "path", None)
        state_path = getattr(self._state, "path", None)
        if auth_path is not None and state_path is not None:
            try:
                if os.path.samefile(auth_path, state_path):
                    raise StateStorageError("Authentication and state must use different files.")
            except OSError as exc:
                raise StateStorageError("Authentication or state database is unavailable.") from exc

        # Keep this order everywhere: auth before state, to avoid lock inversion.
        with self._auth.storage.transaction() as auth_conn:
            with self._state.transaction() as state_conn:
                now = int(self._auth.clock())
                session = auth_conn.execute(
                    "SELECT accounts.id, sessions.expires_at FROM sessions JOIN accounts ON accounts.id=sessions.account_id "
                    "WHERE sessions.token_hash=? AND sessions.revoked_at IS NULL AND sessions.expires_at>?",
                    (digest, now),
                ).fetchone()
                if session is None:
                    raise AccessDenied("Access denied.")
                actor_id = session["id"] if hasattr(session, "keys") or isinstance(session, dict) else session[0]
                expires_at = session["expires_at"] if hasattr(session, "keys") or isinstance(session, dict) else session[1]
                bind_owner = getattr(state_conn, "bind_owner", None)
                if callable(bind_owner):
                    bind_owner(str(actor_id))
                version = schema_version(state_conn)
                if version not in SUPPORTED_STATE_VERSIONS or version < 2:
                    raise StateStorageError("A supported state schema version is required.")
                yield state_conn, str(actor_id), now
                # Long-running operations cannot commit after the session expires.
                if int(expires_at) <= int(self._auth.clock()):
                    raise AccessDenied("Access denied.")
