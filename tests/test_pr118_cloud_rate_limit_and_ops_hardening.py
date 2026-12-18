"""PR #118 tests: Cloud API rate limiting, unhandled-error security headers, ops isolation & preflight parity."""

from __future__ import annotations

import base64
import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.cloud_api.__main__ import main as cloud_api_main
from ai_earn.cloud_api.app import create_cloud_app
from ai_earn.cloud_api.security import SECURITY_HEADERS, CloudSecurityConfig, SlidingWindowRateLimiter
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage.artifact_store import LocalArtifactStore

_ROOT = Path(__file__).resolve().parent.parent

try:
    from fastapi.testclient import TestClient  # type: ignore
except Exception:  # pragma: no cover - optional in stdlib-only core runs
    TestClient = None  # type: ignore[misc, assignment]


def _make_private_dir(path: Path) -> None:
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(path)
    else:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)


def _make_migrated_stores(tmp: str) -> tuple[AuthStorage, StateStorage, LocalArtifactStore]:
    priv = Path(tmp) / "priv"
    _make_private_dir(priv)
    auth_store = AuthStorage(priv / "auth.sqlite3", create=True)
    state_store = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
    for ver in range(2, LATEST_SCHEMA_VERSION + 1):
        getattr(state_store, f"migrate_to_v{ver}")(priv / f"before-v{ver}.sqlite3", confirmed=True)
    art_store = LocalArtifactStore(priv / "artifacts")
    return auth_store, state_store, art_store


class TestSlidingWindowRateLimiterAndComposeParity(unittest.TestCase):
    def test_sliding_window_rate_limiter_enforces_burst_expiry_and_max_keys(self) -> None:
        now_box = [100.0]
        limiter = SlidingWindowRateLimiter(
            max_requests=3,
            window_seconds=60.0,
            max_keys=4,
            clock=lambda: now_box[0],
        )
        for _ in range(3):
            allowed, retry = limiter.allow("ip-1")
            self.assertTrue(allowed)
            self.assertEqual(retry, 0)

        blocked, retry = limiter.allow("ip-1")
        self.assertFalse(blocked)
        self.assertGreaterEqual(retry, 1)

        # Separate key remains unaffected
        allowed_other, _ = limiter.allow("ip-2")
        self.assertTrue(allowed_other)

        # Window expiry clears old entries
        now_box[0] += 61.0
        allowed_after, _ = limiter.allow("ip-1")
        self.assertTrue(allowed_after)

        # Max keys cap prevents unbounded memory growth
        for i in range(12):
            limiter.allow(f"attacker-{i}")
        self.assertLessEqual(limiter.tracked_keys(), 4)

    def test_production_compose_preflight_forwards_ops_and_alert_env_and_stop_grace(self) -> None:
        compose_txt = (_ROOT / "deploy" / "production" / "docker-compose.prod.yml").read_text(encoding="utf-8")
        preflight_block = compose_txt.split("  migrate:", 1)[0]
        self.assertIn("AI_EARN_OPS_TOKEN", preflight_block)
        self.assertIn("AI_EARN_ALERT_WEBHOOK_URL", preflight_block)
        self.assertGreaterEqual(compose_txt.count("stop_grace_period: 30s"), 2)

    def test_cloud_api_main_passes_graceful_shutdown_timeout(self) -> None:
        captured: dict[str, object] = {}

        def _fake_run(app: object, **kwargs: object) -> None:
            captured["app"] = app
            captured.update(kwargs)

        fake_uvicorn = type("FakeUvicorn", (), {"run": staticmethod(_fake_run)})()
        out = io.StringIO()
        err = io.StringIO()
        with (
            patch("ai_earn.cloud_api.__main__.build_cloud_app_from_env", return_value=object()),
            patch("builtins.__import__", side_effect=lambda name, *a, **kw: fake_uvicorn if name == "uvicorn" else __import__(name, *a, **kw)),
        ):
            rc = cloud_api_main(["serve"], environ={"PORT": "8000"}, out=out, err=err)
        self.assertEqual(rc, 0)
        self.assertEqual(captured.get("timeout_graceful_shutdown"), 25)


