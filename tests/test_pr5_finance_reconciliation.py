"""PR 5 tests: partial refunds, chargebacks, FX difference tracking, tolerance-aware CSV matching, and v33 migration."""

from __future__ import annotations

import http.client
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest

from ai_earn.auth import AccessDenied, AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.finance import (
    ChargebackRecords,
    FinanceError,
    FinancialReports,
    FxDifferences,
    PaymentRecords,
    RefundRecords,
)
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.reporting_reconciliation import ReportingReconciliation
from ai_earn.settlement_reconciliation import SettlementError, SettlementReconciliation
from ai_earn.state_storage import (
    LATEST_SCHEMA_VERSION,
    StateStorage,
    _check_integrity,
    _validate_schema,
)


class PR5FinanceReconciliationTests(unittest.TestCase):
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
        conn = http.client.HTTPConnection(self.host, timeout=10)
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

    def test_v33_migration_and_integrity(self) -> None:
        self.assertEqual(LATEST_SCHEMA_VERSION, 36)
        sub = self.priv / "v32_test"
        if os.name == "nt":
            from ai_earn.windows_security import create_private_directory

            create_private_directory(sub)
        else:
            sub.mkdir(mode=0o700, parents=True, exist_ok=True)
        db32 = sub / "state.sqlite3"
        StateStorage(db32, create=True, confirmed=True)
        for ver in range(2, 33):
            getattr(StateStorage(db32), f"migrate_to_v{ver}")(
                sub / f"before-v{ver}.sqlite3", confirmed=True
            )
        with StateStorage(db32).transaction() as conn:
            self.assertEqual(_validate_schema(conn), 32)
        StateStorage(db32).migrate_to_v33(sub / "before-v33.sqlite3", confirmed=True)
        with StateStorage(db32).transaction() as conn:
            self.assertEqual(_validate_schema(conn), 33)
            _check_integrity(conn)

    def test_cumulative_partial_refunds_and_verification_e2e(self) -> None:
        s1, c1 = self._login("owner1", "StrongPass!1234")
        s2, c2 = self._login("owner2", "StrongPass!5678")

        st, pay = self._http(
            "POST",
            "/api/v1/workspace/payments",
            {"amount_paise": 100_000, "provider": "manual", "provider_ref": "PR5-PAY-001"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        pid = pay["data"]["id"]
        st, _ = self._http(
            "POST", f"/api/v1/workspace/payments/{pid}/actions/received", {}, session=s1, csrf=c1
        )
        self.assertEqual(st, 200)
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/payments/{pid}/actions/settled",
            {"verified": 1},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        # Initial refund summary: none
        st, summ0 = self._http("GET", f"/api/v1/workspace/payments/{pid}/refund-summary", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(summ0["data"]["refund_kind"], "none")
        self.assertEqual(summ0["data"]["remaining_paise"], 100_000)

        # First partial refund: 30,000 paise
        st, r1 = self._http(
            "POST",
            "/api/v1/workspace/refunds",
            {"payment_id": pid, "amount_paise": 30_000, "reason": "Partial scope reduction"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        r1_id = r1["data"]["id"]

        st, summ1 = self._http("GET", f"/api/v1/workspace/payments/{pid}/refund-summary", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(summ1["data"]["refund_kind"], "partial")
        self.assertEqual(summ1["data"]["refunded_paise"], 30_000)
        self.assertEqual(summ1["data"]["remaining_paise"], 70_000)

        # Over-limit partial refund (70,001 > 70,000 remaining) must fail
        st, err = self._http(
            "POST",
            "/api/v1/workspace/refunds",
            {"payment_id": pid, "amount_paise": 70_001, "reason": "Exceeds remaining"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)
        self.assertIn("Cumulative refund amount exceeds", err["error"]["message"])

        # Second partial refund up to exact full cap (70,000)
        st, r2 = self._http(
            "POST",
            "/api/v1/workspace/refunds",
            {"payment_id": pid, "amount_paise": 70_000, "reason": "Final settlement refund"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        r2_id = r2["data"]["id"]

        # Verify first partial refund via HTTP action
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/refunds/{r1_id}/actions/verify",
            {"verified": 1},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        # Owner2 cannot verify owner1's refund
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/refunds/{r2_id}/actions/verify",
            {"verified": 1},
            session=s2,
            csrf=c2,
        )
        self.assertEqual(st, 404)

        st, summ2 = self._http("GET", f"/api/v1/workspace/payments/{pid}/refund-summary", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(summ2["data"]["refund_kind"], "full")
        self.assertEqual(summ2["data"]["refunded_paise"], 100_000)
        self.assertEqual(summ2["data"]["refunded_verified_paise"], 30_000)
        self.assertEqual(summ2["data"]["remaining_paise"], 0)

        # Reconciliation reflects verified vs unverified refunds and full_refund_payments_count
        st, rec = self._http("GET", "/api/v1/workspace/reconciliation", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(rec["data"]["refunds"]["total_refunds_paise"], 100_000)
        self.assertEqual(rec["data"]["refunds"]["verified_refunds_paise"], 30_000)
        self.assertEqual(rec["data"]["refunds"]["full_refund_payments_count"], 1)
        self.assertEqual(rec["data"]["summary"]["settled_verified_proceeds_paise"], 70_000)

    def test_chargebacks_and_fx_differences_lifecycle_and_reporting(self) -> None:
        s1, c1 = self._login("owner1", "StrongPass!1234")
        s2, c2 = self._login("owner2", "StrongPass!5678")

        # Create & settle verified payment of 200,000 paise
        st, pay = self._http(
            "POST",
            "/api/v1/workspace/payments",
            {"amount_paise": 200_000, "provider": "manual", "provider_ref": "PR5-CB-001"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        pid = pay["data"]["id"]
        self._http("POST", f"/api/v1/workspace/payments/{pid}/actions/received", {}, session=s1, csrf=c1)
        self._http(
            "POST",
            f"/api/v1/workspace/payments/{pid}/actions/settled",
            {"verified": 1},
            session=s1,
            csrf=c1,
        )

        # Create chargeback #1 (50,000 + 1,500 dispute fee) -> resolve WON -> does not reduce realized profit
        st, cb1 = self._http(
            "POST",
            "/api/v1/workspace/chargebacks",
            {
                "payment_id": pid,
                "amount_paise": 50_000,
                "fee_paise": 1_500,
                "reason": "Customer recognized charge after evidence",
                "provider_ref": "CB-WON-1",
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        cb1_id = cb1["data"]["id"]

        # Open chargeback triggers warning in reconciliation
        st, rec_open = self._http("GET", "/api/v1/workspace/reconciliation", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(rec_open["data"]["chargebacks"]["open_count"], 1)
        self.assertTrue(any("open chargeback" in w for w in rec_open["data"]["warnings"]))

        # Owner2 isolation check
        st, _ = self._http("GET", f"/api/v1/workspace/chargebacks/{cb1_id}", session=s2)
        self.assertEqual(st, 404)

        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/chargebacks/{cb1_id}/actions/resolve",
            {"outcome": "won", "verified": 1},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        # Create chargeback #2 (40,000 + 1,000 fee) -> resolve LOST -> verify
        st, cb2 = self._http(
            "POST",
            "/api/v1/workspace/chargebacks",
            {
                "payment_id": pid,
                "amount_paise": 40_000,
                "fee_paise": 1_000,
                "reason": "Service dispute",
                "provider_ref": "CB-LOST-1",
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        cb2_id = cb2["data"]["id"]
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/chargebacks/{cb2_id}/actions/resolve",
            {"outcome": "lost"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/chargebacks/{cb2_id}/actions/verify",
            {"verified": 1},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        # Record verified FX gain of +5,000 paise (expected 200,000 -> settled 205,000)
        st, fx = self._http(
            "POST",
            "/api/v1/workspace/fx-differences",
            {
                "payment_id": pid,
                "source_currency": "USD",
                "source_amount_minor": 2400,
                "expected_inr_paise": 200_000,
                "settled_inr_paise": 205_000,
                "note": "USD/INR bank conversion gain",
                "verified": 0,
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        fx_id = fx["data"]["id"]
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/fx-differences/{fx_id}/actions/verify",
            {"verified": 1},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        # Check eleven-concepts and detailed reconciliation:
        # 200,000 settled - 41,000 lost chargeback (40,000 + 1,000) + 5,000 FX gain = 164,000
        st, concepts = self._http("GET", "/api/v1/workspace/finance/eleven-concepts", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(concepts["data"]["chargebacks_lost_verified"]["total_paise"], 41_000)
        self.assertEqual(concepts["data"]["fx_differences_verified"]["net_fx_diff_paise"], 5_000)
        self.assertEqual(concepts["data"]["net_realized_verified"]["amount_paise"], 164_000)

        st, rec = self._http("GET", "/api/v1/workspace/reconciliation", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(rec["data"]["chargebacks"]["won_count"], 1)
        self.assertEqual(rec["data"]["chargebacks"]["lost_count"], 1)
        self.assertEqual(rec["data"]["chargebacks"]["verified_lost_total_paise"], 41_000)
        self.assertEqual(rec["data"]["fx_differences"]["gain_paise"], 5_000)
        self.assertEqual(rec["data"]["summary"]["settled_verified_proceeds_paise"], 164_000)
        self.assertEqual(rec["data"]["summary"]["realized_profit_paise"], 164_000)

    def test_tolerance_and_fx_csv_reconciliation_preserves_human_confirmation(self) -> None:
        s1, c1 = self._login("owner1", "StrongPass!1234")
        token1 = self.auth.login("owner1", "StrongPass!1234")

        # Create two settled, unverified payments
        st, p_tol = self._http(
            "POST",
            "/api/v1/workspace/payments",
            {"amount_paise": 100_000, "provider": "manual", "provider_ref": "BANK-TOL-1"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        pid_tol = p_tol["data"]["id"]
        self._http("POST", f"/api/v1/workspace/payments/{pid_tol}/actions/received", {}, session=s1, csrf=c1)
        self._http("POST", f"/api/v1/workspace/payments/{pid_tol}/actions/settled", {}, session=s1, csrf=c1)

        st, p_fx = self._http(
            "POST",
            "/api/v1/workspace/payments",
            {"amount_paise": 500_000, "provider": "manual", "provider_ref": "BANK-FX-1"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        pid_fx = p_fx["data"]["id"]
        self._http("POST", f"/api/v1/workspace/payments/{pid_fx}/actions/received", {}, session=s1, csrf=c1)
        self._http("POST", f"/api/v1/workspace/payments/{pid_fx}/actions/settled", {}, session=s1, csrf=c1)

        # 1. Strict exact mode rejects 250-paise bank deduction
        csv_tol = "provider_ref,amount_paise\nBANK-TOL-1,99750\n"
        st, strict_res = self._http(
            "POST",
            "/api/v1/workspace/settlement/reconcile",
            {"csv_text": csv_tol},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(strict_res["data"]["matched"], 0)
        self.assertEqual(strict_res["data"]["unmatched"], 1)
        self.assertEqual(strict_res["data"]["mismatches"][0]["variance_paise"], -250)

        # 2. Tolerance mode (tolerance_paise=300) matches BANK-TOL-1 but does NOT verify
        st, tol_res = self._http(
            "POST",
            "/api/v1/workspace/settlement/reconcile",
            {"csv_text": csv_tol, "tolerance_paise": 300},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(tol_res["data"]["matched"], 1)
        self.assertEqual(tol_res["data"]["tolerance_matched"], 1)
        self.assertEqual(tol_res["data"]["match_details"][0]["match_mode"], "tolerance")
        self.assertEqual(tol_res["data"]["match_details"][0]["variance_paise"], -250)

        # Payment remains unverified until explicit human confirmation!
        pay_row = PaymentRecords(self.auth, self.state).get(token1, pid_tol)
        self.assertEqual(pay_row["verified"], 0)

        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/settlement/{pid_tol}/confirm",
            {"confirmed": True},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(PaymentRecords(self.auth, self.state).get(token1, pid_tol)["verified"], 1)

        # Evidence includes reconciliation_detail
        st, ev = self._http("GET", f"/api/v1/workspace/settlement/{pid_tol}/evidence", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(ev["data"]["evidence"]["confirmed"], 1)
        self.assertEqual(ev["data"]["evidence"]["reconciliation_detail"]["match_mode"], "tolerance")
        self.assertEqual(ev["data"]["evidence"]["reconciliation_detail"]["variance_paise"], -250)

        # 3. Foreign-currency CSV row requires allow_fx_adjustment=True
        csv_fx = (
            "provider_ref,amount_paise,source_currency,source_amount_minor,note\n"
            "BANK-FX-1,504000,USD,6000,Wire FX rate delta\n"
        )
        st, fx_denied = self._http(
            "POST",
            "/api/v1/workspace/settlement/reconcile",
            {"csv_text": csv_fx, "tolerance_bps": 100, "allow_fx_adjustment": False},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(fx_denied["data"]["matched"], 0)
        self.assertEqual(fx_denied["data"]["mismatches"][0]["reason"], "fx_adjustment_not_enabled")

        st, fx_ok = self._http(
            "POST",
            "/api/v1/workspace/settlement/reconcile",
            {"csv_text": csv_fx, "tolerance_bps": 100, "allow_fx_adjustment": True},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(fx_ok["data"]["matched"], 1)
        self.assertEqual(fx_ok["data"]["fx_adjusted_count"], 1)
        self.assertEqual(fx_ok["data"]["match_details"][0]["match_mode"], "fx_adjusted")

        # Auto-recorded FX difference maintains state_audit / state_operations parity
        fx_rows = FxDifferences(self.auth, self.state).list(token1, payment_id=pid_fx)
        self.assertEqual(len(fx_rows), 1)
        self.assertEqual(fx_rows[0]["fx_diff_paise"], 4_000)
        self.assertEqual(fx_rows[0]["verified"], 0)

        # Detailed reconciliation reports tolerance_matched_count, fx_adjusted_count, and total_variance_paise
        st, rec = self._http("GET", "/api/v1/workspace/reconciliation", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(rec["data"]["settlement"]["tolerance_matched_count"], 1)
        self.assertEqual(rec["data"]["settlement"]["fx_adjusted_count"], 1)
        self.assertEqual(rec["data"]["settlement"]["total_variance_paise"], 3_750)
        self.assertTrue(any("net variance" in w for w in rec["data"]["warnings"]))

    def test_domain_validation_guards(self) -> None:
        token1 = self.auth.login("owner1", "StrongPass!1234")
        token2 = self.auth.login("owner2", "StrongPass!5678")
        pay = PaymentRecords(self.auth, self.state)
        cb = ChargebackRecords(self.auth, self.state)
        fx = FxDifferences(self.auth, self.state)
        ref = RefundRecords(self.auth, self.state)
        stl = SettlementReconciliation(self.auth, self.state)

        pid_init = pay.create(token1, 50_000, provider="manual", provider_ref="INIT-1", operation_key="p_init_1")
        with self.assertRaises(FinanceError):
            cb.create(token1, pid_init, 10_000, operation_key="cb_init_err")

        pay.mark_received(token1, pid_init, operation_key="p_recv_1")
        pay.mark_settled(token1, pid_init, operation_key="p_set_1")

        # Cumulative chargebacks exceeding payment amount rejected
        cb.create(token1, pid_init, 30_000, operation_key="cb_ok_1")
        with self.assertRaises(FinanceError):
            cb.create(token1, pid_init, 25_000, operation_key="cb_over_1")

        # Cross-owner access rejected
        with self.assertRaises(AccessDenied):
            fx.record(token2, pid_init, "USD", 100, 8000, 8100, operation_key="fx_cross")
        with self.assertRaises(AccessDenied):
            ref.summary_for_payment(token2, pid_init)

        # Invalid tolerance rejected
        with self.assertRaises(SettlementError):
            stl.reconcile_statement(
                token1,
                "provider_ref,amount_paise\nINIT-1,50000\n",
                operation_key="stl_bad_tol",
                tolerance_paise=-1,
            )

        # Reports work consistently
        reports = FinancialReports(self.auth, self.state)
        monthly = reports.monthly_summary(token1, 2026, 11)
        self.assertIn("chargebacks_lost_verified", monthly)
        self.assertIn("fx_differences_verified", monthly)
        cf = reports.cash_flow(token1, 0, 2_000_000_000)
        self.assertIn("outflow_chargebacks_lost_verified", cf)
        self.assertIn("fx_differences_verified", cf)
        recon = ReportingReconciliation(self.auth, self.state).detailed_reconciliation(token1)
        self.assertIn("chargebacks", recon)
        self.assertIn("fx_differences", recon)


if __name__ == "__main__":
    unittest.main()
