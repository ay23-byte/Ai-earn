"""Internal session-bound unit of work for local and abstracted state services.

Only trusted application composition may choose the auth and state stores.
This module is not a public API, OS security boundary, or per-record policy.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

from .auth import AuthService
from .state_storage import StateStorage
from .storage.sqlite_backend import UnitOfWork

__all__ = ["UnitOfWork", "_authorized_transaction"]


@contextmanager
def _authorized_transaction(
    auth: AuthService, state: StateStorage | Any, token: str
) -> Iterator[tuple[Any, str, int]]:
    """Hold auth then state locks, then validate session and derive its actor.

    Delegates to ``UnitOfWork(auth, state).authorized_transaction(token)`` so
    services stay decoupled from raw SQLite lock and PRAGMA internals while
    preserving exact lock ordering and expiry enforcement.
    """
    with UnitOfWork(auth, state).authorized_transaction(token) as ctx:
        yield ctx
