"""State schema migration v38: generations and their attempt ledger.

Creates **two** tables. The second is easy to overlook, so it is stated first:

* ``product_generations`` -- the durable record of a requested generation: owner,
  specification revision, status, provider identity, and the ``operation_key`` /
  ``request_hash`` pair that makes acceptance idempotent
  (``UNIQUE(owner_id, operation_key)``). Status vocabulary is closed:
  ``queued``, ``generating``, ``cancelling``, ``ready``, ``failed``,
  ``not_executed``, ``cancelled``.
* ``product_generation_attempts`` -- the attempt ledger behind bounded repair.

Why a table rather than counting rows in Python: "repair is bounded" must hold
under concurrent writers, and a Python ``max(attempt_number) + 1`` followed by an
insert loses that race by construction. The bound is therefore expressed in the
database:

* ``UNIQUE(generation_id, attempt_number)`` turns a tie into a handled constraint
  violation instead of a silent extra row;
* ``CHECK(attempt_number BETWEEN 1 AND 10)`` bounds the row itself;
* allocation is a conditional insert (``HAVING`` under the cap) executed inside
  the writer's transaction, so the count and the insert cannot be separated.

This migration is **create-only**: no existing table is altered, no row is
rewritten, and no constraint on existing data is widened or removed. That keeps
the rollback surface to ``DROP TABLE`` of both tables and means the upgrade cannot
fail on data that was already present.

Schema accounting (verified via ``build_postgres_schema()``, not asserted from
memory): state tables **86 -> 88**, tenant/RLS-scoped tables **84 -> 86** (both new
tables carry ``owner_id`` and so are RLS-scoped), ``LATEST_SCHEMA_VERSION``
**37 -> 38**, three new indexes. An earlier draft of the plan said 86 -> 87,
having counted one table instead of two.

Consistent with v02..v37, it is applied by ``StateStorage`` inside a verified
backup-first transaction; this module only holds DDL.
"""

import sqlite3
import time

# Kept as a dict so the PostgreSQL schema builder can compile this migration
# exactly as it compiles every earlier one (build_postgres_schema() walks
# v02..LATEST and translates each CREATE statement), which keeps SQLite and
# PostgreSQL at 1-to-1 parity without a second hand-maintained DDL copy.
_V38_SCHEMA: dict[str, str] = {
    "product_generations": """CREATE TABLE product_generations (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    specification_id TEXT NOT NULL CHECK(length(specification_id)=32 AND specification_id NOT GLOB '*[^0-9a-f]*'),
    revision_id TEXT NOT NULL CHECK(length(revision_id)=32 AND revision_id NOT GLOB '*[^0-9a-f]*'),
    revision_hash TEXT NOT NULL CHECK(length(revision_hash)=64 AND revision_hash NOT GLOB '*[^0-9a-f]*'),
    operation_key TEXT NOT NULL CHECK(length(operation_key) BETWEEN 8 AND 128),
    request_hash BLOB NOT NULL,
    job_id TEXT,
    status TEXT NOT NULL CHECK(status IN ('queued','generating','cancelling','ready','failed','not_executed','cancelled')),
    mode TEXT NOT NULL CHECK(mode IN ('ai')),
    provider TEXT NOT NULL DEFAULT '',
    model TEXT,
    generation_mode TEXT NOT NULL CHECK(generation_mode IN ('simulated','local','external')),
    verified INTEGER NOT NULL DEFAULT 0 CHECK(verified IN (0,1)),
    max_repair_attempts INTEGER NOT NULL DEFAULT 3 CHECK(typeof(max_repair_attempts)='integer' AND max_repair_attempts BETWEEN 1 AND 10),
    cancellation_requested_at INTEGER,
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at >= 0),
    UNIQUE(owner_id, operation_key)
)""",
    "product_generation_attempts": """CREATE TABLE product_generation_attempts (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    generation_id TEXT NOT NULL CHECK(length(generation_id)=32 AND generation_id NOT GLOB '*[^0-9a-f]*'),
    attempt_number INTEGER NOT NULL CHECK(typeof(attempt_number)='integer' AND attempt_number BETWEEN 1 AND 10),
    kind TEXT NOT NULL CHECK(kind IN ('initial','repair')),
    outcome TEXT NOT NULL CHECK(outcome IN ('passed','failed','not_executed','cancelled')),
    error_class TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0 CHECK(typeof(duration_ms)='integer' AND duration_ms >= 0),
    detail TEXT NOT NULL DEFAULT '' CHECK(length(detail) <= 4096),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    UNIQUE(generation_id, attempt_number)
)""",
}

_V38_INDEXES: tuple[str, ...] = (
    "CREATE INDEX product_generation_attempts_generation_idx "
    "ON product_generation_attempts(generation_id, created_at)",
    "CREATE INDEX product_generations_owner_idx "
    "ON product_generations(owner_id, created_at)",
    "CREATE INDEX product_generations_spec_idx "
    "ON product_generations(specification_id, owner_id, created_at)",
)


def apply(conn: sqlite3.Connection) -> None:
    """Apply v38 inside StateStorage's verified backup-first transaction.

    Records the migration and advances ``user_version`` as v02..v37 do; without
    this the transaction would commit an unversioned change.
    """
    for statement in _V38_SCHEMA.values():
        conn.execute(statement)
    for statement in _V38_INDEXES:
        conn.execute(statement)
    conn.execute(
        "INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (38, int(time.time()))
    )
    conn.execute("PRAGMA user_version = 38")
