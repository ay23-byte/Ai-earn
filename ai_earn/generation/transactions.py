"""Owner-bound transactions for generation state and worker tables."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator


@contextmanager
def owner_transaction(store: Any, owner_id: str | None) -> Iterator[Any]:
    """Bind a PostgreSQL RLS actor before generation SQL, without SQLite branches.

    SQLite transactions have no ``bind_owner`` hook and remain unchanged. The
    PostgreSQL adapter exposes that hook to set the transaction-local
    ``app.owner_id`` policy variable. The caller must derive ``owner_id`` from an
    authenticated session or a verified durable worker lease, never from payload
    data alone.
    """
    if owner_id is not None and (
        not isinstance(owner_id, str) or len(owner_id) != 32 or any(
            char not in "0123456789abcdef" for char in owner_id
        )
    ):
        raise ValueError("Generation transaction owner identity is invalid.")
    with store.transaction() as connection:
        bind_owner = getattr(connection, "bind_owner", None)
        if owner_id is not None and callable(bind_owner):
            bind_owner(owner_id)
        yield connection