class TestCloudRateLimitOpsAndErrorHardening(unittest.TestCase):
    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_cloud_static_preview_assets_match_csp_integrity_hashes(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            auth_store, state_store, art_store = _make_migrated_stores(tmp)
            app = create_cloud_app(
                AuthService(auth_store),
                state_store,
                artifact_store=art_store,
                security_config=CloudSecurityConfig(
                    allowed_hosts=frozenset({"testserver"}),
                    allowed_origins=frozenset({"https://testserver"}),
                    require_https_cookies=False,
                ),
            )
            with TestClient(app, base_url="https://testserver") as client:
                dashboard = client.get("/app.html")
                self.assertEqual(dashboard.status_code, 200)
                self.assertIn("frame-src 'self'", dashboard.headers["Content-Security-Policy"])
                self.assertEqual(dashboard.headers.get("X-Frame-Options"), "DENY")
                self.assertEqual(client.get("/product-specifications.js").status_code, 200)
                for path in ("/qa_preview_runtime.js", "/qa_preview.css"):
                    response = client.get(path)
                    self.assertEqual(response.status_code, 200)
                    digest = "sha256-" + base64.b64encode(hashlib.sha256(response.content).digest()).decode("ascii")
                    self.assertIn("'" + digest + "'", response.headers.get("Content-Security-Policy", ""))

    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_product_qa_endpoints_require_session_and_csrf(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            auth_store, state_store, art_store = _make_migrated_stores(tmp)
            app = create_cloud_app(
                AuthService(auth_store),
                state_store,
                artifact_store=art_store,
                security_config=CloudSecurityConfig(
                    allowed_hosts=frozenset({"testserver"}),
                    allowed_origins=frozenset({"https://testserver"}),
                    require_https_cookies=False,
                ),
            )
            path = "/api/v1/workspace/factory/jobs/" + "0" * 32 + "/browser-qa"
            with TestClient(app, base_url="https://testserver") as client:
                self.assertEqual(client.get(path[:-len("browser-qa")] + "preview").status_code, 401)
                csrf = client.get("/api/v1/csrf").json()["data"]["csrf_token"]
                origin = {"Origin": "https://testserver"}
                registration = client.post(
                    "/api/v1/auth/register",
                    json={"username": "qa_owner", "password": "StrongPassword!123"},
                    headers={**origin, "X-CSRF-Token": csrf},
                )
                self.assertEqual(registration.status_code, 201, registration.text)
                payload = {
                    "checks": [
                        {
                            "id": "browser_console_errors",
                            "status": "passed",
                            "evidence": "No preview errors.",
                        }
                    ],
                    "screenshots": [],
                    "specification_revision_id": "0" * 32,
                    "specification_revision_hash": "0" * 64,
                    "package_sha256": "0" * 64,
                    "observation_source": "sandboxed_data_preview",
                }
                denied = client.post(path, json=payload, headers={**origin, "Idempotency-Key": "qa-missing-csrf"})
                self.assertEqual(denied.status_code, 403)
                self.assertEqual(denied.json()["error"]["code"], "csrf_rejected")
                authorized = client.post(
                    path,
                    json=payload,
                    headers={**origin, "X-CSRF-Token": csrf, "Idempotency-Key": "qa-valid-csrf"},
                )
                self.assertEqual(authorized.status_code, 404, authorized.text)

    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_auth_rate_limit_returns_429_with_retry_after_and_security_headers(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            auth_store, state_store, art_store = _make_migrated_stores(tmp)
            with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                auth_service = AuthService(auth_store)
                app = create_cloud_app(
                    auth_service,
                    state_store,
                    artifact_store=art_store,
                    security_config=CloudSecurityConfig(
                        allowed_hosts=frozenset({"testserver"}),
                        allowed_origins=frozenset({"https://testserver"}),
                        require_https_cookies=False,
                    ),
                )
                with TestClient(app, base_url="https://testserver") as client:
                    csrf = client.get("/api/v1/csrf").json()["data"]["csrf_token"]
                    headers = {"Origin": "https://testserver", "X-CSRF-Token": csrf}
                    reg = client.post(
                        "/api/v1/auth/register",
                        json={"username": "alice_rl", "password": "StrongPassword!123"},
                        headers=headers,
                    )
                    self.assertEqual(reg.status_code, 201)

                    # Trigger AuthService RateLimitError (>5 login attempts per subject)
                    statuses: list[int] = []
                    last_resp = None
                    for _ in range(7):
                        last_resp = client.post(
                            "/api/v1/auth/login",
                            json={"username": "alice_rl", "password": "WrongPassword!123"},
                            headers=headers,
                        )
                        statuses.append(last_resp.status_code)
                    self.assertIn(429, statuses)
                    assert last_resp is not None
                    self.assertEqual(last_resp.status_code, 429)
                    self.assertEqual(last_resp.json()["error"]["code"], "rate_limited")
                    self.assertIn("Retry-After", last_resp.headers)
                    for hdr, val in SECURITY_HEADERS.items():
                        self.assertEqual(last_resp.headers.get(hdr), val)

    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_agent_pair_exchange_rate_limit_returns_429(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            auth_store, state_store, art_store = _make_migrated_stores(tmp)
            app = create_cloud_app(
                AuthService(auth_store),
                state_store,
                artifact_store=art_store,
                security_config=CloudSecurityConfig(
                    allowed_hosts=frozenset({"testserver"}),
                    allowed_origins=frozenset({"https://testserver"}),
                    require_https_cookies=False,
                    local_agents_enabled=True,
                ),
            )
            with TestClient(app, base_url="https://testserver") as client:
                statuses: list[int] = []
                last_resp = None
                for i in range(12):
                    last_resp = client.post(
                        "/api/v1/agent/pair/exchange",
                        json={"pairing_code": f"invalid_code_{i}"},
                    )
                    statuses.append(last_resp.status_code)
                self.assertEqual(statuses[:10], [401] * 10)
                self.assertEqual(statuses[10:], [429, 429])
                assert last_resp is not None
                self.assertIn("Retry-After", last_resp.headers)

    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_ops_endpoints_require_ops_token_exclusively_when_configured(self) -> None:
        ops_token = "ProdOpsToken_AtLeast32CharsLong_9876543210"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            auth_store, state_store, art_store = _make_migrated_stores(tmp)
            with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                app = create_cloud_app(
                    AuthService(auth_store),
                    state_store,
                    artifact_store=art_store,
                    security_config=CloudSecurityConfig(
                        allowed_hosts=frozenset({"testserver"}),
                        allowed_origins=frozenset({"https://testserver"}),
                        require_https_cookies=False,
                    ),
                    environ={"AI_EARN_OPS_TOKEN": ops_token},
                )
                with TestClient(app, base_url="https://testserver") as client:
                    csrf = client.get("/api/v1/csrf").json()["data"]["csrf_token"]
                    headers = {"Origin": "https://testserver", "X-CSRF-Token": csrf}
                    reg = client.post(
                        "/api/v1/auth/register",
                        json={"username": "tenant_user", "password": "StrongPassword!123"},
                        headers=headers,
                    )
                    self.assertEqual(reg.status_code, 201)

                    # Tenant session cookie must NOT access /api/v1/ops/* when AI_EARN_OPS_TOKEN is configured
                    self.assertEqual(client.get("/api/v1/ops/metrics").status_code, 401)
                    self.assertEqual(client.get("/api/v1/ops/alerts").status_code, 401)

                    # Valid ops bearer token succeeds
                    ops_resp = client.get(
                        "/api/v1/ops/metrics",
                        headers={"Authorization": f"Bearer {ops_token}"},
                    )
                    self.assertEqual(ops_resp.status_code, 200)

    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_unhandled_route_exception_returns_json_500_with_security_headers(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            auth_store, state_store, art_store = _make_migrated_stores(tmp)
            with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                app = create_cloud_app(
                    AuthService(auth_store),
                    state_store,
                    artifact_store=art_store,
                    security_config=CloudSecurityConfig(
                        allowed_hosts=frozenset({"testserver"}),
                        allowed_origins=frozenset({"https://testserver"}),
                        require_https_cookies=False,
                    ),
                )
                with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as client:
                    csrf = client.get("/api/v1/csrf").json()["data"]["csrf_token"]
                    headers = {"Origin": "https://testserver", "X-CSRF-Token": csrf}
                    reg = client.post(
                        "/api/v1/auth/register",
                        json={"username": "err_user", "password": "StrongPassword!123"},
                        headers=headers,
                    )
                    self.assertEqual(reg.status_code, 201)

                    with patch.object(app.state.worker, "list_jobs", side_effect=RuntimeError("sensitive_db_detail")):
                        resp = client.get("/api/v1/worker/jobs")
                    self.assertEqual(resp.status_code, 500)
                    body = resp.json()
                    self.assertFalse(body["ok"])
                    self.assertEqual(body["error"]["code"], "internal_error")
                    self.assertNotIn("sensitive_db_detail", resp.text)
                    self.assertIn("X-Request-Id", resp.headers)
                    for hdr, val in SECURITY_HEADERS.items():
                        self.assertEqual(resp.headers.get(hdr), val)


if __name__ == "__main__":
    unittest.main()
