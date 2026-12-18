"""Cloud API & Worker environment bootstrap and PostgreSQL migration runner (PR #107)."""

from __future__ import annotations

import os
from typing import Any, Mapping

from ..agent.agent_hub import LocalAgentHub, ensure_agent_schema
from ..auth import AuthService
from ..observability import ObservabilityCollector
from ..production_config import cloud_production_summary
from ..storage.artifact_store import resolve_artifact_store
from ..storage.backend import StorageBackendError, create_storage_stores, resolve_storage_backend, validate_sql_identifier
from ..storage.postgres_backend import PostgresAuthStorage, PostgresStateStorage
from ..storage.s3_store import S3ArtifactStore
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


def verify_postgres_app_role(conn: Any, app_role: str = "ai_earn_app") -> dict[str, Any]:
    """Verify the runtime PostgreSQL role is non-superuser, NOBYPASSRLS, and append-only on audit logs."""
    role_ident = validate_sql_identifier(app_role)
    row = conn.execute(
        "SELECT rolsuper, rolbypassrls, rolcanlogin FROM pg_roles WHERE rolname = %s",
        (role_ident,),
    ).fetchone()
    issues: list[str] = []
    if row is None:
        return {
            "ok": False,
            "role": role_ident,
            "exists": False,
            "issues": [f"PostgreSQL runtime role '{role_ident}' does not exist."],
        }
    rolsuper = bool(row[0])
    rolbypassrls = bool(row[1])
    rolcanlogin = bool(row[2])
    if rolsuper:
        issues.append(f"Role '{role_ident}' must NOT have SUPERUSER.")
    if rolbypassrls:
        issues.append(f"Role '{role_ident}' must have NOBYPASSRLS.")
    if not rolcanlogin:
        issues.append(f"Role '{role_ident}' must allow LOGIN.")

    immutable_tables: dict[str, dict[str, bool]] = {}
    for tbl in ("state_audit", "state_operations"):
        upd = bool(conn.execute("SELECT has_table_privilege(%s, %s, 'UPDATE')", (role_ident, tbl)).fetchone()[0])
        dlt = bool(conn.execute("SELECT has_table_privilege(%s, %s, 'DELETE')", (role_ident, tbl)).fetchone()[0])
        immutable_tables[tbl] = {"update": upd, "delete": dlt}
        if upd or dlt:
            issues.append(f"Role '{role_ident}' must not have UPDATE/DELETE on '{tbl}'.")

    return {
        "ok": not issues,
        "role": role_ident,
        "exists": True,
        "rolsuper": rolsuper,
        "rolbypassrls": rolbypassrls,
        "rolcanlogin": rolcanlogin,
        "immutable_tables": immutable_tables,
        "issues": issues,
    }


def require_cloud_production_ready(
    environ: Mapping[str, str],
    *,
    include_api_controls: bool = True,
) -> dict[str, Any]:
    """Fail closed when the production checks for this Cloud role are not met."""
    summary = cloud_production_summary(environ, include_api_controls=include_api_controls)
    if not summary["ok"]:
        failed = [c["id"] for c in summary["checks"] if not c["passed"]]
        raise StorageBackendError(
            f"Cloud production environment validation failed closed ({', '.join(failed)})."
        )
    return summary


def run_cloud_preflight(
    environ: Mapping[str, str] | None = None,
    *,
    check_live_infra: bool = False,
) -> dict[str, Any]:
    """Evaluate production deployment configuration and optional live PG/S3 readiness."""
    env = os.environ if environ is None else environ
    summary = cloud_production_summary(env)
    report: dict[str, Any] = {
        "ok": summary["ok"],
        "env": env.get("AI_EARN_ENV", "development"),
        "infra_provisioned": summary["infra_provisioned"],
        "live_blocked": True,
        "config": summary,
    }
    if not check_live_infra or not summary["infra_provisioned"]:
        if check_live_infra and not summary["infra_provisioned"]:
            report["ok"] = False
            report["infra_error"] = "Production cloud infrastructure is not provisioned in environment."
        return report

    # Optional live infrastructure verification (PostgreSQL PITR/RLS/role + S3 bucket security)
    app_dsn = env.get("AI_EARN_POSTGRES_DSN", "").strip()
    admin_dsn = env.get("AI_EARN_POSTGRES_ADMIN_DSN", "").strip() or app_dsn
    app_role = env.get("AI_EARN_POSTGRES_APP_ROLE", "").strip() or "ai_earn_app"

    from tools.postgres_backup_drill import verify_postgres_backup_readiness

    pg_admin = PostgresStateStorage(dsn=admin_dsn, admin_dsn=admin_dsn, use_pool=False)
    try:
        with pg_admin.transaction() as conn:
            pg_report = verify_postgres_backup_readiness(conn, require_archive_mode=True)
            role_report = verify_postgres_app_role(conn, app_role=app_role)
    finally:
        pg_admin.close()

    artifact_store = resolve_artifact_store(env)
    if isinstance(artifact_store, S3ArtifactStore):
        s3_report = artifact_store.verify_bucket_security()
    else:
        s3_report = {"ok": False, "issues": ["Expected S3ArtifactStore in cloud production."]}

    report["postgres"] = pg_report
    report["postgres_role"] = role_report
    report["s3"] = s3_report
    report["ok"] = bool(summary["ok"] and pg_report["ok"] and role_report["ok"] and s3_report["ok"])
    return report


def run_cloud_migrations(environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Run idempotent latest PostgreSQL state schema, auth, worker, RLS, and app-role grants."""
    env = os.environ if environ is None else environ
    if env.get("AI_EARN_ENV", "").strip() == "production":
        require_cloud_production_ready(env, include_api_controls=False)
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
    if env.get("AI_EARN_ENV", "").strip() == "production":
        require_cloud_production_ready(env)
    require_postgres_backend(env)
    sec = load_cloud_security_config(env)
    auth_store, state_store = create_storage_stores(env, use_pool=True)
    artifact_store = resolve_artifact_store(env)
    from ..generation.provider_factory import generation_provider_from_env

    generation_provider = generation_provider_from_env()
    obs = ObservabilityCollector()
    auth_service = AuthService(auth_store)
    worker = CloudWorker(
        state_store,
        artifact_store=artifact_store,
        generation_provider=generation_provider,
        observability=obs,
    )
    agent_hub = LocalAgentHub(state_store)

    def _close_stores() -> None:
        try:
            auth_store.close()
        finally:
            state_store.close()

    return create_cloud_app(
        auth_service,
        state_store,
        artifact_store=artifact_store,
        generation_provider=generation_provider,
        worker=worker,
        agent_hub=agent_hub,
        security_config=sec,
        observability=obs,
        environ=env,
        on_shutdown=_close_stores,
    )
