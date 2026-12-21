"""Real authenticated Feature 012 API-to-artifact-to-preview acceptance.

This uses the actual HTTP adapter, SQLite lifecycle tables, artifact store, worker,
Linux build/preview namespaces, and Chromium. Provider output is supplied only by
an in-process deterministic test fixture: this is not live-provider acceptance.
"""
from __future__ import annotations

import http.client
import json
import os
from http.cookies import SimpleCookie
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import types
import unittest
from urllib.parse import quote
from unittest.mock import patch

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.generation.build import sandbox_prerequisites_met
from ai_earn.generation.preview import isolation_available
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.products import Products
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage.artifact_store import LocalArtifactStore
from ai_earn.worker.cloud_worker import CloudWorker
from tests.product_spec_test_utils import approved_specification


ROOT = Path(__file__).resolve().parent.parent
BROWSER_DRIVER = ROOT / "tools" / "browser_qa" / "generation_preview_chromium.mjs"
BROWSER_NODE_MODULES = ROOT / "tools" / "browser_qa" / "node_modules"
PASSWORD = "synthetic browser password"


class _DeterministicProvider:
    """Local-only response fixture; generate() never opens a transport."""

    config = types.SimpleNamespace(provider="openai", model="feature012-fixture-only")

    _plan = {
        "title": "Northstar Tutor Studio",
        "summary": "A clear, friendly tutoring service website with booking and transparent pricing.",
        "entities": [{"name": "tutor", "fields": [{"name": "display_name", "type": "text"}]}],
        "pages": [
            {"path": "/", "title": "Northstar Tutor Studio", "purpose": "Introduce the tutoring service"},
            {"path": "/#features", "title": "Features", "purpose": "Explain flexible booking"},
        ],
        "api": [],
        "tests": ["The homepage renders and contains in-page navigation."],
    }
    def __init__(self):
        self.calls: list[str] = []

    _html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>Northstar Tutor Studio</title><style>"
        "body{font-family:system-ui,sans-serif;max-width:58rem;margin:3rem auto;padding:0 1rem;color:#172554}"
        "nav{display:flex;gap:1.5rem;padding:1rem 0}section{padding:3rem 0;min-height:12rem}"
        "a{color:#075985}h1{font-size:2.5rem}</style></head><body><main>"
        "<h1>Northstar Tutor Studio</h1><p>Personal tutoring, with room to grow.</p>"
        "<nav aria-label='Main navigation'><a href='#features'>Features</a>"
        "<a href='#pricing'>Pricing</a></nav>"
        "<section id='features'><h2>Booking that fits your week</h2>"
        "<p>Choose a time that works for you.</p></section>"
        "<section id='pricing'><h2>Simple, transparent pricing</h2>"
        "<p>Know the cost before you book.</p></section>"
        "</main></body></html>"
    )

    def info(self) -> dict[str, str]:
        return {"provider": "openai", "model": "feature012-fixture-only"}

    def is_available(self) -> bool:
        return True

    def generate(self, prompt: str) -> dict[str, str]:
        self.calls.append("source" if "You are generating the source files" in prompt else "plan")
        if "You are generating the source files" in prompt:
            app = (
                "HTML = " + repr(self._html) + "\n\n"
                "def application(environ, start_response):\n"
                "    start_response('200 OK', [('Content-Type', 'text/html; charset=utf-8')])\n"
                "    return [HTML.encode('utf-8')]\n"
            )
            generated_test = (
                "import unittest\nfrom app.server import application\n\n"
                "class GeneratedApplicationTests(unittest.TestCase):\n"
                "    def test_homepage_and_navigation_are_present(self):\n"
                "        statuses = []\n"
                "        body = b''.join(application({'PATH_INFO': '/'}, lambda status, headers: statuses.append(status)))\n"
                "        self.assertEqual(statuses, ['200 OK'])\n"
                "        self.assertIn(b'Northstar Tutor Studio', body)\n"
                "        self.assertIn(b\"href='#features'\", body)\n"
                "        self.assertIn(b\"href='#pricing'\", body)\n"
            )
            output = {"files": [
                {"path": "app/__init__.py", "content": ""},
                {"path": "app/server.py", "content": app},
                {"path": "tests/test_generated_application.py", "content": generated_test},
            ]}
        else:
            output = self._plan
        return {"output": json.dumps(output, separators=(",", ":"))}


