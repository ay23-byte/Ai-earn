"""PR #108 tests: Optional Local Agent (`ai_earn agent`), pairing, outbound polling, sandboxing, and revocation."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from ai_earn.__main__ import main as ai_earn_cli
from ai_earn.agent import (
    LocalAgentApprovalError,
    LocalAgentAuthError,
    LocalAgentClient,
    LocalAgentClientError,
    LocalAgentError,
    LocalAgentExecutor,
    LocalAgentHub,
    is_forbidden_local_path,
    resolve_safe_local_path,
    validate_loopback_ollama_url,
    validate_server_url,
)
from ai_earn.agent.agent_hub import _POSTGRES_AGENT_RLS
from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.cloud_api import create_cloud_app, load_cloud_security_config
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage.artifact_store import InMemoryArtifactStore
from ai_earn.worker import CloudWorker

ROOT = Path(__file__).resolve().parents[1]

try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient

    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False


class _FakeClock:
    def __init__(self, start: int = 1_700_000_000) -> None:
        self.now = start

    def __call__(self) -> float:
        return float(self.now)

    def advance(self, seconds: int) -> None:
        self.now += seconds


def _private_dir(tmp: str, name: str = "private") -> Path:
    priv = Path(tmp) / name
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(priv)
    else:
        priv.mkdir(mode=0o700)
    return priv


class TestLocalAgentSandboxing(unittest.TestCase):
    def test_loopback_ollama_and_https_server_url_validation(self) -> None:
        self.assertEqual(validate_loopback_ollama_url("http://127.0.0.1:11434"), "http://127.0.0.1:11434")
        self.assertEqual(validate_loopback_ollama_url("http://localhost:11434/"), "http://localhost:11434")
        for bad in (
            "https://127.0.0.1:11434",
            "http://169.254.169.254:11434",
            "http://10.0.0.5:11434",
            "http://example.com:11434",
            "http://127.0.0.1:11434/api",
            "http://user:pw@127.0.0.1:11434",
        ):
            with self.assertRaises(LocalAgentClientError):
                validate_loopback_ollama_url(bad)

        self.assertEqual(validate_server_url("https://api.example.com/"), "https://api.example.com")
        with self.assertRaises(LocalAgentClientError):
            validate_server_url("http://api.example.com")
        with self.assertRaises(LocalAgentClientError):
            validate_server_url("http://api.example.com", allow_insecure_http=True)
        self.assertEqual(
            validate_server_url("http://127.0.0.1:8000/", allow_insecure_http=True),
            "http://127.0.0.1:8000",
        )

    def test_path_sandbox_blocks_traversal_symlinks_and_sqlite_files(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            base = Path(tmp)
            allowed = base / "workspace"
            allowed.mkdir()
            sub = allowed / "notes"
            sub.mkdir()
            note = sub / "brief.txt"
            note.write_text("hello local notes", encoding="utf-8")

            secret_dir = base / "outside"
            secret_dir.mkdir()
            secret_file = secret_dir / "secret.txt"
            secret_file.write_text("top secret", encoding="utf-8")

            db_inside = allowed / "state.sqlite3"
            db_inside.write_text("fake sqlite", encoding="utf-8")
            env_inside = allowed / ".env.local"
            env_inside.write_text("SECRET=1", encoding="utf-8")

            resolved = resolve_safe_local_path([allowed], "notes/brief.txt")
            self.assertEqual(resolved, note.resolve())

            for bad_rel in ("../outside/secret.txt", str(secret_file), "state.sqlite3", ".env.local", "bad\x00.txt"):
                with self.assertRaises(LocalAgentClientError):
                    resolve_safe_local_path([allowed], bad_rel)

            self.assertTrue(is_forbidden_local_path(Path("/tmp/auth.sqlite3")))
            self.assertTrue(is_forbidden_local_path(Path.home() / ".ai_earn" / "notes.txt"))

            link_path = allowed / "escape_link.txt"
            try:
                link_path.symlink_to(secret_file)
            except OSError:
                pass
            if link_path.is_symlink():
                with self.assertRaises(LocalAgentClientError):
                    resolve_safe_local_path([allowed], "escape_link.txt")

            executor = LocalAgentExecutor(allowed_roots=[allowed])
            listed = executor.execute("approved_folder_read", {"action": "list", "path": "."})
            names = [e["name"] for e in listed["entries"]]
            self.assertIn("notes", names)
            self.assertNotIn("state.sqlite3", names)
            self.assertNotIn(".env.local", names)
            self.assertNotIn("escape_link.txt", names)

            read_res = executor.execute("approved_folder_read", {"action": "read", "path": "notes/brief.txt"})
            self.assertEqual(read_res["content"], "hello local notes")

    def test_ollama_inference_executes_only_via_loopback(self) -> None:
        seen: list[tuple[str, dict[str, object]]] = []

        def _fake_ollama(url: str, body: dict[str, object]) -> dict[str, object]:
            seen.append((url, body))
            return {"model": body["model"], "response": "local draft summary"}

        executor = LocalAgentExecutor(ollama_url="http://127.0.0.1:11434", ollama_caller=_fake_ollama)
        out = executor.execute("ollama_inference", {"model": "llama3.2", "prompt": "Summarize brief"})
        self.assertEqual(out["response"], "local draft summary")
        self.assertEqual(seen[0][0], "http://127.0.0.1:11434")

    def test_ollama_transport_uses_real_loopback_http_and_rejects_http_errors(self) -> None:
        class _OllamaHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.do_POST()

            def do_POST(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
                length = int(self.headers.get("Content-Length") or 0)
                request_body = json.loads(self.rfile.read(length).decode("utf-8") or "null")
                self.server.requests.append((self.path, request_body))  # type: ignore[attr-defined]
                if self.path != "/api/generate":
                    payload = {"cloud": {"disabled": True}, "details": {"format": "gguf"}}
                elif self.server.response_status == 200:  # type: ignore[attr-defined]
                    payload = {"model": "llama3.2", "response": "real local response"}
                else:
                    payload = {"error": "local model unavailable"}
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(self.server.response_status if self.path == "/api/generate" else 200)  # type: ignore[attr-defined]
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, _fmt: str, *_args: object) -> None:
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), _OllamaHandler)
        server.daemon_threads = True
        server.requests = []  # type: ignore[attr-defined]
        server.response_status = 200  # type: ignore[attr-defined]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            executor = LocalAgentExecutor(
                ollama_url=f"http://127.0.0.1:{server.server_port}"
            )
            result = executor.execute(
                "ollama_inference", {"model": "llama3.2", "prompt": "Summarize this brief"}
            )
            self.assertEqual(result["response"], "real local response")
            self.assertEqual([path for path, _body in server.requests], ["/api/status", "/api/show", "/api/generate"])  # type: ignore[attr-defined]
            self.assertEqual(server.requests[1], ("/api/show", {"model": "llama3.2:latest:local"}))  # type: ignore[attr-defined]
            self.assertEqual(server.requests[2][1]["prompt"], "Summarize this brief")  # type: ignore[attr-defined]

            server.response_status = 503  # type: ignore[attr-defined]
            with self.assertRaisesRegex(LocalAgentClientError, "HTTP 503"):
                executor.execute("ollama_inference", {"model": "llama3.2", "prompt": "retry"})
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_cloud_agent_client_does_not_follow_redirects(self) -> None:
        class _CloudHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
                self.server.requests.append((self.command, self.path, self.headers.get("Authorization")))  # type: ignore[attr-defined]
                raw = json.dumps({"ok": False, "error": {"code": "redirect_refused"}}).encode("utf-8")
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/redirect-target")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
                self.server.requests.append((self.command, self.path, self.headers.get("Authorization")))  # type: ignore[attr-defined]
                raw = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, _fmt: str, *_args: object) -> None:
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), _CloudHandler)
        server.daemon_threads = True
        server.requests = []  # type: ignore[attr-defined]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = LocalAgentClient(
                f"http://127.0.0.1:{server.server_port}",
                agent_token="disposable-test-agent-token",
                allow_insecure_http=True,
            )
            status, body = client._call("POST", "/api/v1/agent/jobs/poll", payload={})
            self.assertEqual(status, 302)
            self.assertEqual(body["error"]["code"], "redirect_refused")
            self.assertEqual(
                server.requests,  # type: ignore[attr-defined]
                [("POST", "/api/v1/agent/jobs/poll", "Bearer disposable-test-agent-token")],
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_postgres_rls_and_runtime_grants_present(self) -> None:
        rls_sql = "\n".join(_POSTGRES_AGENT_RLS)
        for tbl in ("local_agent_pairing_codes", "local_agents", "local_agent_jobs"):
            self.assertIn(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY", rls_sql)
        self.assertIn("ai_earn_exchange_agent_pairing", rls_sql)
        self.assertIn("ai_earn_authenticate_local_agent", rls_sql)
        self.assertIn("SECURITY DEFINER", rls_sql)

        runtime_src = (ROOT / "ai_earn" / "cloud_api" / "runtime.py").read_text(encoding="utf-8")
        self.assertIn("ensure_agent_schema", runtime_src)
        self.assertIn("ai_earn_exchange_agent_pairing", runtime_src)
        self.assertIn("ai_earn_authenticate_local_agent", runtime_src)


class TestLocalAgentHubAndCloudIndependence(unittest.TestCase):
    def _make_state(self, tmp: str):
        priv = _private_dir(tmp)
        clock = _FakeClock()
        auth_store = AuthStorage(priv / "auth.sqlite3")
        with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
            auth = AuthService(auth_store, clock)
            auth.register("alice_agent", "StrongPass!123456")
            tok = auth.login("alice_agent", "StrongPass!123456")
        owner_id = str(auth.profile(tok)["id"])
        state = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
        for ver in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(state, f"migrate_to_v{ver}")(priv / f"before-v{ver}.sqlite3", confirmed=True)
        return auth, tok, owner_id, state, clock

    def test_pairing_single_use_ttl_expiry_and_cloud_worker_independence(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            auth, tok, owner_id, state, clock = self._make_state(tmp)
            hub = LocalAgentHub(state, clock=clock)
            hub.ensure_schema()

            # 1. Pairing code expires after 300s and is single-use
            expired_pair = hub.create_pairing_code(owner_id, ttl_seconds=60)
            clock.advance(61)
            with self.assertRaises(LocalAgentAuthError):
                hub.exchange_pairing_code(expired_pair["pairing_code"])

            pair = hub.create_pairing_code(owner_id, agent_name="laptop-1")
            paired = hub.exchange_pairing_code(pair["pairing_code"])
            with self.assertRaises(LocalAgentAuthError):
                hub.exchange_pairing_code(pair["pairing_code"])

            # Raw token is never exposed in list_agents
            agents = hub.list_agents(owner_id)
            self.assertEqual(len(agents), 1)
            self.assertNotIn("token_hash", agents[0])
            self.assertNotIn(paired["agent_token"], json.dumps(agents))

            # 2. Local jobs expire cleanly at TTL when laptop is offline
            local_job_id = hub.enqueue_job(owner_id, "ollama_inference", payload={"prompt": "hi"}, ttl_seconds=120)
            clock.advance(121)
            jobs = hub.list_jobs(owner_id)
            self.assertEqual(jobs[0]["id"], local_job_id)
            self.assertEqual(jobs[0]["status"], "expired")

            # 3. CloudWorker still processes cloud jobs with ZERO connected local agents
            hub.revoke_agent(owner_id, paired["agent_id"])
            worker = CloudWorker(state, artifact_store=InMemoryArtifactStore(), clock=clock)
            worker.ensure_schema()
            cjob_id = worker.enqueue_job(owner_id, "financial_reconciliation")
            summary = worker.run_once()
            self.assertEqual(summary["processed"][0]["job_id"], cjob_id)
            self.assertEqual(summary["processed"][0]["status"], "completed")

            # 4. Bounded upload check + approval gate on approved_local_tool
            with self.assertRaises(LocalAgentApprovalError):
                hub.enqueue_job(owner_id, "approved_local_tool", payload={"tool": "file_sha256", "path": "x.txt"})

            with self.assertRaises(LocalAgentError):
                hub.complete_job(
                    paired["agent_token"],
                    local_job_id,
                    "a" * 32,
                    result={"blob": "x" * 70_000},
                )


@unittest.skipUnless(_HAS_FASTAPI, "requires optional FastAPI/httpx from requirements-cloud.txt")
class TestLocalAgentCloudAPIAndCLI(unittest.TestCase):
    def _make_stack(self, tmp: str, *, local_agents_enabled: bool = True):
        priv = _private_dir(tmp)
        clock = _FakeClock()
        auth_store = AuthStorage(priv / "auth.sqlite3")
        state = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
        for ver in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(state, f"migrate_to_v{ver}")(priv / f"before-v{ver}.sqlite3", confirmed=True)
        with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
            auth = AuthService(auth_store, clock)
        worker = CloudWorker(state, artifact_store=InMemoryArtifactStore(), clock=clock)
        worker.ensure_schema()
        hub = LocalAgentHub(state, clock=clock)
        hub.ensure_schema()
        sec = load_cloud_security_config(
            {
                "AI_EARN_ENV": "test",
                "AI_EARN_LOCAL_AGENTS_ENABLED": "1" if local_agents_enabled else "0",
            }
        )
        app = create_cloud_app(
            auth,
            state,
            artifact_store=InMemoryArtifactStore(),
            worker=worker,
            agent_hub=hub,
            security_config=sec,
        )
        return app, clock, priv

    def _register_and_headers(self, client: "TestClient", username: str) -> dict[str, str]:
        csrf = client.get("/api/v1/csrf").json()["data"]["csrf_token"]
        headers = {"Origin": "https://testserver", "X-CSRF-Token": csrf}
        with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
            resp = client.post(
                "/api/v1/auth/register",
                json={"username": username, "password": "StrongPass!123456"},
                headers=headers,
            )
        self.assertEqual(resp.status_code, 201)
        return headers

    def test_end_to_end_agent_pairing_execution_revocation_cancellation_and_zero_ports(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            app, clock, _priv = self._make_stack(tmp)
            work_dir = Path(tmp) / "work_docs"
            work_dir.mkdir()
            sample = work_dir / "report.txt"
            sample.write_text("quarterly local data", encoding="utf-8")

            with TestClient(app, base_url="https://testserver") as client_a, TestClient(
                app, base_url="https://testserver"
            ) as client_b:
                headers_a = self._register_and_headers(client_a, "alice_cloud")
                headers_b = self._register_and_headers(client_b, "bob_cloud")

                # 1. Browser creates pairing code
                p_resp = client_a.post(
                    "/api/v1/agents/pairing-codes",
                    json={"agent_name": "alice-laptop"},
                    headers=headers_a,
                )
                self.assertEqual(p_resp.status_code, 201)
                pairing_code = p_resp.json()["data"]["pairing_code"]

                # Transport bridging LocalAgentClient -> FastAPI TestClient without opening any sockets
                def _transport(method: str, path: str, body: dict | None, headers: dict[str, str]):
                    res = client_a.request(method, path, json=body, headers=headers)
                    return res.status_code, res.json()

                executor = LocalAgentExecutor(allowed_roots=[work_dir])
                agent = LocalAgentClient(
                    "https://testserver",
                    executor=executor,
                    transport=_transport,
                )

                # Verify zero listening socket binds during pairing & execution
                with patch.object(socket.socket, "bind", side_effect=AssertionError("must not bind listening ports")):
                    paired = agent.pair(pairing_code)
                    agent_id = paired["agent_id"]

                    # Cross-tenant isolation: Bob cannot see or revoke Alice's agent
                    self.assertEqual(client_b.get("/api/v1/agents").json()["data"]["items"], [])
                    self.assertEqual(
                        client_b.post(f"/api/v1/agents/{agent_id}/revoke", json={}, headers=headers_b).status_code,
                        404,
                    )

                    # 2. Enqueue approved_folder_read -> LocalAgent executes -> verifies result
                    j_resp = client_a.post(
                        "/api/v1/agents/jobs",
                        json={
                            "capability": "approved_folder_read",
                            "payload": {"action": "read", "path": "report.txt"},
                        },
                        headers=headers_a,
                    )
                    self.assertEqual(j_resp.status_code, 201)
                    run_out = agent.run_once()
                    self.assertTrue(run_out["processed"])
                    self.assertEqual(run_out["job"]["status"], "completed")
                    self.assertEqual(run_out["job"]["result"]["content"], "quarterly local data")

                    # 3. approved_local_tool requires server-side approved approval_id
                    bad_tool = client_a.post(
                        "/api/v1/agents/jobs",
                        json={
                            "capability": "approved_local_tool",
                            "payload": {"tool": "file_sha256", "path": "report.txt"},
                        },
                        headers=headers_a,
                    )
                    self.assertEqual(bad_tool.status_code, 403)

                    prop = client_a.post(
                        "/api/v1/ai/proposals",
                        json={"tool_name": "local_agent_action", "args": {"tool": "file_sha256", "path": "report.txt"}},
                        headers={**headers_a, "Idempotency-Key": "agent-appr-1"},
                    )
                    self.assertEqual(prop.status_code, 201)
                    appr_id = prop.json()["data"]["proposal"]["approval_id"]
                    dec = client_a.post(
                        f"/api/v1/ai/approvals/{appr_id}/decision",
                        json={"decision": "approved", "confirmed": True},
                        headers={**headers_a, "Idempotency-Key": "agent-appr-1-ok"},
                    )
                    self.assertEqual(dec.status_code, 200)

                    ok_tool = client_a.post(
                        "/api/v1/agents/jobs",
                        json={
                            "capability": "approved_local_tool",
                            "payload": {"tool": "file_sha256", "path": "report.txt"},
                            "approval_id": appr_id,
                        },
                        headers=headers_a,
                    )
                    self.assertEqual(ok_tool.status_code, 201)
                    tool_run = agent.run_once()
                    self.assertEqual(tool_run["job"]["status"], "completed")
                    self.assertEqual(len(tool_run["job"]["result"]["sha256"]), 64)

                    # 4. Cancellation check via heartbeat
                    j_cancel = client_a.post(
                        "/api/v1/agents/jobs",
                        json={"capability": "approved_folder_read", "payload": {"action": "list", "path": "."}},
                        headers=headers_a,
                    )
                    cancel_job_id = j_cancel.json()["data"]["job_id"]
                    claimed = agent.poll_job()
                    self.assertIsNotNone(claimed)
                    assert claimed is not None
                    self.assertEqual(
                        client_a.post(
                            f"/api/v1/agents/jobs/{cancel_job_id}/cancel",
                            json={},
                            headers=headers_a,
                        ).status_code,
                        200,
                    )
                    hb = agent.heartbeat(cancel_job_id, claimed["lease_id"])
                    self.assertTrue(hb["cancelled"])
                    fin = agent.complete_job(
                        cancel_job_id,
                        claimed["lease_id"],
                        status="completed",
                        result={"ignored": True},
                    )
                    self.assertEqual(fin["status"], "cancelled")

                    # 5. Revoking agent token immediately blocks subsequent polls/heartbeats (401)
                    rev = client_a.post(f"/api/v1/agents/{agent_id}/revoke", json={}, headers=headers_a)
                    self.assertEqual(rev.status_code, 200)
                    with self.assertRaises(LocalAgentAuthError):
                        agent.poll_job()
                    with self.assertRaises(LocalAgentAuthError):
                        agent.heartbeat(cancel_job_id, claimed["lease_id"])

    def test_feature_flag_disable_local_agents_keeps_cloud_api_working(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            app, _clock, _priv = self._make_stack(tmp, local_agents_enabled=False)
            with TestClient(app, base_url="https://testserver") as client:
                headers = self._register_and_headers(client, "flag_user")
                self.assertEqual(client.get("/healthz").status_code, 200)
                self.assertEqual(client.get("/readyz").status_code, 200)
                self.assertEqual(client.get("/api/v1/agents").status_code, 503)
                self.assertEqual(
                    client.post("/api/v1/agents/pairing-codes", json={}, headers=headers).status_code,
                    503,
                )
                self.assertEqual(
                    client.post("/api/v1/agent/jobs/poll", json={}).status_code,
                    503,
                )
                # Cloud worker continues operating normally when local agents are disabled
                self.assertEqual(
                    client.post(
                        "/api/v1/worker/jobs",
                        json={"job_type": "financial_reconciliation"},
                        headers=headers,
                    ).status_code,
                    201,
                )

    def test_agent_cli_pair_status_and_run_once(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = _private_dir(tmp, "cfg")
            cfg_file = priv / "agent-creds.json"
            work_dir = Path(tmp) / "docs"
            work_dir.mkdir()
            (work_dir / "hello.txt").write_text("cli ok", encoding="utf-8")

            with patch(
                "ai_earn.agent.agent_cli.LocalAgentClient.pair",
                return_value={
                    "agent_id": "a" * 32,
                    "owner_id": "b" * 32,
                    "agent_name": "cli-box",
                    "agent_token": "aea_secret_cli_token",
                    "allowed_capabilities": ["approved_folder_read"],
                },
            ):
                out, err = io.StringIO(), io.StringIO()
                rc = ai_earn_cli(
                    ["agent", "pair", "--server", "https://cloud.example.com", "--code", "aep_1234567890123456", "--config", str(cfg_file)],
                    {},
                    out,
                    err,
                )
                self.assertEqual(rc, 0, err.getvalue())
                self.assertTrue(cfg_file.is_file())

            out2, err2 = io.StringIO(), io.StringIO()
            rc2 = ai_earn_cli(["agent", "status", "--config", str(cfg_file)], {}, out2, err2)
            self.assertEqual(rc2, 0)
            status_data = json.loads(out2.getvalue())
            self.assertTrue(status_data["token_present"])
            self.assertNotIn("aea_secret_cli_token", out2.getvalue())

            with patch(
                "ai_earn.agent.agent_cli.LocalAgentClient.run_once",
                return_value={"processed": False, "job": None},
            ):
                out3, err3 = io.StringIO(), io.StringIO()
                rc3 = ai_earn_cli(
                    ["agent", "run", "--config", str(cfg_file), "--allow-dir", str(work_dir), "--once"],
                    {},
                    out3,
                    err3,
                )
                self.assertEqual(rc3, 0, err3.getvalue())
