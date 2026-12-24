"""PR 7 tests: Dashboard UI-to-API consistency & full HTTP E2E tests.

Covers:
1. Static + structural consistency between dashboard/app.html, dashboard/app.js,
   and backend WorkspaceAPI resources/fields/routes.
2. End-to-end HTTP journeys matching every PR 7 dashboard control:
   - Draft proposal editing (PATCH /proposals/{id})
   - Refunds, platform/gateway fees, chargebacks, and FX difference logging & verification
   - CSV statement upload & tolerance reconciliation + explicit human confirmation
   - Detailed reconciliation summary consistency across all financial components
   - Agent scheduler pause/resume/start/stop & run failure classification/retry metadata
   - Cross-owner isolation across all PR 5/6/7 endpoints.
"""
from __future__ import annotations

import http.client
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.workspace_api import WorkspaceAPI


ROOT = Path(__file__).resolve().parent.parent
APP_HTML = ROOT / "dashboard" / "app.html"
APP_JS = ROOT / "dashboard" / "app.js"
BROWSER_QA_SCRIPT = ROOT / "tools" / "browser_qa" / "smoke.mjs"
BROWSER_QA_CHROMIUM = ROOT / "tools" / "browser_qa" / "node_modules" / "@sparticuz" / "chromium" / "package.json"


class _HTTPClient:
    def __init__(self, port: int, username: str, password: str):
        self.port = port
        self.host = f"127.0.0.1:{port}"
        self.username = username
        self.password = password
        self.csrf = ""
        self.session = ""
        self.counter = 0

    @staticmethod
    def _cookie(headers, name: str) -> str:
        jar = SimpleCookie()
        for key, value in headers:
            if key.lower() == "set-cookie":
                jar.load(value)
        return jar[name].value if name in jar else ""

    def request(
        self,
        method: str,
        path: str,
        payload=None,
        *,
        authenticated: bool = True,
        expected: int = 200,
    ):
        headers = {"Host": self.host}
        if authenticated and self.session:
            headers["Cookie"] = f"ai_earn_session={self.session}"
        if self.csrf:
            cookie = headers.get("Cookie", "")
            headers["Cookie"] = (cookie + "; " if cookie else "") + f"ai_earn_csrf={self.csrf}"
        body = None
        if payload is not None:
            body = json.dumps(payload)
            headers["Content-Type"] = "application/json"
            headers["Origin"] = "http://" + self.host
            headers["X-CSRF-Token"] = self.csrf
            self.counter += 1
            headers["Idempotency-Key"] = f"pr7-e2e-{self.username}-{self.counter:04d}"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            resp_headers = resp.getheaders()
            ctype = resp.getheader("Content-Type", "")
            decoded = json.loads(raw) if raw and ctype.startswith("application/json") else raw
            if method == "GET" and path == "/api/v1/csrf":
                self.csrf = self._cookie(resp_headers, "ai_earn_csrf")
            if (
                method == "POST"
                and path in {"/api/v1/auth/login", "/api/v1/auth/register"}
                and resp.status in {200, 201}
            ):
                self.session = self._cookie(resp_headers, "ai_earn_session")
            if resp.status != expected:
                raise AssertionError(f"HTTP {resp.status}, expected {expected} for {method} {path}: {decoded}")
            return decoded
        finally:
            conn.close()

    def login(self):
        self.request("GET", "/api/v1/csrf", authenticated=False)
        return self.request(
            "POST",
            "/api/v1/auth/login",
            {"username": self.username, "password": self.password},
            authenticated=False,
        )

    def get(self, path: str, expected: int = 200):
        return self.request("GET", path, expected=expected)

    def post(self, path: str, payload=None, expected: int = 200):
        return self.request("POST", path, payload if payload is not None else {}, expected=expected)

    def patch(self, path: str, payload=None, expected: int = 200):
        return self.request("PATCH", path, payload if payload is not None else {}, expected=expected)