class _HTTPClient:
    def __init__(self, port: int, username: str):
        self.port = port
        self.host = f"127.0.0.1:{port}"
        self.username = username
        self.csrf = ""
        self.session = ""
        self.counter = 0

    @staticmethod
    def cookie(headers, name: str) -> str:
        jar = SimpleCookie()
        for key, value in headers:
            if key.lower() == "set-cookie":
                jar.load(value)
        return jar[name].value if name in jar else ""

    def request(self, method: str, path: str, payload=None, *, expected: int = 200):
        headers = {"Host": self.host}
        cookies = []
        if self.session:
            cookies.append(f"ai_earn_session={self.session}")
        if self.csrf:
            cookies.append(f"ai_earn_csrf={self.csrf}")
        if cookies:
            headers["Cookie"] = "; ".join(cookies)
        body = None
        if payload is not None:
            body = json.dumps(payload)
            headers.update({
                "Content-Type": "application/json",
                "Origin": "http://" + self.host,
                "X-CSRF-Token": self.csrf,
            })
            self.counter += 1
            headers["Idempotency-Key"] = f"feature012-{self.username}-{self.counter:04d}"
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=40)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            response_headers = response.getheaders()
            content_type = response.getheader("Content-Type", "")
            decoded = json.loads(raw) if raw and content_type.startswith("application/json") else raw
            if method == "GET" and path == "/api/v1/csrf":
                self.csrf = self.cookie(response_headers, "ai_earn_csrf")
            if method == "POST" and path == "/api/v1/auth/login" and response.status == 200:
                self.session = self.cookie(response_headers, "ai_earn_session")
            if response.status != expected:
                raise AssertionError(
                    f"HTTP {response.status}, expected {expected} for {method} {path}: {decoded}"
                )
            return response.status, decoded, {key.lower(): value for key, value in response_headers}
        finally:
            connection.close()

    def login(self):
        self.request("GET", "/api/v1/csrf")
        self.request("POST", "/api/v1/auth/login", {
            "username": self.username,
            "password": PASSWORD,
        })


