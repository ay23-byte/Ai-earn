"""PR 6 tests: multi-agent retry classification, HTTP scheduler routes, and concurrent/timeout stress tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import http.client
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest

from ai_earn.auth import AccessDenied, AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.agent_orchestrator import AgentOrchestrator, AgentScheduler, OrchestratorError, classify_failure
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.opportunity_intel import OpportunityIntelService
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage, _check_integrity


class PR6AgentsSchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.priv = Path(self._tmp.name) / "private"
        if os.name == "nt":
            from ai_earn.windows_security import create_private_directory

            create_private_directory(self.priv)
        else:
            self.priv.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.auth_db = self.priv / "auth.sqlite3"
        self.state_db = self.priv / "state.sqlite3"
        self.auth = AuthService(AuthStorage(self.auth_db))
        StateStorage(self.state_db, create=True, confirmed=True)
        for ver in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(StateStorage(self.state_db), f"migrate_to_v{ver}")(
                self.priv / f"before-v{ver}.sqlite3",
                confirmed=True,
            )
        self.state = StateStorage(self.state_db)
        self.auth.register("owner1", "StrongPass!1234", "Owner One")
        self.auth.register("owner2", "StrongPass!5678", "Owner Two")

        metrics = DashboardMetrics(self.auth, self.state)
        self.server = EarnOSHTTPServer(
            ("127.0.0.1", 0),
            EarnOSHandler,
            self.auth,
            self.state,
            metrics,
            DASHBOARD_ROOT,
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.host = f"127.0.0.1:{self.server.server_port}"

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _http(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        session: str | None = None,
        csrf: str | None = None,
    ) -> tuple[int, dict]:
        conn = http.client.HTTPConnection(self.host, timeout=15)
        headers: dict[str, str] = {"Origin": f"http://{self.host}"}
        cookies = []
        if session:
            cookies.append(f"ai_earn_session={session}")
        if csrf:
            cookies.append(f"ai_earn_csrf={csrf}")
            headers["X-CSRF-Token"] = csrf
        if cookies:
            headers["Cookie"] = "; ".join(cookies)
        raw = b""
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw if body is not None else None, headers=headers)
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        jar: dict[str, str] = {}
        for hdr in resp.getheaders():
            if hdr[0].lower() == "set-cookie":
                parsed = SimpleCookie()
                parsed.load(hdr[1])
                for k, m in parsed.items():
                    jar[k] = m.value
        conn.close()
        data["_cookies"] = jar
        return resp.status, data

    def _login(self, username: str, password: str) -> tuple[str, str]:
        st, csrf_res = self._http("GET", "/api/v1/csrf")
        self.assertEqual(st, 200)
        csrf = csrf_res["data"]["csrf_token"]
        st, login_res = self._http(
            "POST",
            "/api/v1/auth/login",
            {"username": username, "password": password},
            csrf=csrf,
        )
        self.assertEqual(st, 200)
        return login_res["_cookies"]["ai_earn_session"], csrf

    def test_retry_classification_permanent_vs_transient_and_http(self) -> None:
        self.assertEqual(classify_failure("Request timed out after 10s", "failed")["failure_class"], "transient")
        self.assertEqual(classify_failure("HTTP 503 Service Unavailable", "failed")["failure_class"], "transient")
        self.assertEqual(classify_failure("Emergency stop active", "blocked_emergency")["failure_class"], "transient")
        self.assertEqual(classify_failure("opportunity_verification requires opportunity_id.", "failed")["failure_class"], "permanent")
        self.assertEqual(classify_failure("Invalid payload schema", "failed")["failure_class"], "permanent")
        self.assertEqual(classify_failure("", "completed")["failure_class"], "none")

        s1, c1 = self._login("owner1", "StrongPass!1234")
        s2, _c2 = self._login("owner2", "StrongPass!5678")

        # 1. Permanent failure via missing required input -> recorded as permanent & retry blocked
        st, fail_perm = self._http(
            "POST",
            "/api/v1/workspace/agents/run",
            {"agent_name": "opportunity_verification", "payload": {}},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)
        st, agents_list = self._http("GET", "/api/v1/workspace/agents", session=s1)
        self.assertEqual(st, 200)
        perm_run = next(r for r in agents_list["data"]["runs"] if r["agent_name"] == "opportunity_verification")
        self.assertEqual(perm_run["failure_class"], "permanent")
        self.assertFalse(perm_run["retryable"])

        st, cls_res = self._http(
            "GET", f"/api/v1/workspace/agents/runs/{perm_run['id']}/classification", session=s1
        )
        self.assertEqual(st, 200)
        self.assertEqual(cls_res["data"]["classification"]["failure_class"], "permanent")

        # Owner2 cannot inspect owner1's run classification
        st, _ = self._http(
            "GET", f"/api/v1/workspace/agents/runs/{perm_run['id']}/classification", session=s2
        )
        self.assertEqual(st, 404)

        # Retry without allow_permanent is rejected
        st, retry_err = self._http(
            "POST", f"/api/v1/workspace/agents/runs/{perm_run['id']}/retry", {}, session=s1, csrf=c1
        )
        self.assertEqual(st, 400)
        self.assertIn("Permanent failure is not retryable", retry_err["error"]["message"])

        # 2. Transient failure (emergency stop blocked -> cleared -> retried with backoff)
        self._http("POST", "/api/v1/workspace/agents/emergency-stop", {"paused": True}, session=s1, csrf=c1)
        st, blocked = self._http(
            "POST",
            "/api/v1/workspace/agents/run",
            {"agent_name": "opportunity_discovery", "payload": {"limit": 5}},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)
        st, list_after = self._http("GET", "/api/v1/workspace/agents", session=s1)
        blocked_run = next(r for r in list_after["data"]["runs"] if r["status"] == "blocked_emergency")
        self.assertEqual(blocked_run["failure_class"], "transient")
        self.assertTrue(blocked_run["retryable"])
        self.assertEqual(blocked_run["retry_backoff_seconds"], 5)

        self._http("POST", "/api/v1/workspace/agents/emergency-stop", {"paused": False}, session=s1, csrf=c1)
        st, retried = self._http(
            "POST", f"/api/v1/workspace/agents/runs/{blocked_run['id']}/retry", {}, session=s1, csrf=c1
        )
        self.assertEqual(st, 200)
        self.assertEqual(retried["data"]["run"]["status"], "completed")
        self.assertEqual(retried["data"]["run"]["retry_count"], 1)

    def test_http_scheduler_pause_resume_start_stop_and_owner_isolation(self) -> None:
        s1, c1 = self._login("owner1", "StrongPass!1234")
        s2, c2 = self._login("owner2", "StrongPass!5678")

        st, init_st = self._http("GET", "/api/v1/workspace/agents/scheduler", session=s1)
        self.assertEqual(st, 200)
        self.assertFalse(init_st["data"]["scheduler"]["paused"])
        self.assertFalse(init_st["data"]["scheduler"]["running"])

        # Pause owner1 scheduler via HTTP
        st, paused_st = self._http(
            "POST",
            "/api/v1/workspace/agents/scheduler/pause",
            {"reason": "Maintenance window"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertTrue(paused_st["data"]["scheduler"]["paused"])
        self.assertEqual(paused_st["data"]["scheduler"]["pause_reason"], "Maintenance window")

        # Owner2 scheduler remains unpaused and can execute a cycle
        st, o2_st = self._http("GET", "/api/v1/workspace/agents/scheduler", session=s2)
        self.assertEqual(st, 200)
        self.assertFalse(o2_st["data"]["scheduler"]["paused"])
        st, o2_cyc = self._http("POST", "/api/v1/workspace/agents/cycle", {}, session=s2, csrf=c2)
        self.assertEqual(st, 200)
        self.assertIn("scout_run_id", o2_cyc["data"])

        # Owner1 cycle is blocked while scheduler is paused
        st, cyc_blocked = self._http("POST", "/api/v1/workspace/agents/cycle", {}, session=s1, csrf=c1)
        self.assertEqual(st, 400)
        self.assertIn("Scheduler is paused", cyc_blocked["error"]["message"])

        # Durable across fresh AgentOrchestrator instance
        tok1 = self.auth.login("owner1", "StrongPass!1234")
        fresh_orch = AgentOrchestrator(self.auth, self.state)
        self.assertTrue(fresh_orch.is_scheduler_paused(tok1))

        # Resume owner1 scheduler & run cycle
        st, res_st = self._http("POST", "/api/v1/workspace/agents/scheduler/resume", {}, session=s1, csrf=c1)
        self.assertEqual(st, 200)
        self.assertFalse(res_st["data"]["scheduler"]["paused"])
        st, cyc_ok = self._http("POST", "/api/v1/workspace/agents/cycle", {}, session=s1, csrf=c1)
        self.assertEqual(st, 200)

        # Start & stop background scheduler over HTTP
        st, started = self._http(
            "POST",
            "/api/v1/workspace/agents/scheduler/start",
            {"interval_seconds": 0.05},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertTrue(started["data"]["scheduler"]["running"])
        time.sleep(0.12)
        st, stopped = self._http("POST", "/api/v1/workspace/agents/scheduler/stop", {}, session=s1, csrf=c1)
        self.assertEqual(st, 200)
        self.assertFalse(stopped["data"]["scheduler"]["running"])
        self.assertGreaterEqual(stopped["data"]["scheduler"]["cycles_completed"], 2)

    def test_concurrent_dispatch_and_cycle_timeout_stress(self) -> None:
        tok1 = self.auth.login("owner1", "StrongPass!1234")
        tok2 = self.auth.login("owner2", "StrongPass!5678")

        # Slow source simulation to test cycle_timeout_seconds budget enforcement
        class _SlowIntel(OpportunityIntelService):
            def list_sources(self, token: str):
                return [
                    {"id": "src_a", "paused": False, "last_synced_at": 0, "poll_interval_seconds": 60},
                    {"id": "src_b", "paused": False, "last_synced_at": 0, "poll_interval_seconds": 60},
                ]

            def sync_source(self, token: str, source_id: str, limit: int = 20):
                time.sleep(0.08)
                return {"fetched": 1, "imported": 0}

        orch = AgentOrchestrator(self.auth, self.state, intel_service=_SlowIntel(self.auth, self.state))
        cyc = orch.run_scheduled_cycle(tok1, sync_sources=True, force_sync=True, cycle_timeout_seconds=0.05)
        self.assertTrue(cyc["timed_out"])
        self.assertEqual(len(cyc["synced_sources"]), 1)
        self.assertEqual(len(cyc["source_errors"]), 1)
        self.assertIn("Cycle timeout exceeded", cyc["source_errors"][0]["error"])

        # Concurrent multi-thread stress test (10 worker threads mixing read, consequential dedup, and multi-owner isolation)
        errors: list[Exception] = []
        consequential_ids: list[str] = []
        lock = threading.Lock()

        def worker(idx: int) -> None:
            try:
                t = tok1 if idx % 2 == 0 else tok2
                if idx % 3 == 0:
                    run = orch.dispatch_agent(
                        tok1,
                        agent_name="marketplace_publishing",
                        payload={"listing_id": "concurrent_lst_1"},
                    )
                    with lock:
                        consequential_ids.append(run["id"])
                else:
                    run = orch.dispatch_agent(t, agent_name="performance_analysis", payload={"worker": idx})
                    if run["status"] != "completed":
                        raise AssertionError(f"Unexpected status: {run}")
            except Exception as exc:
                with lock:
                    errors.append(exc)

        with ThreadPoolExecutor(max_workers=10) as pool:
            list(pool.map(worker, range(18)))

        self.assertEqual(errors, [])
        # All concurrent identical consequential requests collapsed cleanly into 1 approval_required run
        self.assertGreaterEqual(len(consequential_ids), 4)
        self.assertEqual(len(set(consequential_ids)), 1)

        # Transient error inside background AgentScheduler loop does not crash thread and stops cleanly
        sched = AgentScheduler(orch, tok1, interval_seconds=0.05)
        orch.pause_scheduler(tok1, reason="stress check")
        sched.start()
        time.sleep(0.08)
        sched.stop(timeout=2.0)
        self.assertFalse(sched.status()["running"])

        # Cross-owner access check on concurrent consequential run
        with self.assertRaises(AccessDenied):
            orch.get_run(tok2, consequential_ids[0])
        with self.assertRaises(OrchestratorError):
            orch.run_scheduled_cycle(tok1)

        # Database integrity remains 100% clean after concurrent stress
        with self.state.transaction() as conn:
            _check_integrity(conn)


if __name__ == "__main__":
    unittest.main()