class DashboardUIToAPIConsistencyTests(unittest.TestCase):
    def test_pr7_html_elements_and_unique_ids(self):
        html = APP_HTML.read_text(encoding="utf-8")
        js = APP_JS.read_text(encoding="utf-8")

        ids = re.findall(r'id="([^"]+)"', html)
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        self.assertEqual(duplicates, [], f"Duplicate HTML IDs: {duplicates}")

        panel_ids = ["settlementCsvPanel", "reconciliationSummaryPanel"]
        for elem_id in panel_ids:
            self.assertIn(f'id="{elem_id}"', html, f"Missing HTML element #{elem_id}")

        required_js_ids = [
            "settlementCsvForm",
            "settlementCsvFile",
            "settlementCsvText",
            "settlementTolPaise",
            "settlementTolBps",
            "settlementAllowFx",
            "settlementReconcileOutput",
            "reconciliationSummaryRows",
            "refreshReconciliationBtn",
            "orchSchedulerPill",
            "orchSchedulerSummary",
            "orchSchedPauseBtn",
            "orchSchedResumeBtn",
            "orchSchedStartBtn",
            "orchSchedStopBtn",
        ]
        for elem_id in required_js_ids:
            self.assertIn(f'id="{elem_id}"', html, f"Missing HTML element #{elem_id}")
            self.assertIn(elem_id, js, f"Dashboard JS does not reference #{elem_id}")

        for res in ("payments", "refunds", "chargebacks", "fx-differences", "expenses", "fees", "ledger"):
            self.assertIn(f'data-live-resource="{res}"', html)

    def test_live_resources_fields_match_workspace_api_allowed_fields(self):
        js = APP_JS.read_text(encoding="utf-8")
        # Extract each resource block inside LIVE_RESOURCES = { ... };
        m = re.search(r"const LIVE_RESOURCES\s*=\s*\{(.*?)\n\};", js, re.DOTALL)
        self.assertIsNotNone(m, "LIVE_RESOURCES object not found in dashboard/app.js")
        block = m.group(1)
        resource_entries = re.findall(
            r'(?:"([a-z-]+)"|([a-z_]+))\s*:\s*\{title:"[^"]+",fields:\[(.*?)\]',
            block,
        )
        self.assertGreaterEqual(len(resource_entries), 17)
        for quoted_name, bare_name, fields_raw in resource_entries:
            res_name = quoted_name or bare_name
            ui_fields = set(re.findall(r'\["([a-z_]+)"', fields_raw))
            if res_name == "projects":
                api_fields = {"customer_id", "title", "description", "priority", "deadline_at", "estimated_duration_seconds"}
            else:
                api_fields = WorkspaceAPI._create_fields(res_name)
            self.assertTrue(
                ui_fields.issubset(api_fields),
                f"UI fields for {res_name} ({ui_fields - api_fields}) are not allowed by WorkspaceAPI",
            )

    def test_dashboard_js_uses_no_bind_all_interfaces_and_uses_relative_api_paths(self):
        html = APP_HTML.read_text(encoding="utf-8")
        js = APP_JS.read_text(encoding="utf-8")
        self.assertNotIn("0.0.0.0", html)
        self.assertNotIn("0.0.0.0", js)
        for endpoint in (
            "/api/v1/workspace/settlement/reconcile",
            "/api/v1/workspace/settlement/",
            "/api/v1/workspace/reconciliation",
            "/api/v1/workspace/agents/scheduler/",
            "/api/v1/workspace/proposals/",
        ):
            self.assertIn(endpoint, js)


