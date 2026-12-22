"""PR #107 tests: Dockerfiles, staging Compose, Cloud API/Worker entrypoints, probes, and backup drills."""

from __future__ import annotations

import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.cloud_api import (
    SECURITY_HEADERS,
    CloudSecurityError,
    build_cloud_app_from_env,
    create_cloud_app,
    load_cloud_security_config,
    require_postgres_backend,
    run_cloud_migrations,
)
from ai_earn.cloud_api.__main__ import main as cloud_api_cli
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage import StorageBackendError, resolve_artifact_store
from ai_earn.storage.postgres_schema import build_postgres_schema
from ai_earn.worker.__main__ import main as worker_cli
from tools.postgres_backup_drill import main as backup_drill_cli, redact_dsn, verify_postgres_backup_readiness

ROOT = Path(__file__).resolve().parents[1]

try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient

    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False


class _FakeClock:
    def __init__(self, now: int = 1_800_000_000) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


class _FakeBotoModule:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    def client(self, service: str, **kwargs: object) -> object:
        self.calls.append((service, kwargs))
        return object()


class _FakePGResult:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self._rows = rows

    def fetchone(self) -> tuple[object, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[object, ...]]:
        return list(self._rows)


class _FakePGConn:
    def __init__(
        self,
        *,
        wal_level: str = "replica",
        archive_mode: str = "on",
        schema_version: int = LATEST_SCHEMA_VERSION,
        missing_rls_table: str | None = None,
    ) -> None:
        self._wal_level = wal_level
        self._archive_mode = archive_mode
        self._schema_version = schema_version
        self._tenant_tables = set(build_postgres_schema().tenant_tables)
        self._missing_rls_table = missing_rls_table

    def execute(self, sql: str) -> _FakePGResult:
        if "SHOW wal_level" in sql:
            return _FakePGResult([(self._wal_level,)])
        if "SHOW archive_mode" in sql:
            return _FakePGResult([(self._archive_mode,)])
        if "SELECT MAX(version) FROM state_migrations" in sql:
            return _FakePGResult([(self._schema_version,)])
        if "FROM pg_class c" in sql:
            rows: list[tuple[object, ...]] = []
            for name in sorted(self._tenant_tables):
                enforced = name != self._missing_rls_table
                rows.append((name, enforced, enforced))
            return _FakePGResult(rows)
        raise AssertionError(f"Unexpected SQL: {sql}")


class TestDockerAndWorkflowConsolidation(unittest.TestCase):
    def test_dockerfile_dockerignore_and_compose_staging_invariants(self) -> None:
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
        compose = (ROOT / "docker-compose.staging.yml").read_text(encoding="utf-8")

        self.assertIn("AS builder", dockerfile)
        self.assertIn("AS runtime", dockerfile)
        self.assertIn("USER 10001:10001", dockerfile)
        self.assertIn("HEALTHCHECK", dockerfile)
        self.assertIn('CMD ["python", "-m", "ai_earn.cloud_api", "serve"]', dockerfile)

        for ignored in (".env", "*.sqlite3", ".git", "*.pem", "*.key", "tests", "docs"):
            self.assertIn(ignored, dockerignore)

        for service in ("postgres:", "minio:", "minio-init:", "migrate:", "api:", "worker:"):
            self.assertIn(service, compose)
        self.assertIn("NOBYPASSRLS", compose)
        self.assertIn("wal_level=replica", compose)
        self.assertIn("AI_EARN_STORAGE_BACKEND: postgres", compose)
        self.assertIn("AI_EARN_ARTIFACT_BACKEND: s3", compose)
        self.assertIn("127.0.0.1:8000:8000", compose)

    def test_duplicate_marketplace_workflow_consolidated_and_staging_ci_added(self) -> None:
        self.assertFalse((ROOT / ".github" / "workflows" / "marketplace_live_harness.yml").exists())
        smoke_wf = (ROOT / ".github" / "workflows" / "live_marketplace_smoke.yml").read_text(encoding="utf-8")
        self.assertIn("provider:", smoke_wf)
        self.assertIn('default: "shopify_etsy"', smoke_wf)
        self.assertIn("allow_live_write:", smoke_wf)
        self.assertIn("--require-configured", smoke_wf)
        self.assertIn("--provider shopify --provider etsy", smoke_wf)
        self.assertIn("tools.marketplace_live_harness", smoke_wf)

        staging_wf = (ROOT / ".github" / "workflows" / "cloud_staging.yml").read_text(encoding="utf-8")
        self.assertIn("container-build-and-scan:", staging_wf)
        self.assertIn("staging-compose-smoke:", staging_wf)
        self.assertIn("staging-deploy:", staging_wf)
        self.assertIn("if: github.event_name == 'workflow_dispatch' && inputs.deploy_staging", staging_wf)
        self.assertNotIn("github.ref == 'refs/heads/main' && github.event_name == 'push'", staging_wf)
        self.assertIn("tools.staging_smoke", staging_wf)
        self.assertIn("tools.postgres_backup_drill", staging_wf)

        backup_doc = (ROOT / "docs" / "BACKUP_AND_RECOVERY.md").read_text(encoding="utf-8")
        runbook_doc = (ROOT / "docs" / "OPERATIONAL_RUNBOOKS.md").read_text(encoding="utf-8")
        self.assertIn("PostgreSQL PITR", backup_doc)
        self.assertIn("docker-compose.staging.yml", runbook_doc)


