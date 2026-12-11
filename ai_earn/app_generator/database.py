"""Database schema and migration generator for supported application templates."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping


_RUNTIME_DIR = Path(__file__).parent / "runtime"


def generate_database_files(config: Mapping[str, Any]) -> dict[str, bytes]:
    """Create versioned SQLite DDL and the standard-library database module."""
    roles = [role for role in config.get("roles", []) if role in {"admin", "member", "student", "instructor", "customer", "visitor"}]
    if not roles:
        roles = ["visitor"]
    roles_sql = ",".join("'" + role + "'" for role in sorted(set(roles)))
    record_kinds = set(config.get("record_kinds", [])) | {"course", "product"}
    record_kinds = {kind for kind in record_kinds if kind in {
        "workspace_item", "enrollment", "learning_note", "coursework", "cart_item", "support_request", "plan_preference", "course", "product"
    }}
    kinds_sql = ",".join("'" + kind + "'" for kind in sorted(record_kinds))
    if not kinds_sql:
        kinds_sql = "'contact'"
    migration = f'''CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY CHECK(length(id)=32),
    email TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK(length(email) BETWEEN 3 AND 254),
    display_name TEXT NOT NULL CHECK(length(display_name) BETWEEN 1 AND 100),
    password_hash TEXT NOT NULL CHECK(length(password_hash) BETWEEN 40 AND 200),
    role TEXT NOT NULL CHECK(role IN ({roles_sql})),
    disabled INTEGER NOT NULL DEFAULT 0 CHECK(disabled IN (0,1)),
    created_at INTEGER NOT NULL CHECK(created_at >= 0)
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY CHECK(length(token_hash)=64),
    csrf_hash TEXT NOT NULL CHECK(length(csrf_hash)=64),
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL CHECK(expires_at >= 0),
    created_at INTEGER NOT NULL CHECK(created_at >= 0)
);
CREATE INDEX IF NOT EXISTS sessions_user_expiry_idx ON sessions(user_id,expires_at);
CREATE TABLE IF NOT EXISTS csrf_tokens (
    token_hash TEXT PRIMARY KEY CHECK(length(token_hash)=64),
    expires_at INTEGER NOT NULL CHECK(expires_at >= 0)
);
CREATE TABLE IF NOT EXISTS auth_attempts (
    email_key TEXT PRIMARY KEY CHECK(length(email_key)=64),
    failures INTEGER NOT NULL CHECK(failures >= 0),
    window_started INTEGER NOT NULL CHECK(window_started >= 0),
    locked_until INTEGER NOT NULL DEFAULT 0 CHECK(locked_until >= 0)
);
CREATE TABLE IF NOT EXISTS app_records (
    id TEXT PRIMARY KEY CHECK(length(id)=32),
    owner_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ({kinds_sql})),
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 120),
    description TEXT NOT NULL CHECK(length(description) BETWEEN 1 AND 1000),
    is_sample INTEGER NOT NULL DEFAULT 0 CHECK(is_sample IN (0,1)),
    created_at INTEGER NOT NULL CHECK(created_at >= 0)
);
CREATE INDEX IF NOT EXISTS app_records_owner_kind_idx ON app_records(owner_id,kind,created_at);
CREATE TABLE IF NOT EXISTS contact_messages (
    id TEXT PRIMARY KEY CHECK(length(id)=32),
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 100),
    email TEXT NOT NULL CHECK(length(email) BETWEEN 3 AND 254),
    message TEXT NOT NULL CHECK(length(message) BETWEEN 1 AND 2000),
    created_at INTEGER NOT NULL CHECK(created_at >= 0),
    status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','reviewed','closed'))
);
CREATE INDEX IF NOT EXISTS contact_messages_created_idx ON contact_messages(created_at);
'''
    db_runtime = (_RUNTIME_DIR / "database.py").read_bytes()
    config_bytes = json.dumps(config, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    return {
        "app/database.py": db_runtime,
        "app/migrations/0001_initial.sql": migration.encode("utf-8"),
        "app/app_config.json": config_bytes,
    }
