"""Atomic repair-attempt allocation (spec section 11, decision D1).

The bound must hold under concurrent writers on both backends, so allocation is
a single conditional INSERT executed inside the caller's transaction -- never a
Python read followed by a Python write.

PostgreSQL::

    INSERT INTO ... SELECT ..., MAX(attempt_number)+1 FROM ... WHERE generation_id=?
    HAVING MAX(attempt_number) < cap

SQLite::

    same statement, executed under BEGIN IMMEDIATE (the mode StateStorage already
    uses), so the write lock is taken before the read and the engine serialises
    the max-and-insert.

``UNIQUE(generation_id, attempt_number)`` arbitrates any residual tie: a race
becomes a handled constraint violation, never a silently extra attempt.

**Limitation, stated precisely.** A unique violation does not merely fail one
statement; on PostgreSQL it aborts the surrounding transaction (25P02) and on
SQLite the repository's ``transaction()`` rolls back on any exception. So
"contention" here means *this allocation did not get a number, and the caller's
transaction must be retried as a whole* -- it is not a recoverable in-place
condition. The caller is responsible for the retry; this module does not retry
internally, because retrying inside a poisoned transaction cannot work.

The classifier is deliberately narrow: only a violation of
``UNIQUE(generation_id, attempt_number)`` counts as contention. Any other
integrity error (a duplicate primary key, a CHECK failure) is a defect and is
re-raised rather than swallowed as a race.

This module returns a small result object rather than raising for the ordinary
"cap reached" case, because hitting the cap is expected behaviour, not an error.
"""
from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import Any, Mapping

__all__ = [
    "AttemptAllocation",
    "MAX_ATTEMPTS",
    "attempt_count",
    "allocate_attempt",
    "cap_reached",
]

MAX_ATTEMPTS = 10


@dataclass(frozen=True)
class AttemptAllocation:
    """Outcome of an allocation attempt."""

    allocated: bool
    attempt_number: int | None
    reason: str = ""
    attempt_id: str | None = None
    """Primary key of the allocated row, so the caller can fill in the result.

    Allocation therefore happens before the build: the number is reserved, then
    updated with the outcome once the build finishes.
    """

    @property
    def cap_reached(self) -> bool:
        return not self.allocated and self.reason == "cap_reached"


def attempt_count(conn: Any, generation_id: str) -> int:
    """Number of attempt rows already recorded for a generation."""
    row = conn.execute(
        "SELECT COUNT(*) FROM product_generation_attempts WHERE generation_id=?",
        (generation_id,),
    ).fetchone()
    if row is None:
        return 0
    value = row[0]
    return int(value) if value is not None else 0


def allocate_attempt(
    conn: Any,
    *,
    owner_id: str,
    generation_id: str,
    kind: str,
    cap: int,
    outcome: str = "failed",
    error_class: str = "",
    duration_ms: int = 0,
    detail: str = "",
) -> AttemptAllocation:
    """Allocate the next attempt number, or report that the cap is reached.

    ``conn`` must already be inside a transaction. On SQLite that transaction is
    ``BEGIN IMMEDIATE``, which is what makes the conditional insert safe.
    """
    # Keep the caller's vocabulary validation, but derive the persisted kind
    # atomically from the database-allocated number below. A Python-side count
    # would label a resumed/concurrent attempt incorrectly.
    if kind not in {"initial", "repair"}:
        raise ValueError(f"kind must be 'initial' or 'repair', got {kind!r}")
    if outcome not in {"passed", "failed", "not_executed", "cancelled"}:
        raise ValueError(f"unsupported outcome {outcome!r}")
    if not isinstance(cap, int) or not 1 <= cap <= MAX_ATTEMPTS:
        raise ValueError(f"cap must be an integer between 1 and {MAX_ATTEMPTS}, got {cap!r}")
    if not isinstance(detail, str) or len(detail) > 4096:
        raise ValueError("detail must be a string of at most 4096 characters")

    # Identical text on both backends today: SQLite honours the conditional insert
    # under BEGIN IMMEDIATE, PostgreSQL under read-committed plus the UNIQUE
    # constraint. Kept as one constant so a genuine divergence has one home.
    statement = (
        "INSERT INTO product_generation_attempts"
        "(id,owner_id,generation_id,attempt_number,kind,outcome,error_class,duration_ms,detail,created_at) "
        "SELECT ?,?,?, COALESCE(MAX(attempt_number),0)+1, "
        "CASE WHEN COALESCE(MAX(attempt_number),0)=0 THEN 'initial' ELSE 'repair' END, "
        "?,?,?,?,? FROM product_generation_attempts WHERE generation_id=? "
        "HAVING COALESCE(MAX(attempt_number),0) < ?"
    )
    attempt_id = secrets.token_hex(16)
    try:
        cursor = conn.execute(
            statement,
            (
                attempt_id,
                owner_id,
                generation_id,
                outcome,
                error_class,
                int(duration_ms),
                detail,
                int(time.time()),
                generation_id,
                cap,
            ),
        )
    except Exception as exc:  # a UNIQUE tie means another writer won the same number
        # Narrow on purpose. An earlier revision accepted any message containing
        # "unique", which would have classed a duplicate primary key or any other
        # integrity failure as a benign race. Only the (generation_id,
        # attempt_number) constraint is contention; everything else is a defect.
        message = str(exc).lower()
        is_attempt_tie = (
            "unique" in message
            and (
                "product_generation_attempts.generation_id, product_generation_attempts.attempt_number"
                in message
                or "product_generation_attempts_generation_id_attempt_number" in message
                or "attempt_number" in message
            )
        )
        if is_attempt_tie:
            # The surrounding transaction is now aborted (PostgreSQL 25P02; SQLite
            # rolls back on any exception). The caller must retry the whole
            # transaction -- see this module's docstring.
            return AttemptAllocation(allocated=False, attempt_number=None, reason="contention")
        raise
    rowcount = getattr(cursor, "rowcount", None)
    if rowcount == 1:
        row = conn.execute(
            "SELECT attempt_number FROM product_generation_attempts WHERE id=?", (attempt_id,)
        ).fetchone()
        number = int(row[0]) if row and row[0] is not None else None
        return AttemptAllocation(allocated=True, attempt_number=number, attempt_id=attempt_id)
    # rowcount 0 (or -1 on some drivers) means the HAVING clause refused.
    return AttemptAllocation(allocated=False, attempt_number=None, reason="cap_reached")


def cap_reached(existing: Mapping[str, Any] | None = None) -> bool:
    """Convenience predicate used by the repair loop."""
    if not existing:
        return False
    return bool(existing.get("cap_reached"))