class TestCloudRuntimeAndEntrypoints(unittest.TestCase):
    def test_cloud_entrypoints_fail_closed_without_postgres(self) -> None:
        with self.assertRaises(StorageBackendError):
            require_postgres_backend({})
        with self.assertRaises(StorageBackendError):
            require_postgres_backend({"AI_EARN_STORAGE_BACKEND": "sqlite"})
        with self.assertRaises(StorageBackendError):
            run_cloud_migrations({"AI_EARN_STORAGE_BACKEND": "sqlite"})
        with self.assertRaises(StorageBackendError):
            build_cloud_app_from_env({"AI_EARN_STORAGE_BACKEND": "postgres"})

        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(cloud_api_cli(["migrate"], {}, out, err), 2)
        self.assertIn("postgres", err.getvalue().lower())

        out2, err2 = io.StringIO(), io.StringIO()
        self.assertEqual(worker_cli(["--once"], {}, out2, err2), 2)
        self.assertIn("postgres", err2.getvalue().lower())

    def test_security_config_rejects_insecure_cookies_in_production(self) -> None:
        with self.assertRaises(CloudSecurityError):
            load_cloud_security_config(
                {
                    "AI_EARN_ENV": "production",
                    "AI_EARN_ALLOWED_HOSTS": "api.example.com",
                    "AI_EARN_ALLOWED_ORIGINS": "https://app.example.com",
                    "AI_EARN_ALLOW_INSECURE_HTTP_COOKIES": "1",
                }
            )
        staging_cfg = load_cloud_security_config(
            {
                "AI_EARN_ENV": "test",
                "AI_EARN_ALLOWED_HOSTS": "127.0.0.1",
                "AI_EARN_ALLOWED_ORIGINS": "http://127.0.0.1:8000",
                "AI_EARN_ALLOW_INSECURE_HTTP_COOKIES": "1",
            }
        )
        self.assertFalse(staging_cfg.require_https_cookies)
        self.assertEqual(staging_cfg.session_cookie_name, "ai_earn_session")

        prod_cfg = load_cloud_security_config(
            {
                "AI_EARN_ENV": "production",
                "AI_EARN_ALLOWED_HOSTS": "api.example.com",
                "AI_EARN_ALLOWED_ORIGINS": "https://app.example.com",
            }
        )
        self.assertTrue(prod_cfg.require_https_cookies)
        self.assertEqual(prod_cfg.session_cookie_name, "__Host-ai_earn_session")

    def test_s3_store_configures_minio_endpoint_path_style_and_sse(self) -> None:
        fake_boto = _FakeBotoModule()
        with patch.dict("sys.modules", {"boto3": fake_boto}):
            store = resolve_artifact_store(
                {
                    "AI_EARN_ARTIFACT_BACKEND": "s3",
                    "AI_EARN_S3_BUCKET": "ai-earn-staging",
                    "AI_EARN_S3_ENDPOINT_URL": "http://minio:9000",
                    "AI_EARN_S3_REGION": "us-east-1",
                    "AI_EARN_S3_SSE": "none",
                }
            )
        self.assertEqual(store.bucket, "ai-earn-staging")  # type: ignore[attr-defined]
        self.assertIsNone(store._sse)  # type: ignore[attr-defined]
        self.assertEqual(len(fake_boto.calls), 1)
        svc, kwargs = fake_boto.calls[0]
        self.assertEqual(svc, "s3")
        self.assertEqual(kwargs["endpoint_url"], "http://minio:9000")

    def test_postgres_backup_drill_readiness_and_redaction(self) -> None:
        self.assertEqual(
            redact_dsn("postgresql://postgres:supersecret@db.internal:5432/ai_earn_staging"),
            "postgresql://db.internal:5432/ai_earn_staging",
        )
        ok_report = verify_postgres_backup_readiness(_FakePGConn(), require_archive_mode=True)
        self.assertTrue(ok_report["ok"])
        self.assertEqual(ok_report["schema_version"], LATEST_SCHEMA_VERSION)

        bad_wal = verify_postgres_backup_readiness(_FakePGConn(wal_level="minimal"))
        self.assertFalse(bad_wal["ok"])

        bad_rls = verify_postgres_backup_readiness(_FakePGConn(missing_rls_table="products"))
        self.assertFalse(bad_rls["ok"])
        self.assertEqual(bad_rls["missing_rls_tables"], ["products"])

        self.assertEqual(backup_drill_cli(["--json"], {}), 2)

    def test_worker_rls_security_definer_functions_and_runtime_grants(self) -> None:
        from ai_earn.worker.cloud_worker import _POSTGRES_WORKER_RLS

        rls_sql = "\n".join(_POSTGRES_WORKER_RLS)
        self.assertIn("SECURITY DEFINER", rls_sql)
        self.assertIn("ai_earn_enqueue_due_schedules", rls_sql)
        self.assertIn("ai_earn_claim_next_worker_job", rls_sql)
        self.assertIn("FOR UPDATE OF w SKIP LOCKED", rls_sql)
        self.assertIn("REVOKE ALL ON FUNCTION ai_earn_claim_next_worker_job", rls_sql)

        runtime_src = (ROOT / "ai_earn" / "cloud_api" / "runtime.py").read_text(encoding="utf-8")
        self.assertIn("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO", runtime_src)
        self.assertIn("GRANT EXECUTE ON FUNCTION ai_earn_enqueue_due_schedules", runtime_src)
        self.assertIn("GRANT EXECUTE ON FUNCTION ai_earn_claim_next_worker_job", runtime_src)


