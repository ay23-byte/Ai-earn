"""State schema migration v37: fit acknowledgment events.

Widens the enumerated ``product_specification_events.event_type`` CHECK constraint
to admit ``fit_acknowledged``. SQLite cannot alter a CHECK constraint in place, so
the table is rebuilt with the rename/copy/drop sequence already used by v35.

The constraint is *widened*, never removed: every previously permitted event type
is still enumerated and unknown types are still rejected by the engine. Existing
rows are copied verbatim with an explicit column list, so the append-only event
history, its idempotency keys and its foreign keys survive unchanged.
"""

import sqlite3
import time

_V37_EVENT_REVISION_INDEX = (
    "CREATE INDEX product_spec_events_revision_idx "
    "ON product_specification_events(specification_id, owner_id, revision_id, id)"
)

# Exactly the v34 enumeration plus 'fit_acknowledged'. Order is preserved so the
# rebuilt schema is a strict superset of the original.
_V37_EVENT_TYPES = (
    "'specification_created','revision_created','field_decisions_updated',"
    "'market_research_linked','revision_approved','revision_rejected',"
    "'factory_job_created','specification_archived','fit_acknowledged'"
)

_V37_EVENTS_SCHEMA = f"""CREATE TABLE product_specification_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    specification_id TEXT NOT NULL CHECK(length(specification_id)=32 AND specification_id NOT GLOB '*[^0-9a-f]*'),
    revision_id TEXT NOT NULL CHECK(length(revision_id)=32 AND revision_id NOT GLOB '*[^0-9a-f]*'),
    event_type TEXT NOT NULL CHECK(event_type IN ({_V37_EVENT_TYPES})),
    content_hash TEXT NOT NULL CHECK(length(content_hash)=64 AND content_hash NOT GLOB '*[^0-9a-f]*'),
    operation_key TEXT NOT NULL CHECK(length(operation_key) BETWEEN 8 AND 128),
    request_hash BLOB NOT NULL CHECK(typeof(request_hash)='blob' AND length(request_hash)=32),
    details_json TEXT NOT NULL CHECK(length(details_json) BETWEEN 2 AND 8192),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    UNIQUE(owner_id, operation_key),
    FOREIGN KEY(specification_id, owner_id) REFERENCES product_specifications(id, owner_id),
    FOREIGN KEY(revision_id, owner_id, specification_id) REFERENCES product_specification_revisions(id, owner_id, specification_id)
)"""


def apply(conn: sqlite3.Connection) -> None:
    """Apply v37 inside StateStorage's verified backup-first transaction."""
    conn.execute("ALTER TABLE product_specification_events RENAME TO product_specification_events_v37")
    conn.execute("DROP INDEX product_spec_events_revision_idx")
    conn.execute(_V37_EVENTS_SCHEMA)
    # Explicit column list: the rebuilt table has the same columns, but naming
    # them keeps the copy correct if a future revision reorders the schema.
    conn.execute(
        "INSERT INTO product_specification_events"
        "(id,owner_id,specification_id,revision_id,event_type,content_hash,operation_key,request_hash,details_json,created_at) "
        "SELECT id,owner_id,specification_id,revision_id,event_type,content_hash,operation_key,request_hash,details_json,created_at "
        "FROM product_specification_events_v37"
    )
    conn.execute("DROP TABLE product_specification_events_v37")
    conn.execute(_V37_EVENT_REVISION_INDEX)
    conn.execute(
        "INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (37, int(time.time()))
    )
    conn.execute("PRAGMA user_version = 37")