class Feature012AuthenticatedGenerationBrowserE2ETests(unittest.TestCase):
    def test_authenticated_generation_lifecycle_artifacts_and_real_chromium_preview(self):
        if not (os.name == "posix" and shutil.which("unshare") and sandbox_prerequisites_met()):
            self.skipTest("build/preview namespaces are not available; no generated-code execution or preview evidence was made")
        preview_isolated, isolation_reason = isolation_available()
        if not preview_isolated:
            self.skipTest(f"host refused required build/preview isolation ({isolation_reason}); no generated-code execution or preview evidence was made")
        if not BROWSER_NODE_MODULES.joinpath("@sparticuz", "chromium", "package.json").is_file():
            self.skipTest("run npm ci --prefix tools/browser_qa to install pinned Chromium QA dependencies")
        with tempfile.TemporaryDirectory(prefix="feature012-browser-") as temp_name:
            private_dir = Path(temp_name) / "private"
            private_dir.mkdir(mode=0o700)
            iterations = patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000)
            iterations.start()
            try:
                auth_storage = AuthStorage(private_dir / "auth.sqlite3")
                auth = AuthService(auth_storage)
                auth.register("feature_owner", PASSWORD)
                auth.register("other_owner", PASSWORD)
                owner_token = auth.login("feature_owner", PASSWORD)

                state_path = private_dir / "state.sqlite3"
                StateStorage(state_path, create=True, confirmed=True)
                for version in range(2, LATEST_SCHEMA_VERSION + 1):
                    getattr(StateStorage(state_path), f"migrate_to_v{version}")(
                        private_dir / f"before-v{version}.sqlite3", confirmed=True
                    )
                state = StateStorage(state_path)
                owner_id = str(auth.profile(owner_token)["id"])
                self.assertEqual(len(owner_id), 32)
                provider = _DeterministicProvider()
                artifact_store = LocalArtifactStore(private_dir / "artifacts")

                with patch.dict(os.environ, {
                    "AI_EARN_GENERATION_PROVIDER": "",
                    "AI_EARN_LIVE_AI_APPROVED": "",
                }):
                    server = EarnOSHTTPServer(
                        ("127.0.0.1", 0), EarnOSHandler, auth=auth, state=state,
                        metrics=DashboardMetrics(auth, state), dashboard_root=DASHBOARD_ROOT,
                        generation_provider=provider,
                    )
                server.workspace_api._artifact_store = artifact_store
                server.workspace_api.product_factory._artifact_store = artifact_store
                port = server.server_address[1]
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                supervisor = None
                try:
                    product_id = Products(auth, state).create(
                        owner_token,
                        "Northstar Tutor Studio",
                        "A tutoring website with booking and transparent pricing.",
                        "1.0.0",
                        0,
                        operation_key="feature012-browser-product",
                    )
                    _spec_engine, specification = approved_specification(
                        auth, state, owner_token, product_id, "website_asset",
                        operation_prefix="feature012-browser-spec",
                        idea="Create a tutoring website with flexible booking and transparent pricing.",
                    )
                    owner = _HTTPClient(port, "feature_owner")
                    owner.login()
                    other = _HTTPClient(port, "other_owner")
                    other.login()
                    specification_id = specification["id"]
                    readiness_path = f"/api/v1/workspace/product-specifications/{specification_id}/generation"
                    _status, readiness_body, _headers = owner.request("GET", readiness_path)
                    readiness = readiness_body["data"]
                    self.assertEqual(readiness["revision_id"], specification["revision_id"])
                    self.assertEqual(readiness["revision_hash"], specification["content_hash"])
                    self.assertTrue(readiness["requires_explicit_consent"])
                    disclosure = readiness["disclosure"]
                    consent = {
                        "confirmed": True,
                        "provider": readiness["provider"],
                        "model": readiness["model"],
                        "mode": readiness["mode"],
                        "revision_id": readiness["revision_id"],
                        "revision_hash": readiness["revision_hash"],
                        "provider_config_sha256": disclosure["provider_config_sha256"],
                        "disclosure_version": disclosure["version"],
                        "disclosure_sha256": disclosure["sha256"],
                    }
                    _status, accepted_body, _headers = owner.request("POST", readiness_path, {
                        "mode": "ai",
                        "max_repair_attempts": 1,
                        "expected_revision_id": readiness["revision_id"],
                        "expected_hash": readiness["revision_hash"],
                        "provider_consent": consent,
                    }, expected=202)
                    generation = accepted_body["data"]
                    generation_id = generation["generation_id"]
                    self.assertEqual(generation["status"], "queued")

                    worker = CloudWorker(state, artifact_store=artifact_store, generation_provider=provider)
                    claimed = worker.claim_next_job(owner_id=owner_id)
                    self.assertIsNotNone(claimed, "the accepted persisted job must be claimable")
                    result = worker.execute_claimed_job(claimed)
                    if result["result"]["status"] != "ready":
                        _code, diagnostic, _headers = owner.request(
                            "GET", f"/api/v1/workspace/generation/{generation_id}"
                        )
                        _event_code, event_diagnostic, _event_headers = owner.request(
                            "GET", f"/api/v1/workspace/generation/{generation_id}/provider-events"
                        )
                        self.fail(
                            f"generation worker did not produce ready artifacts: {result}; "
                            f"state={diagnostic}; events={event_diagnostic}; calls={provider.calls}"
                        )
                    self.assertEqual(provider.calls, ["plan", "source"], "only deterministic in-process provider responses are expected")
                    _event_status, event_body, _headers = owner.request(
                        "GET", f"/api/v1/workspace/generation/{generation_id}/provider-events"
                    )
                    events = event_body["data"]["events"]
                    self.assertEqual([event["event_kind"] for event in events], [
                        "started", "response_received", "started", "response_received"
                    ])
                    self.assertEqual([event["stage"] for event in events], ["plan", "plan", "source", "source"])
                    self.assertTrue(all(event["request_sha256"] for event in events))
                    self.assertNotIn("Northstar Tutor Studio", json.dumps(events))
                    self.assertNotIn("prompt", json.dumps(events).lower())
                    _foreign_event_status, _foreign_events, _headers = other.request(
                        "GET", f"/api/v1/workspace/generation/{generation_id}/provider-events", expected=404
                    )
                    with state.transaction() as conn:
                        audit_rows = conn.execute(
                            "SELECT event,resource_type,resource_id FROM state_audit "
                            "WHERE actor_id=?",
                            (owner_id,),
                        ).fetchall()
                        self.assertIn(
                            ("product_generation_ready", "product_generation", generation_id),
                            [tuple(row) for row in audit_rows],
                            f"generation readiness audit evidence missing: {[tuple(row) for row in audit_rows]}",
                        )

                    # Close and reopen the state database before inspection: this proves
                    # lifecycle and artifact lookup are not satisfied by in-memory state.
                    state_path_before_restart = state_path
                    state = StateStorage(state_path_before_restart)
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=10)
                    fresh_auth = AuthService(AuthStorage(private_dir / "auth.sqlite3"))
                    with patch.dict(os.environ, {
                        "AI_EARN_GENERATION_PROVIDER": "",
                        "AI_EARN_LIVE_AI_APPROVED": "",
                    }):
                        server = EarnOSHTTPServer(
                            ("127.0.0.1", 0), EarnOSHandler, auth=fresh_auth, state=state,
                            metrics=DashboardMetrics(fresh_auth, state), dashboard_root=DASHBOARD_ROOT,
                            generation_provider=provider,
                        )
                    server.workspace_api._artifact_store = artifact_store
                    server.workspace_api.product_factory._artifact_store = artifact_store
                    port = server.server_address[1]
                    thread = threading.Thread(target=server.serve_forever, daemon=True)
                    thread.start()
                    owner = _HTTPClient(port, "feature_owner")
                    owner.login()
                    other = _HTTPClient(port, "other_owner")
                    other.login()
                    generation_path = f"/api/v1/workspace/generation/{generation_id}"
                    _status, lifecycle_body, _headers = owner.request("GET", generation_path)
                    lifecycle = lifecycle_body["data"]
                    self.assertEqual(lifecycle["status"], "ready")
                    self.assertEqual(lifecycle["revision_hash"], readiness["revision_hash"])
                    self.assertGreater(lifecycle["files"]["count"], 0)
                    self.assertEqual(lifecycle["build"]["outcome"], "passed")

                    _status, files_body, _headers = owner.request("GET", generation_path + "/files")
                    paths = {item["path"] for item in files_body["data"]["files"]}
                    self.assertEqual(paths, {
                        "app/__init__.py", "app/server.py", "tests/test_generated_application.py"
                    })
                    app_path = quote("app/server.py", safe="")
                    _status, source_bytes, source_headers = owner.request(
                        "GET", generation_path + "/files/" + app_path
                    )
                    self.assertIn(b"Northstar Tutor Studio", source_bytes)
                    self.assertTrue(source_headers["etag"])
                    self.assertEqual(source_headers["content-type"], "text/plain; charset=utf-8")
                    self.assertIn("sandbox", source_headers["content-security-policy"])

                    # An unauthenticated caller is rejected; a different authenticated
                    # owner receives indistinguishable 404s for lifecycle and artifacts.
                    unauthenticated = _HTTPClient(port, "nobody")
                    _status, _body, _headers = unauthenticated.request(
                        "GET", generation_path, expected=401
                    )
                    _status, _body, _headers = other.request("GET", generation_path, expected=404)
                    _status, _body, _headers = other.request(
                        "GET", generation_path + "/files", expected=404
                    )
                    _status, _body, _headers = other.request(
                        "GET", generation_path + "/files/" + app_path, expected=404
                    )
                    _status, _body, _headers = other.request(
                        "GET", generation_path + "/preview", expected=404
                    )

                    supervisor = server.workspace_api.preview_supervisor
                    preview_url = f"http://127.0.0.1:{port}{generation_path}/preview"
                    browser_config = private_dir / "chromium-config.json"
                    browser_config.write_text(json.dumps({
                        "preview_url": preview_url,
                        "session": owner.session,
                    }, separators=(",", ":")), encoding="utf-8")
                    browser_config.chmod(0o600)
                    completed = subprocess.run(
                        [shutil.which("node") or "node", str(BROWSER_DRIVER), str(browser_config)],
                        cwd=ROOT,
                        env={
                            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                            "HOME": str(private_dir),
                            "TMPDIR": str(private_dir),
                            "LANG": "C.UTF-8",
                        },
                        capture_output=True,
                        text=True,
                        timeout=150,
                        check=False,
                    )
                    self.assertEqual(
                        completed.returncode, 0,
                        "Real generated-product Chromium preview acceptance failed.\n"
                        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
                    )
                    marker = "FEATURE_012_GENERATION_PREVIEW_CHROMIUM_RESULT="
                    result_lines = [line for line in completed.stdout.splitlines() if line.startswith(marker)]
                    self.assertEqual(len(result_lines), 1, completed.stdout)
                    browser_result = json.loads(result_lines[0][len(marker):])
                    self.assertEqual(browser_result["result"], "passed")
                    self.assertEqual(browser_result["preview_isolation"], "linux-user-net-mount-namespace")
                    self.assertTrue(browser_result["scripts_blocked"])
                    self.assertEqual(browser_result["external_requests"], 0)

                    # Durable, reviewable test evidence contains no cookies, passwords,
                    # customer data, generated source, or provider response contents.
                    self.acceptance_result = {
                        "result": "passed",
                        "evidence_scope": "deterministic in-process provider fixture; not live-provider acceptance",
                        "generation_id": generation_id,
                        "revision_hash": lifecycle["revision_hash"],
                        "persisted_status_after_restart": lifecycle["status"],
                        "build_outcome": lifecycle["build"]["outcome"],
                        "artifact_count": lifecycle["files"]["count"],
                        "owner_isolation": "other owner received 404 for status, files, artifact, preview",
                        "unauthenticated": "401 authentication_required",
                        "chromium": browser_result,
                        "schema_version": LATEST_SCHEMA_VERSION,
                    }
                    self.assertNotIn(owner.session, json.dumps(self.acceptance_result))
                    self.assertNotIn(PASSWORD, json.dumps(self.acceptance_result))
                    print("FEATURE_012_AUTHENTICATED_E2E_RESULT=" + json.dumps(self.acceptance_result, sort_keys=True))
                finally:
                    if supervisor is not None:
                        supervisor.shutdown()
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=10)
            finally:
                iterations.stop()
