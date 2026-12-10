"""State schema migration v36: controlled distribution records.

Adds owner-scoped deployment/release history and action-bound distribution
approvals. Provider secrets and secret values are deliberately not stored.
"""

import sqlite3
import time


_V36_APPROVAL_INDEX = (
    "CREATE INDEX distribution_approvals_owner_idx "
    "ON distribution_approvals(owner_id, created_at DESC, id DESC)"
)
_V36_DEPLOYMENT_INDEX = (
    "CREATE INDEX deployment_releases_owner_idx "
    "ON deployment_releases(owner_id, created_at DESC, id DESC)"
)
_V36_DEPLOYMENT_PRODUCT_INDEX = (
    "CREATE INDEX deployment_releases_product_idx "
    "ON deployment_releases(product_id, owner_id, created_at DESC)"
)
_V36_DEPLOYMENT_EVENTS_INDEX = (
    "CREATE INDEX deployment_events_history_idx "
    "ON deployment_events(deployment_id, owner_id, created_at DESC, id DESC)"
)

_V36_SCHEMA: dict[str, str] = {
    "distribution_approvals": """CREATE TABLE distribution_approvals (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    action TEXT NOT NULL CHECK(action IN ('deployment_publish','deployment_rollback','marketplace_publish')),
    target_type TEXT NOT NULL CHECK(target_type IN ('deployment_release','marketplace_listing')),
    target_id TEXT NOT NULL CHECK(length(target_id)=32 AND target_id NOT GLOB '*[^0-9a-f]*'),
    request_hash BLOB NOT NULL CHECK(typeof(request_hash)='blob' AND length(request_hash)=32),
    operation_key TEXT NOT NULL CHECK(length(operation_key) BETWEEN 8 AND 128 AND operation_key NOT GLOB '*[^A-Za-z0-9_-]*'),
    status TEXT NOT NULL CHECK(status IN ('approved','consumed','rejected','expired','revoked')),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    expires_at INTEGER NOT NULL CHECK(typeof(expires_at)='integer' AND expires_at BETWEEN created_at AND 4102444800),
    decided_at INTEGER NOT NULL CHECK(typeof(decided_at)='integer' AND decided_at >= created_at),
    consumed_at INTEGER CHECK(consumed_at IS NULL OR (typeof(consumed_at)='integer' AND consumed_at >= decided_at)),
    UNIQUE(id, owner_id),
    UNIQUE(owner_id, operation_key),
    CHECK((status='consumed' AND consumed_at IS NOT NULL) OR (status<>'consumed')),
    CHECK((target_type='deployment_release' AND action IN ('deployment_publish','deployment_rollback')) OR (target_type='marketplace_listing' AND action='marketplace_publish'))
)""",
    "deployment_releases": """CREATE TABLE deployment_releases (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    product_id TEXT NOT NULL CHECK(length(product_id)=32 AND product_id NOT GLOB '*[^0-9a-f]*'),
    factory_job_id TEXT NOT NULL CHECK(length(factory_job_id)=32 AND factory_job_id NOT GLOB '*[^0-9a-f]*'),
    action TEXT NOT NULL CHECK(action IN ('deploy','rollback')),
    target TEXT NOT NULL CHECK(target IN ('preview','staging','production')),
    provider TEXT NOT NULL CHECK(provider IN ('manual_export')),
    status TEXT NOT NULL CHECK(status IN ('local_preview_only','awaiting_approval','approved','manual_export_ready','unverified','health_check_failed','manual_rollback_ready','rollback_unverified','provider_confirmed','failed','cancelled')),
    verification TEXT NOT NULL CHECK(verification IN ('local_only','unverified','manual_export_ready','provider_confirmed')),
    artifact_sha256 TEXT NOT NULL CHECK(length(artifact_sha256)=64 AND artifact_sha256 NOT GLOB '*[^0-9a-f]*'),
    specification_revision_id TEXT NOT NULL CHECK(length(specification_revision_id)=32 AND specification_revision_id NOT GLOB '*[^0-9a-f]*'),
    specification_revision_hash TEXT NOT NULL CHECK(length(specification_revision_hash)=64 AND specification_revision_hash NOT GLOB '*[^0-9a-f]*'),
    domain TEXT NOT NULL CHECK(length(domain)<=253),
    https_required INTEGER NOT NULL CHECK(https_required IN (0,1)),
    public_env_json TEXT NOT NULL CHECK(length(public_env_json) BETWEEN 2 AND 4000),
    secret_env_json TEXT NOT NULL CHECK(length(secret_env_json) BETWEEN 2 AND 2000),
    cost_estimate_minor INTEGER CHECK(cost_estimate_minor IS NULL OR (typeof(cost_estimate_minor)='integer' AND cost_estimate_minor BETWEEN 0 AND 1000000000000)),
    cost_currency TEXT NOT NULL CHECK(length(cost_currency)=3 AND cost_currency NOT GLOB '*[^A-Z]*'),
    cost_period TEXT NOT NULL CHECK(cost_period IN ('month','year','once','unknown')),
    cost_basis TEXT NOT NULL CHECK(length(cost_basis)<=500),
    deployment_url TEXT NOT NULL CHECK(length(deployment_url)<=2048),
    external_deployment_id TEXT NOT NULL CHECK(length(external_deployment_id)<=200),
    external_transaction_id TEXT NOT NULL CHECK(length(external_transaction_id)<=200),
    health_status TEXT NOT NULL CHECK(health_status IN ('not_checked','passed','failed','unverified')),
    health_checked_at INTEGER CHECK(health_checked_at IS NULL OR (typeof(health_checked_at)='integer' AND health_checked_at>=0)),
    rollback_of TEXT CHECK(rollback_of IS NULL OR (length(rollback_of)=32 AND rollback_of NOT GLOB '*[^0-9a-f]*')),
    approval_id TEXT CHECK(approval_id IS NULL OR (length(approval_id)=32 AND approval_id NOT GLOB '*[^0-9a-f]*')),
    export_ref TEXT NOT NULL CHECK(length(export_ref)<=1024),
    operation_key TEXT NOT NULL CHECK(length(operation_key) BETWEEN 8 AND 128 AND operation_key NOT GLOB '*[^A-Za-z0-9_-]*'),
    request_hash BLOB NOT NULL CHECK(typeof(request_hash)='blob' AND length(request_hash)=32),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at>=0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at>=created_at),
    UNIQUE(id, owner_id),
    UNIQUE(owner_id, operation_key),
    FOREIGN KEY(product_id, owner_id) REFERENCES products(id, owner_id),
    FOREIGN KEY(factory_job_id, owner_id) REFERENCES product_jobs(id, owner_id),
    FOREIGN KEY(rollback_of, owner_id) REFERENCES deployment_releases(id, owner_id),
    FOREIGN KEY(approval_id, owner_id) REFERENCES distribution_approvals(id, owner_id)
)""",
    "deployment_events": """CREATE TABLE deployment_events (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    deployment_id TEXT NOT NULL CHECK(length(deployment_id)=32 AND deployment_id NOT GLOB '*[^0-9a-f]*'),
    event TEXT NOT NULL CHECK(length(event) BETWEEN 1 AND 64),
    status TEXT NOT NULL CHECK(length(status) BETWEEN 1 AND 40),
    details_json TEXT NOT NULL CHECK(length(details_json) BETWEEN 2 AND 8000),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at>=0),
    FOREIGN KEY(deployment_id, owner_id) REFERENCES deployment_releases(id, owner_id)
)""",
}


def apply(conn: sqlite3.Connection) -> None:
    """Apply v36 inside StateStorage's verified backup-first transaction."""
    for statement in _V36_SCHEMA.values():
        conn.execute(statement)
    for statement in (
        _V36_APPROVAL_INDEX,
        _V36_DEPLOYMENT_INDEX,
        _V36_DEPLOYMENT_PRODUCT_INDEX,
        _V36_DEPLOYMENT_EVENTS_INDEX,
    ):
        conn.execute(statement)
    conn.execute(
        "INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (36, int(time.time()))
    )
    conn.execute("PRAGMA user_version = 36")
