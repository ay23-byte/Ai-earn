"""PR 1 integration boundary tests: proposal editing, audit trail, settlement diagnostics, refunds/fees API, and body limits."""

from __future__ import annotations

import http.client
from http.cookies import SimpleCookie
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage


class PR1IntegrationBoundaryTests(unittest.TestCase):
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

        auth_db = priv / "auth.sqlite3"
        state_db = priv / "state.sqlite3"
        self.auth = AuthService(AuthStorage(auth_db))
        StateStorage(state_db, create=True, confirmed=True)
        for ver in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(StateStorage(state_db), f"migrate_to_v{ver}")(
                priv / f"before-v{ver}.sqlite3",
                confirmed=True,
            )
        self.state = StateStorage(state_db)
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
    ) -> tuple[int, dict]:
        # This integration test exercises the full local application stack on
        # Windows CI, where the server can be slow under the full suite. Keep a
        # finite bound, but avoid a false failure under runner load. Every local
        # HTTP client in the suite uses the same bound; it only catches hangs.
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=60)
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

    def _login_http(self, username: str, password: str) -> tuple[str, str]:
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
        return login_res["_cookies"]["session"], csrf

    def test_draft_proposal_patch_and_opportunity_audit_trail(self) -> None:
        s1, c1 = self._login_http("owner1", "StrongPass!1234")
        s2, c2 = self._login_http("owner2", "StrongPass!5678")

        st, opp1 = self._http(
            "POST",
            "/api/v1/workspace/opportunities",
            {"title": "Python API Integration Audit", "source_url": "https://example.org/job/1", "budget_paise": 75000},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        opp1_id = opp1["data"]["id"]

        st, opp2 = self._http(
            "POST",
            "/api/v1/workspace/opportunities",
            {"title": "Second Opportunity", "source_url": "https://example.org/job/2", "budget_paise": 50000},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        opp2_id = opp2["data"]["id"]

        st, draft_res = self._http(
            "POST",
            "/api/v1/workspace/opp-agent/draft",
            {"opportunity_id": opp1_id},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        prop_id = draft_res["data"]["proposal_id"]
        self.assertEqual(draft_res["data"]["status"], "draft")
        self.assertTrue(draft_res["data"]["requires_human_approval"])

        # Filter opp-agent analyses by opportunity_id
        st, _ = self._http(
            "POST",
            "/api/v1/workspace/opp-agent/analyze",
            {"opportunity_id": opp2_id},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        st, filtered = self._http(
            "GET",
            f"/api/v1/workspace/opp-agent/analyses?opportunity_id={opp1_id}",
            session=s1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(len(filtered["data"]["items"]), 1)
        self.assertEqual(filtered["data"]["items"][0]["opportunity_id"], opp1_id)

        # Edit draft proposal via PATCH before sending
        st, upd = self._http(
            "PATCH",
            f"/api/v1/workspace/proposals/{prop_id}",
            {
                "title": "Edited Proposal: Python API Audit",
                "description": "Updated scoped deliverables and acceptance checklist.",
                "price_paise": 82000,
                "delivery_days": 5,
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertTrue(upd["data"]["updated"])

        st, fetched = self._http("GET", f"/api/v1/workspace/proposals/{prop_id}", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(fetched["data"]["item"]["title"], "Edited Proposal: Python API Audit")
        self.assertEqual(fetched["data"]["item"]["price_paise"], 82000)
        self.assertEqual(fetched["data"]["item"]["delivery_days"], 5)

        # Cross-owner PATCH fails with 404
        st, denied = self._http(
            "PATCH",
            f"/api/v1/workspace/proposals/{prop_id}",
            {"title": "Hijacked"},
            session=s2,
            csrf=c2,
        )
        self.assertEqual(st, 404)

        # Unapproved AI proposal draft cannot be sent before human approval
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/send",
            {"submitted_externally": True},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)

        # Approve, then record a manually submitted proposal and verify post-send editing is blocked
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/approve",
            {"note": "Reviewed edited scope and price"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        st, sent = self._http(
            "POST",
            f"/api/v1/workspace/proposals/{prop_id}/actions/send",
            {"submitted_externally": True},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        st, blocked = self._http(
            "PATCH",
            f"/api/v1/workspace/proposals/{prop_id}",
            {"price_paise": 90000},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)

        # Audit log includes opportunity_analyzed, opportunity_proposal_drafted, proposal_updated
        st, audit_res = self._http("GET", "/api/v1/workspace/audit?limit=50", session=s1)
        self.assertEqual(st, 200)
        events = {item["event"] for item in audit_res["data"]["items"]}
        self.assertIn("opportunity_analyzed", events)
        self.assertIn("opportunity_proposal_drafted", events)
        self.assertIn("proposal_updated", events)

    def test_settlement_diagnostics_large_csv_and_refunds_fees_api(self) -> None:
        s1, c1 = self._login_http("owner1", "StrongPass!1234")
        s2, c2 = self._login_http("owner2", "StrongPass!5678")

        # Create two duplicate-ref settled payments + one settled unique-ref + one non-settled payment
        def mk_pay(amount: int, ref: str, settle: bool = True) -> str:
            st, res = self._http(
                "POST",
                "/api/v1/workspace/payments",
                {"amount_paise": amount, "provider": "manual", "provider_ref": ref},
                session=s1,
                csrf=c1,
            )
            self.assertEqual(st, 201)
            pid = res["data"]["id"]
            if settle:
                st, _ = self._http("POST", f"/api/v1/workspace/payments/{pid}/actions/received", {}, session=s1, csrf=c1)
                self.assertEqual(st, 200)
                st, _ = self._http("POST", f"/api/v1/workspace/payments/{pid}/actions/settled", {}, session=s1, csrf=c1)
                self.assertEqual(st, 200)
            return pid

        p_ok = mk_pay(10000, "REF-OK-1", settle=True)
        mk_pay(5000, "REF-DUP-DB", settle=True)
        mk_pay(5000, "REF-DUP-DB", settle=True)
        p_pending = mk_pay(7500, "REF-PENDING-1", settle=False)

        # CSV includes: valid match, CSV duplicate, DB duplicate, amount mismatch, pending status, unknown ref
        csv_lines = [
            "provider_ref,amount_paise",
            "REF-OK-1,10000",
            "REF-OK-1,10000",
            "REF-DUP-DB,5000",
            "REF-PENDING-1,7500",
            "REF-UNKNOWN,1200",
        ]
        # Also create an amount mismatch payment
        mk_pay(9000, "REF-MISMATCH", settle=True)
        csv_lines.append("REF-MISMATCH,8500")
        # Pad with harmless unmatched rows >16 KB to verify MAX_IMPORT_BODY works on /settlement/reconcile
        for i in range(1200):
            csv_lines.append(f"REF-PAD-{i:04d},100")
        csv_payload = "\n".join(csv_lines)
        self.assertGreater(len(csv_payload.encode("utf-8")), 16 * 1024)

        st, rec_res = self._http(
            "POST",
            "/api/v1/workspace/settlement/reconcile",
            {"csv_text": csv_payload},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        rdata = rec_res["data"]
        self.assertEqual(rdata["matched"], 1)
        self.assertFalse(rdata["replayed"])
        self.assertEqual(len(rdata["duplicates"]), 2)
        dup_sources = {d["source"] for d in rdata["duplicates"]}
        self.assertEqual(dup_sources, {"csv", "database"})
        self.assertEqual(len(rdata["mismatches"]), 2)
        mismatch_reasons = {m["reason"] for m in rdata["mismatches"]}
        self.assertEqual(mismatch_reasons, {"status_not_settled", "amount_mismatch"})
        self.assertIn("REF-UNKNOWN", rdata["unmatched_refs"])

        # Standard routes still enforce 16 KB body limit
        oversized = {"title": "X" * 20000, "source_url": "https://example.org/oversized"}
        st, _ = self._http("POST", "/api/v1/workspace/opportunities", oversized, session=s1, csrf=c1)
        self.assertEqual(st, 400)

        # Confirm settlement for p_ok, then record partial refund & fee via HTTP API
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/settlement/{p_ok}/confirm",
            {"confirmed": True},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        st, fee_res = self._http(
            "POST",
            "/api/v1/workspace/fees",
            {"amount_paise": 500, "fee_type": "gateway", "note": "Gateway fee", "payment_id": p_ok, "verified": 0},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        fee_id = fee_res["data"]["id"]

        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/fees/{fee_id}/actions/verify",
            {"verified": 1},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        st, ref_res = self._http(
            "POST",
            "/api/v1/workspace/refunds",
            {"payment_id": p_ok, "amount_paise": 2000, "reason": "Partial adjustment", "verified": 1},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        refund_id = ref_res["data"]["id"]

        # Verify GET lists and owner isolation
        st, fee_list = self._http("GET", "/api/v1/workspace/fees", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(len(fee_list["data"]["items"]), 1)
        st, ref_list = self._http("GET", "/api/v1/workspace/refunds", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(len(ref_list["data"]["items"]), 1)
        st, _ = self._http("GET", f"/api/v1/workspace/refunds/{refund_id}", session=s2)
        self.assertEqual(st, 404)
        st, _ = self._http("GET", f"/api/v1/workspace/fees/{fee_id}", session=s2)
        self.assertEqual(st, 404)

        # Detailed reconciliation reflects verified payment (10000), verified fee (500), verified refund (2000),
        # and duplicate_provider_refs discrepancy
        st, report = self._http("GET", "/api/v1/workspace/reconciliation", session=s1)
        self.assertEqual(st, 200)
        rep = report["data"]
        self.assertEqual(rep["payments"]["settled_verified_paise"], 10000)
        self.assertEqual(rep["fees"]["payment_processing_fees_paise"], 500)
        self.assertEqual(rep["refunds"]["verified_refunds_paise"], 2000)
        self.assertEqual(rep["summary"]["settled_verified_proceeds_paise"], 7500)
        self.assertTrue(any(d["field"] == "duplicate_provider_refs" for d in rep["discrepancies"]))
        # Pending payment p_pending must never count toward settled_verified_paise
        self.assertEqual(p_pending and rep["payments"]["pending_count"], 1)


if __name__ == "__main__":
    unittest.main()
