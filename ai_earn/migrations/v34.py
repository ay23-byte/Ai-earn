"""State schema migration v34: owner-scoped product specifications.

Adds immutable specification revisions, provenance/approval history, and an
optional binding from an approved revision to a deterministic factory job.
"""

import sqlite3
import time

_V34_SPECIFICATION_PRODUCT_IDX = (
    "CREATE INDEX product_specifications_product_idx ON product_specifications(product_id, owner_id)"
)
_V34_SPECIFICATION_IDEA_IDX = (
    "CREATE INDEX product_specifications_idea_idx ON product_specifications(idea_id, owner_id)"
)
_V34_SPEC_REVISION_IDX = (
    "CREATE INDEX product_spec_revisions_spec_idx "
    "ON product_specification_revisions(specification_id, owner_id, revision_number)"
)
_V34_SPEC_EVENT_REVISION_IDX = (
    "CREATE INDEX product_spec_events_revision_idx "
    "ON product_specification_events(specification_id, owner_id, revision_id, id)"
)
_V34_SPEC_JOB_BINDING_REVISION_IDX = (
    "CREATE INDEX product_spec_job_bindings_revision_idx "
    "ON product_specification_job_bindings(revision_id, owner_id)"
)

_V34_SCHEMA: dict[str, str] = {
    "product_specifications": """CREATE TABLE product_specifications (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    product_id TEXT CHECK(product_id IS NULL OR (length(product_id)=32 AND product_id NOT GLOB '*[^0-9a-f]*')),
    idea_id TEXT CHECK(idea_id IS NULL OR (length(idea_id)=32 AND idea_id NOT GLOB '*[^0-9a-f]*')),
    product_type TEXT NOT NULL CHECK(product_type IN ('pdf_ebook','spreadsheet_xlsx','notion_template','python_tool','website_asset')),
    current_revision_number INTEGER NOT NULL CHECK(typeof(current_revision_number)='integer' AND current_revision_number BETWEEN 1 AND 1000000),
    status TEXT NOT NULL CHECK(status IN ('active','archived')),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at >= created_at),
    UNIQUE(id, owner_id),
    FOREIGN KEY(product_id, owner_id) REFERENCES products(id, owner_id),
    FOREIGN KEY(idea_id, owner_id) REFERENCES product_ideas(id, owner_id)
)""",
    "product_specification_revisions": """CREATE TABLE product_specification_revisions (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    specification_id TEXT NOT NULL CHECK(length(specification_id)=32 AND specification_id NOT GLOB '*[^0-9a-f]*'),
    revision_number INTEGER NOT NULL CHECK(typeof(revision_number)='integer' AND revision_number BETWEEN 1 AND 1000000),
    schema_version INTEGER NOT NULL CHECK(typeof(schema_version)='integer' AND schema_version BETWEEN 1 AND 1000),
    content_json TEXT NOT NULL CHECK(length(content_json) BETWEEN 2 AND 65536),
    provenance_json TEXT NOT NULL CHECK(length(provenance_json) BETWEEN 2 AND 32768),
    locked_fields_json TEXT NOT NULL CHECK(length(locked_fields_json) BETWEEN 2 AND 4096),
    content_hash TEXT NOT NULL CHECK(length(content_hash)=64 AND content_hash NOT GLOB '*[^0-9a-f]*'),
    generation_json TEXT NOT NULL CHECK(length(generation_json) BETWEEN 2 AND 4000),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    UNIQUE(id, owner_id),
    UNIQUE(id, owner_id, specification_id),
    UNIQUE(specification_id, owner_id, revision_number),
    FOREIGN KEY(specification_id, owner_id) REFERENCES product_specifications(id, owner_id)
)""",
    "product_specification_events": """CREATE TABLE product_specification_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    specification_id TEXT NOT NULL CHECK(length(specification_id)=32 AND specification_id NOT GLOB '*[^0-9a-f]*'),
    revision_id TEXT NOT NULL CHECK(length(revision_id)=32 AND revision_id NOT GLOB '*[^0-9a-f]*'),
    event_type TEXT NOT NULL CHECK(event_type IN ('specification_created','revision_created','field_decisions_updated','market_research_linked','revision_approved','revision_rejected','factory_job_created','specification_archived')),
    content_hash TEXT NOT NULL CHECK(length(content_hash)=64 AND content_hash NOT GLOB '*[^0-9a-f]*'),
    operation_key TEXT NOT NULL CHECK(length(operation_key) BETWEEN 8 AND 128),
    request_hash BLOB NOT NULL CHECK(typeof(request_hash)='blob' AND length(request_hash)=32),
    details_json TEXT NOT NULL CHECK(length(details_json) BETWEEN 2 AND 8192),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    UNIQUE(owner_id, operation_key),
    FOREIGN KEY(specification_id, owner_id) REFERENCES product_specifications(id, owner_id),
    FOREIGN KEY(revision_id, owner_id, specification_id) REFERENCES product_specification_revisions(id, owner_id, specification_id)
)""",
    "product_specification_job_bindings": """CREATE TABLE product_specification_job_bindings (
    job_id TEXT NOT NULL CHECK(length(job_id)=32 AND job_id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    specification_id TEXT NOT NULL CHECK(length(specification_id)=32 AND specification_id NOT GLOB '*[^0-9a-f]*'),
    revision_id TEXT NOT NULL CHECK(length(revision_id)=32 AND revision_id NOT GLOB '*[^0-9a-f]*'),
    revision_hash TEXT NOT NULL CHECK(length(revision_hash)=64 AND revision_hash NOT GLOB '*[^0-9a-f]*'),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    PRIMARY KEY(job_id, owner_id),
    FOREIGN KEY(job_id, owner_id) REFERENCES product_jobs(id, owner_id),
    FOREIGN KEY(specification_id, owner_id) REFERENCES product_specifications(id, owner_id),
    FOREIGN KEY(revision_id, owner_id, specification_id) REFERENCES product_specification_revisions(id, owner_id, specification_id)
)""",
}


def apply(conn: sqlite3.Connection) -> None:
    for statement in _V34_SCHEMA.values():
        conn.execute(statement)
    for statement in (
        _V34_SPECIFICATION_PRODUCT_IDX,
        _V34_SPECIFICATION_IDEA_IDX,
        _V34_SPEC_REVISION_IDX,
        _V34_SPEC_EVENT_REVISION_IDX,
        _V34_SPEC_JOB_BINDING_REVISION_IDX,
    ):
        conn.execute(statement)
    conn.execute(
        "INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (34, int(time.time()))
    )
    conn.execute("PRAGMA user_version = 34")
