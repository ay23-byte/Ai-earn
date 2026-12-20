"""State schema migration v40: immutable provider-call evidence for Feature 012."""
from __future__ import annotations

import sqlite3
import time

_V40_SCHEMA: dict[str, str] = {
    "product_generation_provider_events": """CREATE TABLE product_generation_provider_events (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    generation_id TEXT NOT NULL CHECK(length(generation_id)=32 AND generation_id NOT GLOB '*[^0-9a-f]*'),
    revision_id TEXT NOT NULL CHECK(length(revision_id)=32 AND revision_id NOT GLOB '*[^0-9a-f]*'),
    revision_hash TEXT NOT NULL CHECK(length(revision_hash)=64 AND revision_hash NOT GLOB '*[^0-9a-f]*'),
    provider_call_id TEXT NOT NULL CHECK(length(provider_call_id)=32 AND provider_call_id NOT GLOB '*[^0-9a-f]*'),
    stage TEXT NOT NULL CHECK(stage IN ('plan','source','repair')),
    event_kind TEXT NOT NULL CHECK(event_kind IN ('started','response_received','failed','outcome_unknown')),
    provider TEXT NOT NULL CHECK(provider IN ('ollama','openai')),
    model TEXT NOT NULL CHECK(length(model) BETWEEN 1 AND 128),
    mode TEXT NOT NULL CHECK(mode IN ('local','external')),
    request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64 AND request_sha256 NOT GLOB '*[^0-9a-f]*'),
    response_sha256 TEXT CHECK(response_sha256 IS NULL OR (length(response_sha256)=64 AND response_sha256 NOT GLOB '*[^0-9a-f]*')),
    usage_json TEXT NOT NULL DEFAULT '{"provenance":"unavailable"}' CHECK(length(usage_json) BETWEEN 2 AND 512),
    correlation_id TEXT CHECK(correlation_id IS NULL OR length(correlation_id) <= 128),
    error_code TEXT NOT NULL DEFAULT '' CHECK(length(error_code) <= 64),
    occurred_at INTEGER NOT NULL CHECK(typeof(occurred_at)='integer' AND occurred_at >= 0),
    FOREIGN KEY(generation_id) REFERENCES product_generations(id),
    UNIQUE(owner_id, provider_call_id, event_kind),
    CHECK((event_kind='response_received' AND response_sha256 IS NOT NULL AND error_code='') OR
          (event_kind='started' AND response_sha256 IS NULL AND error_code='') OR
          (event_kind IN ('failed','outcome_unknown') AND response_sha256 IS NULL AND error_code<>''))
)"""
}

_V40_INDEXES: tuple[str, ...] = (
    "CREATE INDEX product_generation_provider_events_history_idx "
    "ON product_generation_provider_events(owner_id, generation_id, occurred_at, id)",
    "CREATE INDEX product_generation_provider_events_call_idx "
    "ON product_generation_provider_events(owner_id, provider_call_id)",
)


def apply(conn: sqlite3.Connection) -> None:
    """Apply v40 inside StateStorage's verified backup-first transaction."""
    for statement in _V40_SCHEMA.values():
        conn.execute(statement)
    for statement in _V40_INDEXES:
        conn.execute(statement)
    conn.execute(
        "INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (40, int(time.time()))
    )
    conn.execute("PRAGMA user_version = 40")