@unittest.skipUnless(_HAS_FASTAPI, "requires optional FastAPI/httpx from requirements-cloud.txt")
class TestCloudAPIProbesAndStaticServing(unittest.TestCase):
    def _make_stores(self, tmp: str):
        priv = Path(tmp) / "private"
        if os.name == "nt":
            from ai_earn.windows_security import create_private_directory

            create_private_directory(priv)
        else:
            priv.mkdir(mode=0o700)
        clock = _FakeClock()
        auth_store = AuthStorage(priv / "auth.sqlite3")
        with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
            auth = AuthService(auth_store, clock)
            auth.register("stage_user", "StrongPass!123456")
        state = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
        for ver in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(state, f"migrate_to_v{ver}")(priv / f"before-v{ver}.sqlite3", confirmed=True)
        return auth, state

    def test_readyz_fails_closed_and_static_shell_enforces_allowlist(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            auth, state = self._make_stores(tmp)

            class _HealthyStore:
                def healthcheck(self) -> bool:
                    return True

            sec = load_cloud_security_config(
                {
                    "AI_EARN_ENV": "test",
                    "AI_EARN_ALLOWED_HOSTS": "127.0.0.1,testserver",
                    "AI_EARN_ALLOWED_ORIGINS": "http://127.0.0.1:8000",
                    "AI_EARN_ALLOW_INSECURE_HTTP_COOKIES": "1",
                }
            )
            app = create_cloud_app(
                auth,
                state,
                artifact_store=_HealthyStore(),  # type: ignore[arg-type]
                security_config=sec,
            )
            client = TestClient(app, base_url="http://127.0.0.1:8000")

            # Ready probe passes when DB + Auth + ArtifactStore are healthy
            rz = client.get("/readyz")
            self.assertEqual(rz.status_code, 200)
            self.assertEqual(rz.json()["data"]["status"], "ready")

            # Static shell allowlist serves dashboard assets with strict CSP, and blocks secrets
            idx = client.get("/")
            self.assertEqual(idx.status_code, 200)
            for hdr, expected in SECURITY_HEADERS.items():
                self.assertEqual(idx.headers.get(hdr), expected)
            self.assertEqual(client.get("/.env").status_code, 404)
            self.assertEqual(client.get("/state.sqlite3").status_code, 404)

            # Staging HTTP cookie mode works over http://127.0.0.1:8000
            csrf = client.get("/api/v1/csrf").json()["data"]["csrf_token"]
            login = client.post(
                "/api/v1/auth/login",
                json={"username": "stage_user", "password": "StrongPass!123456"},
                headers={"Origin": "http://127.0.0.1:8000", "X-CSRF-Token": csrf},
            )
            self.assertEqual(login.status_code, 200)
            self.assertEqual(client.get("/api/v1/me").status_code, 200)

            # /readyz fails closed (503) if auth_service.storage raises
            with patch.object(auth.storage, "transaction", side_effect=RuntimeError("auth db down")):
                rz_auth_down = client.get("/readyz")
                self.assertEqual(rz_auth_down.status_code, 503)

            # /readyz fails closed (503) if state_storage raises
            with patch.object(state, "transaction", side_effect=RuntimeError("state db down")):
                rz_state_down = client.get("/readyz")
                self.assertEqual(rz_state_down.status_code, 503)


if __name__ == "__main__":
    unittest.main()
