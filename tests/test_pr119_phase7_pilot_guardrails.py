"""PR #119 tests: Phase 7 controlled pilot guardrails & anonymized product-validation telemetry."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import threading
import tempfile
import unittest
from unittest.mock import patch

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.cloud_api.security import (
    CloudSecurityError,
    load_cloud_security_config,
    load_pilot_access_config,
)
from ai_earn.customers import Customers
from ai_earn.observability import ObservabilityCollector
from ai_earn.pilot_telemetry import collect_pilot_telemetry
from ai_earn.production_config import validate_cloud_production
from ai_earn.service_workspace import Proposals
from ai_earn.services import Services
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage.postgres_backend import PostgresAuthStorage, PostgresConnectionAdapter
from ai_earn.worker.cloud_worker import CloudWorker
from tools.pilot_status import main as pilot_status_main

try:
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover - optional Cloud API dependency
    TestClient = None  # type: ignore[assignment,misc]

from ai_earn.cloud_api.app import create_cloud_app

_ROOT = Path(__file__).resolve().parent.parent


def _make_private_dir(path: Path) -> None:
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(path)
    else:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)


def _setup_stores(tmp: str) -> tuple[Path, AuthStorage, StateStorage, AuthService]:
    priv = Path(tmp) / "priv"
    _make_private_dir(priv)
    auth_store = AuthStorage(priv / "auth.sqlite3", create=True)
    state_store = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
    for ver in range(2, LATEST_SCHEMA_VERSION + 1):
        getattr(state_store, f"migrate_to_v{ver}")(priv / f"before-v{ver}.sqlite3", confirmed=True)
    return priv, auth_store, state_store, AuthService(auth_store)


class TestPhase7PilotGuardrailsAndTelemetry(unittest.TestCase):
    def test_pilot_access_config_fail_closed_validation(self) -> None:
        default_cfg = load_pilot_access_config({})
        self.assertEqual(default_cfg.mode, "off")
        self.assertFalse(default_cfg.invite_required)
        self.assertTrue(default_cfg.registration_open)
        self.assertIsNone(default_cfg.max_users)

        with self.assertRaises(CloudSecurityError):
            load_pilot_access_config({"AI_EARN_PILOT_MODE": "everyone"})
        with self.assertRaises(CloudSecurityError):
            load_pilot_access_config({"AI_EARN_PILOT_MODE": "invite_only"})
        with self.assertRaises(CloudSecurityError):
            load_pilot_access_config(
                {"AI_EARN_PILOT_MODE": "invite_only", "AI_EARN_PILOT_INVITE_CODES": "too-short"}
            )
        with self.assertRaises(CloudSecurityError):
            load_pilot_access_config(
                {"AI_EARN_PILOT_MODE": "invite_only", "AI_EARN_PILOT_INVITE_CODES": "bad code with spaces"}
            )
        with self.assertRaises(CloudSecurityError):
            load_pilot_access_config({"AI_EARN_PILOT_MAX_USERS": "0"})
        with self.assertRaises(CloudSecurityError):
            load_pilot_access_config({"AI_EARN_PILOT_MAX_USERS": "not-an-int"})

        cfg = load_pilot_access_config(
            {
                "AI_EARN_PILOT_MODE": "invite_only",
                "AI_EARN_PILOT_INVITE_CODES": "pilot-invite-alpha-01, pilot-invite-beta-02",
                "AI_EARN_PILOT_MAX_USERS": "25",
            }
        )
        self.assertTrue(cfg.invite_required)
        self.assertTrue(cfg.registration_open)
        self.assertEqual(cfg.max_users, 25)
        self.assertTrue(cfg.invite_code_valid("pilot-invite-alpha-01"))
        self.assertTrue(cfg.invite_code_valid("pilot-invite-beta-02"))
        self.assertFalse(cfg.invite_code_valid("wrong-invite-code-99"))

    def test_validate_cloud_production_enforces_pilot_policy(self) -> None:
        base_env = {
            "AI_EARN_ENV": "production",
            "AI_EARN_LOG_LEVEL": "INFO",
            "AI_EARN_ALLOWED_HOSTS": "app.example.com",
            "AI_EARN_ALLOWED_ORIGINS": "https://app.example.com",
            "AI_EARN_STORAGE_BACKEND": "postgres",
            "AI_EARN_POSTGRES_DSN": "postgresql://ai_earn_app:prod_app_secret_val@pg.prod.internal:5432/ai_earn?sslmode=verify-full",
            "AI_EARN_POSTGRES_ADMIN_DSN": "postgresql://ai_earn_migrator:prod_admin_secret_val@pg.prod.internal:5432/ai_earn?sslmode=verify-full",
            "AI_EARN_ARTIFACT_BACKEND": "s3",
            "AI_EARN_S3_BUCKET": "ai-earn-prod-artifacts",
            "AI_EARN_S3_SSE": "aws:kms",
            "AI_EARN_S3_KMS_KEY_ID": "alias/ai-earn-prod-s3",
            "AI_EARN_OPS_TOKEN": "ops_prod_token_value_1234567890abcdef",
        }
        bad = {c.id: c for c in validate_cloud_production({**base_env, "AI_EARN_PILOT_MODE": "invite_only"})}
        self.assertFalse(bad["cloud_pilot_policy"].passed)

        open_registration = {
            c.id: c
            for c in validate_cloud_production({**base_env, "AI_EARN_PILOT_MODE": "off"})
        }
        self.assertFalse(open_registration["cloud_pilot_policy"].passed)

        missing_cap = {
            c.id
            for c in validate_cloud_production(
                {
                    **base_env,
                    "AI_EARN_PILOT_MODE": "invite_only",
                    "AI_EARN_PILOT_INVITE_CODES": "pilot-invite-alpha-01",
                }
            )
            if not c.passed
        }
        self.assertIn("cloud_pilot_policy", missing_cap)

        pilot_env = {
            **base_env,
            "AI_EARN_PILOT_MODE": "invite_only",
            "AI_EARN_PILOT_INVITE_CODES": "pilot-invite-alpha-01",
            "AI_EARN_PILOT_MAX_USERS": "20",
        }
        good = {c.id: c for c in validate_cloud_production(pilot_env)}
        self.assertTrue(good["cloud_pilot_policy"].passed)
        self.assertTrue(good["ops_auth"].passed)

        missing_ops = {
            c.id: c
            for c in validate_cloud_production(
                {key: value for key, value in pilot_env.items() if key != "AI_EARN_OPS_TOKEN"}
            )
        }
        self.assertFalse(missing_ops["ops_auth"].passed)

    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_production_cloud_app_factory_rejects_open_registration(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _, _, state_store, auth = _setup_stores(tmp)
            env = {
                "AI_EARN_ENV": "production",
                "AI_EARN_ALLOWED_HOSTS": "testserver",
                "AI_EARN_ALLOWED_ORIGINS": "https://testserver",
            }
            with self.assertRaises(CloudSecurityError):
                create_cloud_app(
                    auth,
                    state_store,
                    security_config=load_cloud_security_config(env),
                    environ=env,
                )

    def test_postgres_pilot_capacity_lock_is_transaction_scoped_and_first(self) -> None:
        class RecordingConnection:
            def __init__(self) -> None:
                self.calls: list[tuple[str, tuple[object, ...]]] = []

            def execute(self, sql: str, params: tuple[object, ...] = ()) -> object:
                self.calls.append((sql, params))
                return object()

        raw = RecordingConnection()
        adapter = PostgresConnectionAdapter(raw)  # type: ignore[arg-type]
        storage = object.__new__(PostgresAuthStorage)
        storage.lock_account_registration_capacity(adapter)

        self.assertEqual(raw.calls[0], ("SET TRANSACTION ISOLATION LEVEL READ COMMITTED", ()))
        self.assertEqual(raw.calls[1][0], "SELECT pg_advisory_xact_lock(%s)")
        self.assertEqual(len(raw.calls[1][1]), 1)
        self.assertIsInstance(raw.calls[1][1][0], int)

    def test_collect_pilot_telemetry_anonymized_activation_funnel(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv, auth_store, state_store, auth = _setup_stores(tmp)
            obs = ObservabilityCollector()
            worker = CloudWorker(state_store, observability=obs)
            worker.ensure_schema(apply_rls=False)
            customers = Customers(auth, state_store)
            services = Services(auth, state_store)
            proposals = Proposals(auth, state_store)

            # Tenant A: activates customer -> service -> proposal -> worker job
            auth.register("pilot_alice_secret", "PilotPassA!123456", display_name="Alice Private Name")
            tok_a = auth.login("pilot_alice_secret", "PilotPassA!123456")
            prof_a = auth.profile(tok_a)
            cust_a = customers.create(tok_a, "Acme Corp", "acme@example.com", operation_key="op-cust-a")
            srv_a = services.create(tok_a, "Landing Audit", "Audit", "PDF", 15000, 3, operation_key="op-srv-a")
            proposals.create(
                tok_a,
                srv_a,
                "Proposal A",
                "Scope",
                15000,
                5,
                customer_id=cust_a,
                operation_key="op-prop-a",
            )
            worker.enqueue_job(str(prof_a["id"]), "opportunity_sync")

            # Tenant B: only registers + adds customer (not yet core activated)
            auth.register("pilot_bob_secret", "PilotPassB!123456", display_name="Bob Private Name")
            tok_b = auth.login("pilot_bob_secret", "PilotPassB!123456")
            customers.create(tok_b, "Beta LLC", "beta@example.com", operation_key="op-cust-b")

            pilot_cfg = load_pilot_access_config(
                {
                    "AI_EARN_PILOT_MODE": "invite_only",
                    "AI_EARN_PILOT_INVITE_CODES": "secret-invite-code-1234",
                    "AI_EARN_PILOT_MAX_USERS": "10",
                }
            )
            report = collect_pilot_telemetry(
                auth_store,
                state_store,
                queue_storage=worker._worker_store,
                pilot_config=pilot_cfg,
                observability=obs,
                window_days=7,
            )

            self.assertEqual(report["cohort"]["total_accounts"], 2)
            self.assertEqual(report["cohort"]["evaluated_accounts"], 2)
            self.assertEqual(report["cohort"]["active_sessions_now"], 2)
            self.assertEqual(report["cohort"]["pilot_mode"], "invite_only")
            self.assertEqual(report["cohort"]["remaining_slots"], 8)

            counts = report["activation_funnel"]["counts"]
            rates = report["activation_funnel"]["rates_pct"]
            self.assertEqual(counts["has_customer"], 2)
            self.assertEqual(counts["has_offer"], 1)
            self.assertEqual(counts["has_pipeline_activity"], 1)
            self.assertEqual(counts["has_automation"], 1)
            self.assertEqual(counts["activated_core_workflow"], 1)
            self.assertEqual(rates["has_customer_pct"], 100.0)
            self.assertEqual(rates["activated_core_workflow_pct"], 50.0)
            self.assertTrue(report["gates"]["live_blocked"])
            self.assertFalse(report["gates"]["ready_for_live_payments"])

            serialized = json.dumps(report)
            for sensitive in (
                "pilot_alice_secret",
                "pilot_bob_secret",
                "Alice Private Name",
                "Bob Private Name",
                "secret-invite-code-1234",
                str(priv),
            ):
                self.assertNotIn(sensitive, serialized)

    def test_pilot_status_cli_json_and_compose_and_docs(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv, _, _, _ = _setup_stores(tmp)
            env = {
                "AI_EARN_AUTH_DB": str(priv / "auth.sqlite3"),
                "AI_EARN_STATE_DB": str(priv / "state.sqlite3"),
                "AI_EARN_PILOT_MODE": "invite_only",
                "AI_EARN_PILOT_INVITE_CODES": "pilot-cli-code-9988",
                "AI_EARN_PILOT_MAX_USERS": "15",
            }
            buf = io.StringIO()
            with patch.dict(os.environ, env, clear=False), patch("sys.stdout", buf):
                rc = pilot_status_main(["--json", "--window-days", "7"])
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertEqual(parsed["cohort"]["pilot_mode"], "invite_only")
            self.assertEqual(parsed["cohort"]["max_users"], 15)
            self.assertTrue(parsed["gates"]["live_blocked"])
            self.assertNotIn("pilot-cli-code-9988", buf.getvalue())

        compose_txt = (_ROOT / "deploy" / "production" / "docker-compose.prod.yml").read_text(encoding="utf-8")
        for var in ("AI_EARN_PILOT_MODE", "AI_EARN_PILOT_INVITE_CODES", "AI_EARN_PILOT_MAX_USERS"):
            self.assertGreaterEqual(compose_txt.count(var), 2)
        self.assertNotIn("${AI_EARN_PILOT_MODE:-off}", compose_txt)
        self.assertNotIn("${AI_EARN_OPS_TOKEN:-}", compose_txt)
        self.assertGreaterEqual(compose_txt.count("${AI_EARN_PILOT_MODE:?"), 2)
        self.assertGreaterEqual(compose_txt.count("${AI_EARN_OPS_TOKEN:?"), 2)
        self.assertGreaterEqual(compose_txt.count("${AI_EARN_PILOT_MAX_USERS:-25}"), 2)

        playbook = (_ROOT / "docs" / "PHASE_7_PILOT_PLAYBOOK.md").read_text(encoding="utf-8")
        self.assertIn("AI_EARN_PILOT_MODE", playbook)
        self.assertIn("DigitalOcean", playbook)
        self.assertIn("AI_EARN_PILOT_MAX_USERS", playbook)
        self.assertIn("25", playbook)
        self.assertIn("/api/v1/ops/pilot", playbook)
        self.assertIn("live_blocked: true", playbook)

    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_cloud_api_invite_only_and_user_cap_and_ops_pilot(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _, _, state_store, auth = _setup_stores(tmp)
            ops_token = "ops_pilot_secret_token_1234567890abcd"
            env = {
                "AI_EARN_ALLOWED_HOSTS": "testserver",
                "AI_EARN_ALLOWED_ORIGINS": "https://testserver",
                "AI_EARN_ALLOW_INSECURE_HTTP_COOKIES": "1",
                "AI_EARN_OPS_TOKEN": ops_token,
                "AI_EARN_PILOT_MODE": "invite_only",
                "AI_EARN_PILOT_INVITE_CODES": "pilot-invite-secret-01",
                "AI_EARN_PILOT_MAX_USERS": "1",
            }
            app = create_cloud_app(
                auth,
                state_store,
                security_config=load_cloud_security_config(env),
                environ=env,
            )
            client = TestClient(app)
            pol = client.get("/api/v1/pilot/policy")
            self.assertEqual(pol.status_code, 200)
            pol_data = pol.json()["data"]
            self.assertEqual(pol_data["mode"], "invite_only")
            self.assertTrue(pol_data["invite_required"])
            self.assertTrue(pol_data["max_users_configured"])
            self.assertNotIn("pilot-invite-secret-01", pol.text)

            csrf = client.get("/api/v1/csrf").json()["data"]["csrf_token"]
            headers = {"Origin": "https://testserver", "X-CSRF-Token": csrf}

            # Missing or wrong invite code rejected fail-closed
            r_no_inv = client.post(
                "/api/v1/auth/register",
                json={"username": "pilot_user_1", "password": "PilotUserPass!1234"},
                headers=headers,
            )
            self.assertEqual(r_no_inv.status_code, 403)
            self.assertEqual(r_no_inv.json()["error"]["code"], "invite_required")

            r_bad_inv = client.post(
                "/api/v1/auth/register",
                json={
                    "username": "pilot_user_1",
                    "password": "PilotUserPass!1234",
                    "invite_code": "wrong-invite-code-99",
                },
                headers=headers,
            )
            self.assertEqual(r_bad_inv.status_code, 403)
            self.assertEqual(r_bad_inv.json()["error"]["code"], "invite_required")

            # Valid invite code succeeds
            r_ok = client.post(
                "/api/v1/auth/register",
                json={
                    "username": "pilot_user_1",
                    "password": "PilotUserPass!1234",
                    "invite_code": "pilot-invite-secret-01",
                },
                headers=headers,
            )
            self.assertEqual(r_ok.status_code, 201)

            # Second registration exceeds max_users=1
            r_cap = client.post(
                "/api/v1/auth/register",
                json={
                    "username": "pilot_user_2",
                    "password": "PilotUserPass!1234",
                    "invite_code": "pilot-invite-secret-01",
                },
                headers=headers,
            )
            self.assertEqual(r_cap.status_code, 403)
            self.assertEqual(r_cap.json()["error"]["code"], "pilot_capacity_reached")

            # Regular session cannot access /api/v1/ops/pilot when AI_EARN_OPS_TOKEN is set
            self.assertEqual(client.get("/api/v1/ops/pilot").status_code, 401)
            r_bad_days = client.get(
                "/api/v1/ops/pilot?window_days=abc",
                headers={"Authorization": f"Bearer {ops_token}"},
            )
            self.assertEqual(r_bad_days.status_code, 400)

            r_ops = client.get(
                "/api/v1/ops/pilot?window_days=7",
                headers={"Authorization": f"Bearer {ops_token}"},
            )
            self.assertEqual(r_ops.status_code, 200)
            ops_data = r_ops.json()["data"]
            self.assertEqual(ops_data["cohort"]["total_accounts"], 1)
            self.assertEqual(ops_data["cohort"]["remaining_slots"], 0)
            self.assertTrue(ops_data["gates"]["live_blocked"])
            self.assertNotIn("pilot_user_1", r_ops.text)
            self.assertNotIn("pilot-invite-secret-01", r_ops.text)

    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_cloud_api_closed_pilot_mode_blocks_registration(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _, _, state_store, auth = _setup_stores(tmp)
            env = {
                "AI_EARN_ALLOWED_HOSTS": "testserver",
                "AI_EARN_ALLOWED_ORIGINS": "https://testserver",
                "AI_EARN_ALLOW_INSECURE_HTTP_COOKIES": "1",
                "AI_EARN_PILOT_MODE": "closed",
            }
            app = create_cloud_app(
                auth,
                state_store,
                security_config=load_cloud_security_config(env),
                environ=env,
            )
            client = TestClient(app)
            pol = client.get("/api/v1/pilot/policy").json()["data"]
            self.assertEqual(pol["mode"], "closed")
            self.assertFalse(pol["registration_open"])

            csrf = client.get("/api/v1/csrf").json()["data"]["csrf_token"]
            res = client.post(
                "/api/v1/auth/register",
                json={"username": "closed_user", "password": "PilotUserPass!1234"},
                headers={"Origin": "https://testserver", "X-CSRF-Token": csrf},
            )
            self.assertEqual(res.status_code, 403)
            self.assertEqual(res.json()["error"]["code"], "registration_closed")

    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_registration_cap_is_atomic_across_independent_api_instances(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _, auth_store, state_store, auth_a = _setup_stores(tmp)
            auth_b = AuthService(AuthStorage(auth_store.path))
            env = {
                "AI_EARN_ALLOWED_HOSTS": "testserver",
                "AI_EARN_ALLOWED_ORIGINS": "https://testserver",
                "AI_EARN_ALLOW_INSECURE_HTTP_COOKIES": "1",
                "AI_EARN_PILOT_MODE": "invite_only",
                "AI_EARN_PILOT_INVITE_CODES": "multi-replica-pilot-code-01",
                "AI_EARN_PILOT_MAX_USERS": "1",
            }
            security = load_cloud_security_config(env)
            pilot = load_pilot_access_config(env)
            apps = [
                create_cloud_app(
                    auth_a,
                    state_store,
                    security_config=security,
                    pilot_config=pilot,
                    environ=env,
                ),
                create_cloud_app(
                    auth_b,
                    state_store,
                    security_config=security,
                    pilot_config=pilot,
                    environ=env,
                ),
            ]
            barrier = threading.Barrier(2)

            def register(app: object, username: str) -> tuple[int, str]:
                assert TestClient is not None
                with TestClient(app, base_url="https://testserver") as client:
                    csrf = client.get("/api/v1/csrf").json()["data"]["csrf_token"]
                    barrier.wait(timeout=10)
                    response = client.post(
                        "/api/v1/auth/register",
                        json={
                            "username": username,
                            "password": "AtomicPilotPass!1234",
                            "invite_code": "multi-replica-pilot-code-01",
                        },
                        headers={"Origin": "https://testserver", "X-CSRF-Token": csrf},
                    )
                    return response.status_code, response.json()["error"]["code"] if not response.json()["ok"] else "ok"

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(register, apps, ("replica_user_a", "replica_user_b")))

            self.assertEqual(sorted(code for _, code in results), ["ok", "pilot_capacity_reached"])
            self.assertEqual(sorted(status for status, _ in results), [201, 403])
            with auth_store.transaction() as conn:
                count = int(conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0])
            self.assertEqual(count, 1)

    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_production_ops_endpoints_do_not_fall_back_to_session_auth(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _, _, state_store, auth = _setup_stores(tmp)
            with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                auth.register("ops_tenant", "OpsTenantPass!1234")
                session_token = auth.login("ops_tenant", "OpsTenantPass!1234")
            env = {
                "AI_EARN_ENV": "production",
                "AI_EARN_ALLOWED_HOSTS": "testserver",
                "AI_EARN_ALLOWED_ORIGINS": "https://testserver",
                "AI_EARN_PILOT_MODE": "closed",
            }
            security = load_cloud_security_config(env)
            app = create_cloud_app(
                auth,
                state_store,
                security_config=security,
                environ=env,
            )
            with TestClient(app, base_url="https://testserver") as client:
                client.cookies.set(security.session_cookie_name, session_token, path="/")
                response = client.get("/api/v1/ops/metrics")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["error"]["code"], "ops_auth_unavailable")


if __name__ == "__main__":
    unittest.main()
