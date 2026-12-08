from __future__ import annotations

import http.client
from http.cookies import SimpleCookie
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.opportunities import Opportunities
from ai_earn.opportunity_agent import OpportunityAgent, OpportunityAgentError
from ai_earn.opportunity_intel import OpportunityIntelError, OpportunityIntelService
from ai_earn.customers import Customers
from ai_earn.service_workspace import Proposals, ServiceWorkspaceError
from ai_earn.services import Services
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage, _check_integrity


class PR2OpportunityProposalTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        priv = Path(self._tmp.name) / "private"
        if os.name == "nt":
            from ai_earn.windows_security import create_private_directory
            create_private_directory(priv)
        else:
            priv.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._old_artifacts = os.environ.get("AI_EARN_ARTIFACTS_DIR")
        os.environ["AI_EARN_ARTIFACTS_DIR"] = str(priv / "artifacts")
        self.addCleanup(self._restore_env)

        self.auth_db = priv / "auth.sqlite3"
        self.state_db = priv / "state.sqlite3"
        self.auth = AuthService(AuthStorage(self.auth_db))
        StateStorage(self.state_db, create=True, confirmed=True)
        for ver in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(StateStorage(self.state_db), f"migrate_to_v{ver}")(
                priv / f"before-v{ver}.sqlite3",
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

    def _restore_env(self) -> None:
        if self._old_artifacts is None:
            os.environ.pop("AI_EARN_ARTIFACTS_DIR", None)
        else:
            os.environ["AI_EARN_ARTIFACTS_DIR"] = self._old_artifacts

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _http(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        session: str = "",
        csrf: str = "",
        idem: str = "",
    ) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            headers: dict[str, str] = {"Host": self.host}
            cookies: list[str] = []
            if session:
                cookies.append(f"ai_earn_session={session}")
            if csrf:
                cookies.append(f"ai_earn_csrf={csrf}")
                headers["X-CSRF-Token"] = csrf
                headers["Origin"] = f"http://{self.host}"
            if cookies:
                headers["Cookie"] = "; ".join(cookies)
            if idem:
                headers["Idempotency-Key"] = idem
            raw = None
            if body is not None:
                raw = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=raw, headers=headers)
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            if path == "/api/v1/csrf":
                jar = SimpleCookie()
                for k, v in resp.getheaders():
                    if k.lower() == "set-cookie":
                        jar.load(v)
                if "ai_earn_csrf" in jar:
                    data.setdefault("_cookies", {})["csrf"] = jar["ai_earn_csrf"].value
            if path == "/api/v1/auth/login":
                jar = SimpleCookie()
                for k, v in resp.getheaders():
                    if k.lower() == "set-cookie":
                        jar.load(v)
                if "ai_earn_session" in jar:
                    data.setdefault("_cookies", {})["session"] = jar["ai_earn_session"].value
            return resp.status, data
        finally:
            conn.close()

    def _login(self, username: str, password: str) -> tuple[str, str]:
        st, c = self._http("GET", "/api/v1/csrf")
        self.assertEqual(st, 200)
        csrf = c["_cookies"]["csrf"]
        st, login_res = self._http(
            "POST",
            "/api/v1/auth/login",
            {"username": username, "password": password},
            csrf=csrf,
        )
        self.assertEqual(st, 200)
        return login_res["_cookies"]["session"], csrf

    def test_full_opportunity_to_proposal_approval_and_submission_lifecycle(self) -> None:
        self.assertEqual(LATEST_SCHEMA_VERSION, 33)
        s1, c1 = self._login("owner1", "StrongPass!1234")
        s2, c2 = self._login("owner2", "StrongPass!5678")

        # 1. Manual URL source registration with config.url (matching SPA payload)
        st, src_res = self._http(
            "POST",
            "/api/v1/workspace/intel/sources",
            {
                "source_id": "manual_board",
                "source_name": "Manual Python Leads",
                "adapter_kind": "manual_url",
                "config": {"url": "https://example.com/jobs/python-automation"},
                "categories": ["software_contract"],
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        self.assertEqual(src_res["data"]["source"]["config"]["entries"][0]["source_url"], "https://example.com/jobs/python-automation")

        # 2. Import opportunity via manual URL & verify canonical URL + title deduplication
        st, imp1 = self._http(
            "POST",
            "/api/v1/workspace/intel/import-url",
            {
                "title": "Build SQLite Reconciliation Pipeline",
                "source_url": "https://example.com/jobs/sqlite-pipeline?utm_source=x",
                "budget_paise": 120000,
                "skill_tags": "python, sqlite",
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        opp_id = imp1["data"]["id"]
        self.assertFalse(imp1["data"]["deduplicated"])

        st, imp_dup_url = self._http(
            "POST",
            "/api/v1/workspace/intel/import-url",
            {
                "title": "Different Title Same URL",
                "source_url": "https://example.com/jobs/sqlite-pipeline",
                "budget_paise": 120000,
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertTrue(imp_dup_url["data"]["deduplicated"])
        self.assertEqual(imp_dup_url["data"]["match_reason"], "canonical_url")
        self.assertEqual(imp_dup_url["data"]["id"], opp_id)

        st, imp_dup_title = self._http(
            "POST",
            "/api/v1/workspace/intel/import-url",
            {
                "title": "Build SQLite Reconciliation Pipeline!",
                "source_url": "https://other-board.example/posts/99",
                "budget_paise": 120000,
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertTrue(imp_dup_title["data"]["deduplicated"])
        self.assertEqual(imp_dup_title["data"]["match_reason"], "normalized_title")

        # Cross-source duplicate created directly -> detected & linked
        st, opp2_res = self._http(
            "POST",
            "/api/v1/workspace/opportunities",
            {
                "title": "Build SQLite Reconciliation Pipeline",
                "source_url": "https://mirror.example/sqlite-pipeline",
                "budget_paise": 115000,
                "skill_tags": "python",
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        opp2_id = opp2_res["data"]["id"]

        st, dup_res = self._http("GET", "/api/v1/workspace/intel/duplicates", session=s1)
        self.assertEqual(st, 200)
        self.assertGreaterEqual(dup_res["data"]["total_candidates"], 1)
        st, link_res = self._http(
            "POST",
            "/api/v1/workspace/intel/duplicates/link",
            {
                "opportunity_id": opp2_id,
                "canonical_opportunity_id": opp_id,
                "match_reason": "normalized_title",
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(link_res["data"]["link"]["canonical_opportunity_id"], opp_id)

        # Cross-owner duplicate link blocked
        st, denied_link = self._http(
            "POST",
            "/api/v1/workspace/intel/duplicates/link",
            {
                "opportunity_id": opp2_id,
                "canonical_opportunity_id": opp_id,
            },
            session=s2,
            csrf=c2,
        )
        self.assertEqual(denied_link["error"]["code"], "not_found")
        self.assertEqual(st, 404)

        # 3. Validation -> Evaluation -> Selection
        st, sel_res = self._http(
            "POST",
            f"/api/v1/workspace/opportunities/{opp_id}/actions/select",
            {},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(sel_res["data"]["opportunity"]["status"], "pursuing")
        self.assertTrue(sel_res["data"]["selected_for_proposal"])
        self.assertIsNotNone(sel_res["data"]["radar"])

        # Opportunity whose deadline elapsed after discovery cannot be selected
        st, exp_opp = self._http(
            "POST",
            "/api/v1/workspace/opportunities",
            {
                "title": "Expired Task",
                "source_url": "https://example.com/expired",
                "budget_paise": 50000,
                "deadline_at": int(time.time()) + 300,
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        with self.state.transaction() as conn:
            conn.execute(
                "UPDATE opportunities SET deadline_at=? WHERE id=?",
                (int(time.time()) - 10, exp_opp["data"]["id"]),
            )
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/opportunities/{exp_opp['data']['id']}/actions/select",
            {},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)

        # 4. Research -> Draft Proposal with linkage + duplicate active draft prevention
        st, draft_res = self._http(
            "POST",
            "/api/v1/workspace/opp-agent/draft",
            {"opportunity_id": opp_id},
            session=s1,
            csrf=c1,
            idem="draft-idem-1",
        )
        self.assertEqual(st, 201)
        prop_id = draft_res["data"]["proposal_id"]
        self.assertEqual(draft_res["data"]["proposal"]["opportunity_id"], opp_id)
        self.assertEqual(draft_res["data"]["proposal"]["analysis_id"], draft_res["data"]["analysis"]["id"])
        self.assertEqual(draft_res["data"]["proposal"]["approval_status"], "pending_review")

        # Same Idempotency-Key replays cleanly; different key is blocked as duplicate active proposal
        st, replay_res = self._http(
            "POST",
            "/api/v1/workspace/opp-agent/draft",
            {"opportunity_id": opp_id},
            session=s1,
            csrf=c1,
            idem="draft-idem-1",
        )
        self.assertEqual(st, 201)
        self.assertEqual(replay_res["data"]["proposal_id"], prop_id)

        st, dup_draft_err = self._http(
            "POST",
            "/api/v1/workspace/opp-agent/draft",
            {"opportunity_id": opp_id},
            session=s1,
            csrf=c1,
            idem="draft-idem-2",
        )
        self.assertEqual(st, 400)
        self.assertIn("active proposal", dup_draft_err["error"]["message"])

        # Filter proposals by opportunity_id
        st, filtered = self._http(
            "GET",
            f"/api/v1/workspace/proposals?opportunity_id={opp_id}",
            session=s1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(len(filtered["data"]["items"]), 1)
        self.assertEqual(filtered["data"]["items"][0]["id"], prop_id)

        # 5. Human Approval Gate + Change Request + Edit Invalidation + Send
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/send",
            {"submitted_externally": True},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)

        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/request_changes",
            {"note": "Add milestone breakdown"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/send",
            {"submitted_externally": True},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)

        # Cross-owner approve denied
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/approve",
            {},
            session=s2,
            csrf=c2,
        )
        self.assertEqual(st, 404)

        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/approve",
            {"note": "Initial review"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        # Editing after approval invalidates approval back to pending_review
        st, _ = self._http(
            "PATCH",
            f"/api/v1/workspace/proposals/{prop_id}",
            {"description": "Updated milestone-backed proposal scope.", "price_paise": 125000},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        st, get_after_patch = self._http("GET", f"/api/v1/workspace/proposals/{prop_id}", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(get_after_patch["data"]["item"]["approval_status"], "pending_review")

        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/send",
            {"submitted_externally": True},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)

        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/approve",
            {"note": "Final approval"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/send",
            {
                "submitted_externally": True,
                "channel": "github_comment",
                "submission_ref": "issue-42-comment-9",
                "submission_url": "https://github.com/org/repo/issues/42#issuecomment-9",
                "notes": "Submitted with milestone schedule",
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        # 6. Submission tracking updates
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/track_submission",
            {
                "submission_status": "acknowledged",
                "submission_notes": "Client confirmed review window",
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/track_submission",
            {"submission_status": "won"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        # Cross-owner track_submission rejected
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/track_submission",
            {"submission_status": "lost"},
            session=s2,
            csrf=c2,
        )
        self.assertEqual(st, 404)

        # Verify persisted fields across fresh state store instance
        reopened_state = StateStorage(self.state_db)
        reopened_props = Proposals(self.auth, reopened_state)
        tok1 = self.auth.login("owner1", "StrongPass!1234")
        persisted = reopened_props.get(tok1, prop_id)
        self.assertEqual(persisted["status"], "sent")
        self.assertEqual(persisted["approval_status"], "approved")
        self.assertEqual(persisted["submission_status"], "won")
        self.assertEqual(persisted["submission_channel"], "github_comment")
        self.assertEqual(persisted["submission_ref"], "issue-42-comment-9")
        self.assertEqual(persisted["opportunity_id"], opp_id)

        # Verify audit trail includes full lifecycle events
        st, audit_res = self._http("GET", "/api/v1/workspace/audit?limit=100", session=s1)
        self.assertEqual(st, 200)
        events = {item["event"] for item in audit_res["data"]["items"]}
        for expected_event in (
            "opportunity_duplicate_linked",
            "opportunity_proposal_drafted",
            "proposal_changes_requested",
            "proposal_updated",
            "proposal_approved",
            "proposal_sent",
            "proposal_submission_tracked",
        ):
            self.assertIn(expected_event, events)

    def test_domain_audit_balance_and_frontend_wiring(self) -> None:
        tok = self.auth.login("owner1", "StrongPass!1234")
        svc = Services(self.auth, self.state)
        cust = Customers(self.auth, self.state)
        opps = Opportunities(self.auth, self.state)
        props = Proposals(self.auth, self.state)
        intel = OpportunityIntelService(self.auth, self.state)
        agent = OpportunityAgent(self.auth, self.state)

        sid = svc.create(tok, "API Integration", "Build API", "Code + Tests", 80000, 2, operation_key="dom_svc")
        cid = cust.create(tok, "Acme", "acme@example.com", "direct", operation_key="dom_cust")
        oid = opps.create(tok, "Automate CRM Sync", "https://example.com/crm-sync", 90000, operation_key="dom_opp")

        # Selection succeeds; dismissed opportunity selection fails
        sel = intel.select_for_proposal(tok, oid, operation_key="dom_sel")
        self.assertEqual(sel["opportunity"]["status"], "pursuing")

        dismissed_oid = opps.create(tok, "Bad Fit", "https://example.com/bad", 1000, operation_key="dom_opp_bad")
        opps.dismissed(tok, dismissed_oid, operation_key="dom_dismiss")
        with self.assertRaises(OpportunityIntelError):
            intel.select_for_proposal(tok, dismissed_oid, operation_key="dom_sel_bad")

        # Cannot track submission on unsent draft
        draft = agent.prepare_application_draft(tok, oid, service_id=sid, customer_id=cid, operation_key="dom_draft")
        pid = draft["proposal_id"]
        with self.assertRaises(ServiceWorkspaceError):
            props.track_submission(tok, pid, operation_key="dom_track_early", submission_status="submitted")

        # Cannot create duplicate active draft without allow_multiple=True
        with self.assertRaises(OpportunityAgentError):
            agent.prepare_application_draft(tok, oid, service_id=sid, customer_id=cid, operation_key="dom_draft_2")

        # Approve, send, track
        props.approve(tok, pid, operation_key="dom_app", note="LGTM")
        props.send(tok, pid, operation_key="dom_send", channel="email", submission_ref="msg-1")
        props.track_submission(tok, pid, operation_key="dom_track", submission_status="won")

        # State integrity & audit/operation balance must remain clean
        with self.state.transaction() as conn:
            _check_integrity(conn)

        # Dashboard HTML & JS wire PR 2 controls cleanly
        repo_root = Path(__file__).resolve().parents[1]
        app_html = (repo_root / "dashboard" / "app.html").read_text(encoding="utf-8")
        app_js = (repo_root / "dashboard" / "app.js").read_text(encoding="utf-8")
        self.assertIn("checkDuplicatesBtn", app_html)
        self.assertIn("oppDuplicatesOutput", app_html)
        self.assertIn("toggleProposalEditor", app_js)
        self.assertIn("toggleProposalSubmissionTracker", app_js)
        self.assertIn("data-opp-select", app_js)
        self.assertIn("/actions/track_submission", app_js)
        self.assertIn("/intel/duplicates", app_js)
