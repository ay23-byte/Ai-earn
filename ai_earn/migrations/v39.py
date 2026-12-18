"""State schema migration v39: durable Feature 004 M2 product lifecycle.

The migration is create-only. It adds one authoritative lifecycle row and one
append-only transition history, both owner-scoped for SQLite/PostgreSQL parity.
Existing products, specifications, generation records, factory jobs and approval
gates are not rewritten; the lifecycle binds to their immutable IDs and hashes.
"""
from __future__ import annotations

import sqlite3
import time


_STATES_SQL = (
    "'IDEA','REQUIREMENTS','SPECIFICATION','FIT_EVALUATED','FIT_ACKNOWLEDGED',"
    "'GENERATION_QUEUED','GENERATING','BUILT','TESTED','REPAIRING','PREVIEW_READY',"
    "'OWNER_RELEASE_APPROVED','REJECTED','FAILED','CANCELLED'"
)

_V39_SCHEMA: dict[str, str] = {
    "product_lifecycles": f"""CREATE TABLE product_lifecycles (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    idea_id TEXT NOT NULL CHECK(length(idea_id)=32 AND idea_id NOT GLOB '*[^0-9a-f]*'),
    state TEXT NOT NULL CHECK(state IN ({_STATES_SQL})),
    requirements_json TEXT NOT NULL DEFAULT '[]' CHECK(length(requirements_json) BETWEEN 2 AND 16384),
    specification_id TEXT CHECK(specification_id IS NULL OR (length(specification_id)=32 AND specification_id NOT GLOB '*[^0-9a-f]*')),
    revision_id TEXT CHECK(revision_id IS NULL OR (length(revision_id)=32 AND revision_id NOT GLOB '*[^0-9a-f]*')),
    revision_hash TEXT CHECK(revision_hash IS NULL OR (length(revision_hash)=64 AND revision_hash NOT GLOB '*[^0-9a-f]*')),
    fit_evaluation_hash TEXT CHECK(fit_evaluation_hash IS NULL OR (length(fit_evaluation_hash)=64 AND fit_evaluation_hash NOT GLOB '*[^0-9a-f]*')),
    factory_job_id TEXT CHECK(factory_job_id IS NULL OR (length(factory_job_id)=32 AND factory_job_id NOT GLOB '*[^0-9a-f]*')),
    generation_id TEXT CHECK(generation_id IS NULL OR (length(generation_id)=32 AND generation_id NOT GLOB '*[^0-9a-f]*')),
    artifact_sha256 TEXT CHECK(artifact_sha256 IS NULL OR (length(artifact_sha256)=64 AND artifact_sha256 NOT GLOB '*[^0-9a-f]*')),
    repair_attempts INTEGER NOT NULL DEFAULT 0 CHECK(typeof(repair_attempts)='integer' AND repair_attempts BETWEEN 0 AND 5),
    max_repair_attempts INTEGER NOT NULL DEFAULT 3 CHECK(typeof(max_repair_attempts)='integer' AND max_repair_attempts BETWEEN 0 AND 5),
    failure_code TEXT NOT NULL DEFAULT '' CHECK(length(failure_code) <= 64),
    failure_detail TEXT NOT NULL DEFAULT '' CHECK(length(failure_detail) <= 1000),
    version INTEGER NOT NULL DEFAULT 1 CHECK(typeof(version)='integer' AND version >= 1),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at >= created_at),
    CHECK(repair_attempts <= max_repair_attempts),
    CHECK(factory_job_id IS NULL OR generation_id IS NULL),
    CHECK((revision_id IS NULL AND revision_hash IS NULL) OR (revision_id IS NOT NULL AND revision_hash IS NOT NULL))
)""",
    "product_lifecycle_events": f"""CREATE TABLE product_lifecycle_events (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    lifecycle_id TEXT NOT NULL CHECK(length(lifecycle_id)=32 AND lifecycle_id NOT GLOB '*[^0-9a-f]*'),
    sequence INTEGER NOT NULL CHECK(typeof(sequence)='integer' AND sequence >= 1),
    from_state TEXT CHECK(from_state IS NULL OR from_state IN ({_STATES_SQL})),
    to_state TEXT NOT NULL CHECK(to_state IN ({_STATES_SQL})),
    action TEXT NOT NULL CHECK(length(action) BETWEEN 1 AND 64),
    operation_key TEXT NOT NULL CHECK(length(operation_key) BETWEEN 8 AND 128),
    request_hash BLOB NOT NULL,
    actor_type TEXT NOT NULL CHECK(actor_type IN ('owner','system')),
    actor_id TEXT CHECK(actor_id IS NULL OR (length(actor_id)=32 AND actor_id NOT GLOB '*[^0-9a-f]*')),
    revision_id TEXT CHECK(revision_id IS NULL OR (length(revision_id)=32 AND revision_id NOT GLOB '*[^0-9a-f]*')),
    revision_hash TEXT CHECK(revision_hash IS NULL OR (length(revision_hash)=64 AND revision_hash NOT GLOB '*[^0-9a-f]*')),
    artifact_sha256 TEXT CHECK(artifact_sha256 IS NULL OR (length(artifact_sha256)=64 AND artifact_sha256 NOT GLOB '*[^0-9a-f]*')),
    repair_number INTEGER CHECK(repair_number IS NULL OR (typeof(repair_number)='integer' AND repair_number BETWEEN 1 AND 5)),
    details_json TEXT NOT NULL CHECK(length(details_json) BETWEEN 2 AND 8192),
    occurred_at INTEGER NOT NULL CHECK(typeof(occurred_at)='integer' AND occurred_at >= 0),
    UNIQUE(lifecycle_id, sequence),
    UNIQUE(owner_id, operation_key),
    CHECK((actor_type='owner' AND actor_id IS NOT NULL AND actor_id=owner_id) OR (actor_type='system' AND actor_id IS NULL)),
    CHECK((revision_id IS NULL AND revision_hash IS NULL) OR (revision_id IS NOT NULL AND revision_hash IS NOT NULL))
)""",
}

_V39_INDEXES: tuple[str, ...] = (
    "CREATE INDEX product_lifecycles_owner_state_idx "
    "ON product_lifecycles(owner_id, state, updated_at)",
    "CREATE INDEX product_lifecycles_idea_idx "
    "ON product_lifecycles(owner_id, idea_id, created_at)",
    "CREATE INDEX product_lifecycles_generation_idx "
    "ON product_lifecycles(owner_id, generation_id)",
    "CREATE INDEX product_lifecycle_events_history_idx "
    "ON product_lifecycle_events(owner_id, lifecycle_id, sequence)",
)


def apply(conn: sqlite3.Connection) -> None:
    """Apply v39 inside StateStorage's checked backup-first transaction."""
    for statement in _V39_SCHEMA.values():
        conn.execute(statement)
    for statement in _V39_INDEXES:
        conn.execute(statement)
    conn.execute(
        "INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (39, int(time.time()))
    )
    conn.execute("PRAGMA user_version = 39")