class DashboardPR7HTTPEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp.cleanup)
        self.private_dir = Path(self.temp.name) / "private"
        if os.name == "nt":
            from ai_earn.windows_security import create_private_directory
            create_private_directory(self.private_dir)
        else:
            self.private_dir.mkdir(mode=0o700)

        iterations = patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000)
        iterations.start()
        self.addCleanup(iterations.stop)

        self.auth = AuthService(AuthStorage(self.private_dir / "auth.sqlite3"))
        self.auth.register("owner", "disposable e2e password")
        self.auth.register("other", "disposable e2e password")

        state_path = self.private_dir / "state.sqlite3"
        StateStorage(state_path, create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(StateStorage(state_path), f"migrate_to_v{version}")(
                self.private_dir / f"before-v{version}.sqlite3",
                confirmed=True,
            )
        self.state = StateStorage(state_path)
        self.metrics = DashboardMetrics(self.auth, self.state)
        self.server = EarnOSHTTPServer(
            ("127.0.0.1", 0),
            EarnOSHandler,
            auth=self.auth,
            state=self.state,
            metrics=self.metrics,
            dashboard_root=DASHBOARD_ROOT,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

        self.owner = _HTTPClient(self.port, "owner", "disposable e2e password")
        self.other = _HTTPClient(self.port, "other", "disposable e2e password")
        self.owner.login()
        self.other.login()

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_static_dashboard_assets_served_over_http(self):
        raw_html = self.owner.get("/app.html")
        raw_js = self.owner.get("/app.js")
        self.assertIn(b'id="settlementCsvPanel"', raw_html)
        self.assertIn(b'id="orchSchedPauseBtn"', raw_html)
        self.assertIn(b"settlementCsvForm", raw_js)
        self.assertIn(b"orchSchedPauseBtn", raw_js)

    def test_proposal_edit_finance_csv_settlement_and_reconciliation_e2e(self):
        # 1. Service -> Customer -> Draft Proposal -> Edit Proposal (PR 7 UI workflow)
        cust_id = self.owner.post(
            "/api/v1/workspace/customers",
            {"name": "Acme Ltd", "contact": "acme@example.test"},
            expected=201,
        )["data"]["id"]
        svc_id = self.owner.post(
            "/api/v1/workspace/services",
            {
                "title": "Audit Sprint",
                "scope": "Full repo security audit",
                "deliverable": "Written report",
                "price_paise": 150000,
                "revisions": 1,
            },
            expected=201,
        )["data"]["id"]
        self.owner.post(f"/api/v1/workspace/services/{svc_id}/actions/publish")

        prop_id = self.owner.post(
            "/api/v1/workspace/proposals",
            {
                "service_id": svc_id,
                "customer_id": cust_id,
                "title": "Initial Proposal",
                "description": "Draft v1",
                "price_paise": 150000,
                "delivery_days": 5,
            },
            expected=201,
        )["data"]["id"]

        # Edit draft proposal via PATCH just like dashboard/app.js toggleProposalEditor
        edit_res = self.owner.patch(
            f"/api/v1/workspace/proposals/{prop_id}",
            {
                "title": "Revised Audit Proposal",
                "description": "Draft v2 with expanded checklist",
                "price_paise": 200000,
                "delivery_days": 7,
            },
        )["data"]
        self.assertTrue(edit_res["updated"])
        edited = self.owner.get(f"/api/v1/workspace/proposals/{prop_id}")["data"]["item"]
        self.assertEqual(edited["title"], "Revised Audit Proposal")
        self.assertEqual(edited["price_paise"], 200000)

        self.owner.post(f"/api/v1/workspace/proposals/{prop_id}/actions/approve")
        self.owner.post(
            f"/api/v1/workspace/proposals/{prop_id}/actions/send",
            {"submitted_externally": True, "submission_ref": "synthetic-pr7-submission"},
        )
        self.owner.post(f"/api/v1/workspace/proposals/{prop_id}/actions/accept")

        # 2. Order -> Invoice -> Payment (settled, unverified)
        order_id = self.owner.post(
            "/api/v1/workspace/orders",
            {"proposal_id": prop_id},
            expected=201,
        )["data"]["id"]
        inv_id = self.owner.post(
            "/api/v1/workspace/invoices",
            {"order_id": order_id},
            expected=201,
        )["data"]["id"]
        self.owner.post(f"/api/v1/workspace/invoices/{inv_id}/actions/issue")

        pay_id = self.owner.post(
            "/api/v1/workspace/payments",
            {
                "amount_paise": 200000,
                "provider": "manual",
                "provider_ref": "BANK-REF-701",
                "invoice_id": inv_id,
                "order_id": order_id,
            },
            expected=201,
        )["data"]["id"]
        self.owner.post(f"/api/v1/workspace/payments/{pay_id}/actions/received")
        self.owner.post(f"/api/v1/workspace/payments/{pay_id}/actions/settled")
        settled_pay = self.owner.get(f"/api/v1/workspace/payments/{pay_id}")["data"]["item"]
        self.assertEqual(settled_pay["status"], "settled")
        self.assertEqual(settled_pay["verified"], 0)

        # 3. CSV Statement Reconciliation (with tolerance) + Explicit Human Confirm
        rec_csv = self.owner.post(
            "/api/v1/workspace/settlement/reconcile",
            {
                "csv_text": "provider_ref,amount_paise\nBANK-REF-701,199950\n",
                "tolerance_paise": 100,
                "tolerance_bps": 0,
                "allow_fx_adjustment": False,
            },
        )["data"]
        self.assertEqual(rec_csv["matched"], 1)
        self.assertEqual(rec_csv["tolerance_matched"], 1)
        self.assertEqual(rec_csv["match_details"][0]["match_mode"], "tolerance")

        # Still unverified until explicit human confirm
        confirmed = self.owner.post(
            f"/api/v1/workspace/settlement/{pay_id}/confirm",
            {"confirmed": True},
        )["data"]
        self.assertTrue(confirmed["verified"])

        # 4. Log & verify Fee, Refund, Chargeback, FX Difference
        fee_id = self.owner.post(
            "/api/v1/workspace/fees",
            {"amount_paise": 5000, "fee_type": "gateway", "payment_id": pay_id, "note": "2.5% fee"},
            expected=201,
        )["data"]["id"]
        self.owner.post(f"/api/v1/workspace/fees/{fee_id}/actions/verify", {"verified": True})

        refund_id = self.owner.post(
            "/api/v1/workspace/refunds",
            {"payment_id": pay_id, "amount_paise": 10000, "reason": "Partial goodwill refund"},
            expected=201,
        )["data"]["id"]
        self.owner.post(f"/api/v1/workspace/refunds/{refund_id}/actions/verify", {"verified": True})

        cb_id = self.owner.post(
            "/api/v1/workspace/chargebacks",
            {
                "payment_id": pay_id,
                "amount_paise": 20000,
                "fee_paise": 1500,
                "reason": "Dispute test",
                "provider_ref": "CB-701",
            },
            expected=201,
        )["data"]["id"]
        self.owner.post(f"/api/v1/workspace/chargebacks/{cb_id}/actions/resolve", {"outcome": "lost"})
        self.owner.post(f"/api/v1/workspace/chargebacks/{cb_id}/actions/verify", {"verified": True})

        fx_id = self.owner.post(
            "/api/v1/workspace/fx-differences",
            {
                "payment_id": pay_id,
                "source_currency": "USD",
                "source_amount_minor": 2400,
                "expected_inr_paise": 200000,
                "settled_inr_paise": 201000,
                "note": "FX gain",
            },
            expected=201,
        )["data"]["id"]
        self.owner.post(f"/api/v1/workspace/fx-differences/{fx_id}/actions/verify", {"verified": True})

        # 5. Detailed Reconciliation Summary consistency (matches dashboard #reconciliationSummaryRows)
        report = self.owner.get("/api/v1/workspace/reconciliation")["data"]
        self.assertEqual(report["payments"]["settled_verified_paise"], 200000)
        self.assertEqual(report["fees"]["verified_fees_paise"], 5000)
        self.assertEqual(report["refunds"]["verified_refunds_paise"], 10000)
        self.assertEqual(report["refunds"]["partial_refund_payments_count"], 1)
        self.assertEqual(report["chargebacks"]["verified_lost_total_paise"], 21500)
        self.assertEqual(report["fx_differences"]["verified_fx_diff_paise"], 1000)
        self.assertEqual(report["settlement"]["tolerance_matched_count"], 1)
        # 200000 - 5000 - 10000 - 21500 + 1000 = 164500
        self.assertEqual(report["summary"]["settled_verified_proceeds_paise"], 164500)

        # Cross-owner isolation check (AccessDenied maps to 404 not_found)
        other_report = self.other.get("/api/v1/workspace/reconciliation")["data"]
        self.assertEqual(other_report["payments"]["total_count"], 0)
        self.other.post(f"/api/v1/workspace/refunds/{refund_id}/actions/verify", {"verified": True}, expected=404)
        self.other.post(f"/api/v1/workspace/chargebacks/{cb_id}/actions/resolve", {"outcome": "won"}, expected=404)

    def test_agent_dispatch_consent_and_persisted_non_success_api_e2e(self):
        dispatched = self.owner.post(
            "/api/v1/workspace/agents/run",
            {"agent_name": "product_builder", "payload": {"product_id": "api-consent-regression"}},
            expected=201,
        )["data"]["run"]
        self.assertEqual(dispatched["status"], "approval_required")
        self.assertTrue(dispatched["approval_token"])
        self.assertFalse(dispatched["output"]["execution_available"])

        before_consent = self.owner.get("/api/v1/workspace/agents")["data"]["runs"]
        pending = next(run for run in before_consent if run["id"] == dispatched["id"])
        self.assertEqual(pending["status"], "approval_required")

        consented = self.owner.post(
            f"/api/v1/workspace/agents/runs/{dispatched['id']}/approve",
            {"approval_token": dispatched["approval_token"]},
        )["data"]["run"]
        self.assertEqual(consented["status"], "failed")
        self.assertTrue(consented["output"]["approved"])
        self.assertTrue(consented["output"]["approval_recorded"])
        self.assertEqual(consented["output"]["execution_status"], "not_implemented")
        self.assertFalse(consented["output"]["action_performed"])

        after_consent = self.owner.get("/api/v1/workspace/agents")["data"]["runs"]
        persisted = next(run for run in after_consent if run["id"] == dispatched["id"])
        self.assertEqual(persisted["status"], "failed")
        self.assertTrue(persisted["output"]["approval_recorded"])
        self.assertFalse(persisted["output"]["action_performed"])
        self.assertIn("no action was executed", persisted["error_detail"].lower())

    @unittest.skipUnless(
        BROWSER_QA_CHROMIUM.is_file() and shutil.which("node"),
        "Pinned Chromium QA tooling is installed only in the Linux browser-QA job.",
    )
    def test_agent_dispatch_consent_and_persisted_failure_in_rendered_dashboard(self):
        env = os.environ.copy()
        env.update({
            "AI_EARN_DASHBOARD_TEST_URL": f"http://127.0.0.1:{self.port}",
            "AI_EARN_DASHBOARD_SESSION": self.owner.session,
            "AI_EARN_DASHBOARD_CSRF": self.owner.csrf,
        })
        completed = subprocess.run(
            ["node", str(BROWSER_QA_SCRIPT), "--dashboard-agent-approval"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            "Rendered dashboard approval regression failed.\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        marker = "DASHBOARD_AGENT_APPROVAL_RESULT="
        result_lines = [line for line in completed.stdout.splitlines() if line.startswith(marker)]
        self.assertEqual(len(result_lines), 1, f"Browser result was not reported:\n{completed.stdout}")
        browser_result = json.loads(result_lines[0][len(marker):])
        self.assertEqual(browser_result["dispatch_status"], 201)
        self.assertEqual(browser_result["dispatch_run_status"], "approval_required")
        self.assertEqual(browser_result["pending_api_run_status"], "approval_required")
        self.assertEqual(browser_result["pending_dashboard_run_status"], "approval_required")
        self.assertEqual(browser_result["stale_refresh_mutations"], 0)
        self.assertEqual(browser_result["consent_status"], 200)
        self.assertEqual(browser_result["consented_run_status"], "failed")
        self.assertTrue(browser_result["approval_recorded"])
        self.assertFalse(browser_result["action_performed"])

        runs = self.owner.get("/api/v1/workspace/agents")["data"]["runs"]
        persisted = next(run for run in runs if run["id"] == browser_result["run_id"])
        self.assertEqual(persisted["status"], "failed")
        self.assertTrue(persisted["output"]["approval_recorded"])
        self.assertEqual(persisted["output"]["execution_status"], "not_implemented")
        self.assertFalse(persisted["output"]["action_performed"])

    def test_scheduler_controls_and_run_classification_api_to_ui_e2e(self):
        # Initial agents + scheduler state
        agents_initial = self.owner.get("/api/v1/workspace/agents")["data"]
        self.assertIn("scheduler", agents_initial)
        self.assertFalse(agents_initial["scheduler"]["paused"])

        # Pause from dashboard button payload
        paused = self.owner.post(
            "/api/v1/workspace/agents/scheduler/pause",
            {"reason": "paused_from_dashboard"},
        )["data"]["scheduler"]
        self.assertTrue(paused["paused"])
        self.assertEqual(paused["pause_reason"], "paused_from_dashboard")

        # Attempting cycle while paused is rejected
        self.owner.post("/api/v1/workspace/agents/cycle", {}, expected=400)

        # Resume
        resumed = self.owner.post("/api/v1/workspace/agents/scheduler/resume", {})["data"]["scheduler"]
        self.assertFalse(resumed["paused"])

        # Start & Stop background scheduler loop cleanly
        started = self.owner.post(
            "/api/v1/workspace/agents/scheduler/start",
            {"interval_seconds": 300},
        )["data"]["scheduler"]
        self.assertTrue(started["running"])
        stopped = self.owner.post("/api/v1/workspace/agents/scheduler/stop", {})["data"]["scheduler"]
        self.assertFalse(stopped["running"])

        # Trigger a permanent failure (missing opportunity_id for proposal_writer) -> HTTP 400 + recorded failed run
        self.owner.post(
            "/api/v1/workspace/agents/run",
            {"agent_name": "proposal_writer", "payload": {}},
            expected=400,
        )

        # Verify GET /agents includes the failure classification fields used by #orchRunsList
        agents_after = self.owner.get("/api/v1/workspace/agents")["data"]
        matching = [r for r in agents_after["runs"] if r["agent_name"] == "proposal_writer"]
        self.assertEqual(len(matching), 1)
        failed = matching[0]
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["failure_class"], "permanent")
        self.assertFalse(failed["retryable"])

        # Retrying a permanent failure is blocked with 400
        self.owner.post(f"/api/v1/workspace/agents/runs/{failed['id']}/retry", {}, expected=400)

        # Owner isolation on scheduler
        other_agents = self.other.get("/api/v1/workspace/agents")["data"]
        self.assertEqual(len(other_agents["runs"]), 0)
        self.assertFalse(other_agents["scheduler"]["paused"])


if __name__ == "__main__":
    unittest.main()
