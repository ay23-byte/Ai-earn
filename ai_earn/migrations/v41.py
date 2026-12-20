"""State schema migration v41: owner-bound provider consent for Feature 012."""
from __future__ import annotations

import sqlite3
import time

_V41_SCHEMA: dict[str, str] = {
    "product_generation_provider_consents": """CREATE TABLE product_generation_provider_consents (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    generation_id TEXT NOT NULL UNIQUE CHECK(length(generation_id)=32 AND generation_id NOT GLOB '*[^0-9a-f]*'),
    revision_id TEXT NOT NULL CHECK(length(revision_id)=32 AND revision_id NOT GLOB '*[^0-9a-f]*'),
    revision_hash TEXT NOT NULL CHECK(length(revision_hash)=64 AND revision_hash NOT GLOB '*[^0-9a-f]*'),
    provider TEXT NOT NULL CHECK(provider IN ('openai','ollama')),
    model TEXT NOT NULL CHECK(length(model) BETWEEN 1 AND 128),
    mode TEXT NOT NULL CHECK(mode IN ('external','local')),
    provider_config_sha256 TEXT NOT NULL CHECK(length(provider_config_sha256)=64 AND provider_config_sha256 NOT GLOB '*[^0-9a-f]*'),
    disclosure_version TEXT NOT NULL CHECK(length(disclosure_version) BETWEEN 1 AND 64),
    disclosure_text TEXT NOT NULL CHECK(length(disclosure_text) BETWEEN 1 AND 2048),
    disclosure_sha256 TEXT NOT NULL CHECK(length(disclosure_sha256)=64 AND disclosure_sha256 NOT GLOB '*[^0-9a-f]*'),
    consented_at INTEGER NOT NULL CHECK(typeof(consented_at)='integer' AND consented_at>=0),
    revoked_at INTEGER CHECK(revoked_at IS NULL OR (typeof(revoked_at)='integer' AND revoked_at>=consented_at)),
    revocation_code TEXT NOT NULL DEFAULT '' CHECK(length(revocation_code)<=64),
    FOREIGN KEY(generation_id) REFERENCES product_generations(id),
    CHECK((provider='openai' AND mode='external') OR (provider='ollama' AND mode='local')),
    CHECK((revoked_at IS NULL AND revocation_code='') OR (revoked_at IS NOT NULL AND revocation_code='owner_revoked'))
)"""
}

_V41_INDEXES: tuple[str, ...] = (
    "CREATE INDEX product_generation_provider_consents_owner_idx "
    "ON product_generation_provider_consents(owner_id,generation_id,revoked_at)",
)


def apply(conn: sqlite3.Connection) -> None:
    """Apply v41 inside StateStorage's verified backup-first transaction."""
    for statement in _V41_SCHEMA.values():
        conn.execute(statement)
    for statement in _V41_INDEXES:
        conn.execute(statement)
    conn.execute(
        "INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (41, int(time.time()))
    )
    conn.execute("PRAGMA user_version = 41")
