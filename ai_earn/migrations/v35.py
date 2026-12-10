"""State schema migration v35: persistent, owner-scoped AI tool executions.

Expands the persisted approval argument bound so an approval can bind the exact
bounded file/build arguments, and adds an execution ledger with an idempotency
key, exact request digest, approval binding, cancellation state, timeout, result,
and failure metadata. Executions remain owner-scoped for SQLite and PostgreSQL
RLS generation.
"""

import sqlite3
import time

_MAX_ARGS_JSON = 32 * 1024 * 1024
_MAX_RESULT_JSON = 32 * 1024 * 1024

_V35_APPROVAL_INDEX = "CREATE UNIQUE INDEX ai_approvals_id_owner_idx ON ai_approvals(id, owner_id)"
_V35_EXECUTION_OWNER_INDEX = (
    "CREATE INDEX ai_tool_executions_owner_idx "
    "ON ai_tool_executions(owner_id, created_at DESC, id DESC)"
)
_V35_EXECUTION_APPROVAL_INDEX = (
    "CREATE UNIQUE INDEX ai_tool_executions_approval_idx "
    "ON ai_tool_executions(owner_id, approval_id) WHERE approval_id IS NOT NULL"
)

_V35_APPROVAL_SCHEMA = f"""CREATE TABLE ai_approvals (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    tool_name TEXT NOT NULL CHECK(length(tool_name) BETWEEN 1 AND 64 AND tool_name NOT GLOB '*[^A-Za-z0-9_.-]*'),
    args_json TEXT NOT NULL CHECK(length(args_json) BETWEEN 2 AND {_MAX_ARGS_JSON}),
    status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','expired','revoked')),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    expires_at INTEGER NOT NULL CHECK(typeof(expires_at)='integer' AND expires_at BETWEEN created_at AND 4102444800),
    decided_at INTEGER CHECK(decided_at IS NULL OR (typeof(decided_at)='integer' AND decided_at >= created_at)),
    UNIQUE(id, owner_id)
)"""

_V35_SCHEMA: dict[str, str] = {
    "ai_tool_executions": f"""CREATE TABLE ai_tool_executions (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    approval_id TEXT CHECK(approval_id IS NULL OR (length(approval_id)=32 AND approval_id NOT GLOB '*[^0-9a-f]*')),
    tool_name TEXT NOT NULL CHECK(length(tool_name) BETWEEN 1 AND 64 AND tool_name NOT GLOB '*[^A-Za-z0-9_.-]*'),
    args_json TEXT NOT NULL CHECK(length(args_json) BETWEEN 2 AND {_MAX_ARGS_JSON}),
    operation_key TEXT NOT NULL CHECK(length(operation_key) BETWEEN 8 AND 128),
    request_hash BLOB NOT NULL CHECK(typeof(request_hash)='blob' AND length(request_hash)=32),
    status TEXT NOT NULL CHECK(status IN ('running','succeeded','failed','cancelled','timed_out')),
    cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
    timeout_seconds INTEGER NOT NULL CHECK(typeof(timeout_seconds)='integer' AND timeout_seconds BETWEEN 1 AND 300),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    started_at INTEGER NOT NULL CHECK(typeof(started_at)='integer' AND started_at >= created_at),
    finished_at INTEGER CHECK(finished_at IS NULL OR (typeof(finished_at)='integer' AND finished_at >= started_at)),
    result_json TEXT CHECK(result_json IS NULL OR length(result_json) BETWEEN 2 AND {_MAX_RESULT_JSON}),
    error_code TEXT NOT NULL DEFAULT '' CHECK(length(error_code) BETWEEN 0 AND 64),
    error_message TEXT NOT NULL DEFAULT '' CHECK(length(error_message) BETWEEN 0 AND 1000),
    UNIQUE(owner_id, operation_key),
    UNIQUE(id, owner_id),
    FOREIGN KEY(approval_id, owner_id) REFERENCES ai_approvals(id, owner_id),
    CHECK((status = 'running' AND finished_at IS NULL) OR (status <> 'running' AND finished_at IS NOT NULL))
)""",
}


def apply(conn: sqlite3.Connection) -> None:
    """Apply v35 inside StateStorage's verified backup-first transaction."""
    conn.execute("ALTER TABLE ai_approvals RENAME TO ai_approvals_v22")
    conn.execute("DROP INDEX ai_approvals_id_owner_idx")
    conn.execute(_V35_APPROVAL_SCHEMA)
    conn.execute(
        "INSERT INTO ai_approvals(id,owner_id,tool_name,args_json,status,created_at,expires_at,decided_at) "
        "SELECT id,owner_id,tool_name,args_json,status,created_at,expires_at,decided_at FROM ai_approvals_v22"
    )
    conn.execute("DROP TABLE ai_approvals_v22")
    conn.execute(_V35_APPROVAL_INDEX)

    for statement in _V35_SCHEMA.values():
        conn.execute(statement)
    conn.execute(_V35_EXECUTION_OWNER_INDEX)
    conn.execute(_V35_EXECUTION_APPROVAL_INDEX)
    conn.execute(
        "INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (35, int(time.time()))
    )
    conn.execute("PRAGMA user_version = 35")
