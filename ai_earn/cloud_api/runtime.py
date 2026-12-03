"""Cloud API & Worker environment bootstrap and PostgreSQL migration runner (PR #107)."""

from __future__ import annotations

import os
from typing import Any, Mapping

from ..agent.agent_hub import LocalAgentHub, ensure_agent_schema
from ..auth import AuthService
from ..storage.artifact_store import resolve_artifact_store
from ..storage.backend import StorageBackendError, create_storage_stores, resolve_storage_backend, validate_sql_identifier
from ..storage.postgres_backend import PostgresAuthStorage, PostgresStateStorage
from ..worker.cloud_worker import CloudWorker, ensure_worker_schema
from .app import create_cloud_app
from .security import load_cloud_security_config


def require_postgres_backend(environ: Mapping[str, str]) -> str:
    """Validate that AI_EARN_STORAGE_BACKEND is explicitly 'postgres' (fail-closed)."""
    backend = resolve_storage_backend(environ)
    if backend != "postgres":
        raise StorageBackendError(
            "Cloud API and Cloud Worker require AI_EARN_STORAGE_BACKEND=postgres; refusing to use SQLite."
        )
    return backend


def run_cloud_migrations(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Run idempotent PostgreSQL v33, auth, worker, RLS, and app-role grants."""
    env = os.environ if environ is None else environ
    require_postgres_backend(env)

    app_dsn = env.get("AI_EARN_POSTGRES_DSN", "").strip()
    admin_dsn = env.get("AI_EARN_POSTGRES_ADMIN_DSN", "").strip() or app_dsn
    app_role = env.get("AI_EARN_POSTGRES_APP_ROLE", "").strip()
    if not app_role and admin_dsn != app_dsn:
        app_role = "ai_earn_app"

    auth_admin = PostgresAuthStorage(dsn=admin_dsn, use_pool=False)
    state_admin = PostgresStateStorage(dsn=admin_dsn, admin_dsn=admin_dsn, use_pool=False)
    try:
        auth_schema = auth_admin.ensure_schema()
        state_schema = state_admin.ensure_schema(apply_rls=True)
        ensure_worker_schema(state_admin, apply_rls=True)
        ensure_agent_schema(state_admin, apply_rls=True)
        if app_role:
            role_ident = validate_sql_identifier(app_role)
            with state_admin.transaction() as conn:
                conn.execute(f"GRANT USAGE ON SCHEMA public TO {role_ident}")
                conn.execute(
                    f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role_ident}"
                )
                conn.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role_ident}")
                conn.execute(f"REVOKE UPDATE, DELETE ON state_audit, state_operations FROM {role_ident}")
                conn.execute(
                    f"GRANT EXECUTE ON FUNCTION ai_earn_enqueue_due_schedules(BIGINT) TO {role_ident}"
                )
                conn.execute(
                    f"GRANT EXECUTE ON FUNCTION ai_earn_claim_next_worker_job(BIGINT, TEXT, BIGINT) TO {role_ident}"
                )
                conn.execute(
                    f"GRANT EXECUTE ON FUNCTION ai_earn_exchange_agent_pairing(TEXT, TEXT, TEXT, BIGINT) TO {role_ident}"
                )
                conn.execute(
                    f"GRANT EXECUTE ON FUNCTION ai_earn_authenticate_local_agent(TEXT, BIGINT) TO {role_ident}"
                )
        return {
            "ok": True,
            "schema_version": state_schema.state_version,
            "auth_tables": len(auth_schema.auth_tables),
            "state_tables": len(state_schema.all_state_tables),
            "rls_tables": len(state_schema.tenant_tables),
            "app_role_granted": app_role or None,
        }
    finally:
        auth_admin.close()
        state_admin.close()


def build_cloud_app_from_env(environ: Mapping[str, str] | None = None) -> Any:
    """Build the FastAPI Cloud API monolith from environment configuration."""
    env = os.environ if environ is None else environ
    require_postgres_backend(env)
    sec = load_cloud_security_config(env)
    auth_store, state_store = create_storage_stores(env, use_pool=True)
    artifact_store = resolve_artifact_store(env)
    auth_service = AuthService(auth_store)
    worker = CloudWorker(state_store, artifact_store=artifact_store)
    agent_hub = LocalAgentHub(state_store)
    return create_cloud_app(
        auth_service,
        state_store,
        artifact_store=artifact_store,
        worker=worker,
        agent_hub=agent_hub,
        security_config=sec,
        environ=env,
    )
