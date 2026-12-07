"""PR #120 tests: PostgreSQL Decimal/JSON safety, Origin/port normalization, and Dashboard UX."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import uuid

from ai_earn.analytics import Analytics
from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.cloud_api import (
    CloudSecurityConfig,
    create_cloud_app,
    load_cloud_security_config,
)
from ai_earn.cloud_api.security import PilotAccessConfig
from ai_earn.customers import Customers
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.finance import (
    ChargebackRecords,
    ExpenseRecords,
    FeeRecords,
    FinancialReports,
    PaymentRecords,
    RefundRecords,
)
from ai_earn.invoices import Invoices
from ai_earn.json_utils import exact_int, safe_json_dumps, to_json_safe
from ai_earn.local_server import EarnOSHandler
from ai_earn.order_drafts import OrderDrafts
from ai_earn.reporting_reconciliation import ReportingReconciliation
from ai_earn.revenue_analytics import RevenueAnalytics, _avg_amount
from ai_earn.service_workspace import Proposals
from ai_earn.services import Services
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage import InMemoryArtifactStore

try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient

    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False


class _DecimalWrappingCursor:
    """Wrap SQLite cursor results so numeric aggregates mimic psycopg Decimal outputs."""

    def __init__(self, cursor, *, coerce_numeric: bool = True) -> None:
        self._cursor = cursor
        self._coerce_numeric = coerce_numeric

    def _wrap_val(self, v):
        if self._coerce_numeric and isinstance(v, (int, float)) and not isinstance(v, bool):
            return Decimal(str(v))
        return v

    def _wrap_row(self, row):
        if row is None:
            return None
        if isinstance(row, tuple):
            return tuple(self._wrap_val(v) for v in row)
        try:
            keys = list(row.keys())
        except Exception:
            return tuple(self._wrap_val(v) for v in row)
        return _DecimalRow({k: self._wrap_val(row[k]) for k in keys}, keys)

    def fetchone(self):
        return self._wrap_row(self._cursor.fetchone())

    def fetchall(self):
        return [self._wrap_row(r) for r in self._cursor.fetchall()]

    def __getattr__(self, name: str):
        return getattr(self._cursor, name)


class _DecimalRow:
    """Row supporting both integer indexing and column-name lookup like HybridRow."""

    def __init__(self, mapping: dict[str, object], keys: list[str]) -> None:
        self._mapping = mapping
        self._keys = keys
        self._tuple = tuple(mapping[k] for k in keys)

    def __getitem__(self, item):
        if isinstance(item, (int, slice)):
            return self._tuple[item]
        return self._mapping[item]

    def __iter__(self):
        return iter(self._tuple)

    def __len__(self) -> int:
        return len(self._tuple)

    def keys(self):
        return list(self._keys)


class _DecimalConnProxy:
    def __init__(self, conn) -> None:
        self._conn = conn

    def execute(self, sql: str, params=()):
        cur = self._conn.execute(sql, params)
        upper = sql.upper()
        should_coerce = any(fn in upper for fn in ("SUM(", "AVG(", "TOTAL("))
        return _DecimalWrappingCursor(cur, coerce_numeric=should_coerce)

    def __getattr__(self, name: str):
        return getattr(self._conn, name)


class _DecimalPostgresSimStorage:
    """Simulates psycopg returning Decimal for SQL SUM()/AVG() aggregates."""

    def __init__(self, inner: StateStorage) -> None:
        self._inner = inner

    def transaction(self):
        inner_ctx = self._inner.transaction()

        class _Ctx:
            def __enter__(self):
                return _DecimalConnProxy(inner_ctx.__enter__())

            def __exit__(self, exc_type, exc, tb):
                return inner_ctx.__exit__(exc_type, exc, tb)

        return _Ctx()

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


def _make_private_dir(path: Path) -> None:
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(path)
    else:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)


def _setup_stores(tmp: str):
    priv = Path(tmp) / "private"
    _make_private_dir(priv)
    storage = StateStorage(priv / "app.db", create=True, confirmed=True)
    for ver in range(2, LATEST_SCHEMA_VERSION + 1):
        getattr(storage, f"migrate_to_v{ver}")(priv / f"before-v{ver}.db", confirmed=True)
    auth_storage = AuthStorage(priv / "auth.db")
    auth_service = AuthService(auth_storage)
    return priv, storage, auth_storage, auth_service


class AverageAmountRoundingTests(unittest.TestCase):
    def test_average_amount_rounds_to_nearest_paise_with_sqlite_and_decimal_aggregates(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.execute(
            "CREATE TABLE amounts (owner_id TEXT, amount_paise INTEGER, created_at INTEGER)"
        )

        scenarios = (
            ((10001, 10002), 10002),
            ((10000, 10000, 10001), 10000),
            ((), 0),
        )
        for amounts, expected in scenarios:
            with self.subTest(amounts=amounts):
                conn.execute("DELETE FROM amounts")
                conn.executemany(
                    "INSERT INTO amounts VALUES ('owner', ?, 1)",
                    ((amount,) for amount in amounts),
                )
                for candidate in (conn, _DecimalConnProxy(conn)):
                    self.assertEqual(
                        _avg_amount(candidate, "amounts", "owner", "amount_paise", 0, 2),
                        expected,
                    )
        conn.close()


class JsonUtilsTests(unittest.TestCase):
    def test_exact_int_accepts_int_and_integral_decimal(self) -> None:
        self.assertEqual(exact_int(None), 0)
        self.assertEqual(exact_int(42), 42)
        self.assertEqual(exact_int(Decimal("0")), 0)
        self.assertEqual(exact_int(Decimal("12500.00")), 12500)
        self.assertEqual(exact_int("900"), 900)
        with self.assertRaises(TypeError):
            exact_int(True)
        with self.assertRaises(ValueError):
            exact_int(Decimal("12.34"))

    def test_to_json_safe_and_safe_json_dumps(self) -> None:
        uid = uuid.UUID("12345678-1234-5678-1234-567812345678")
        payload = {
            "count": Decimal("15"),
            "avg": Decimal("12.5"),
            "when": datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
            "day": date(2026, 1, 2),
            "uid": uid,
            "raw": b"abc",
            "tags": {"b", "a"},
        }
        dumped = safe_json_dumps(payload)
        parsed = json.loads(dumped)
        self.assertEqual(parsed["count"], 15)
        self.assertIsInstance(parsed["count"], int)
        self.assertEqual(parsed["avg"], 12.5)
        self.assertEqual(parsed["uid"], str(uid))
        self.assertEqual(parsed["raw"], "616263")
        self.assertEqual(sorted(parsed["tags"]), ["a", "b"])
        self.assertEqual(to_json_safe(Decimal("0E-8")), 0)


class OriginNormalizationTests(unittest.TestCase):
    def test_dev_defaults_include_port_8000(self) -> None:
        cfg = load_cloud_security_config({"AI_EARN_ENV": "development"})
        self.assertTrue(cfg.origin_allowed("http://127.0.0.1:8000"))
        self.assertTrue(cfg.origin_allowed("http://localhost:8000"))
        self.assertTrue(cfg.origin_allowed("http://127.0.0.1:80"))
        self.assertFalse(cfg.origin_allowed("https://evil.example.com"))

    def test_default_port_stripping_and_case_folding(self) -> None:
        cfg = load_cloud_security_config(
            {
                "AI_EARN_ENV": "production",
                "AI_EARN_ALLOWED_HOSTS": "app.example.com",
                "AI_EARN_ALLOWED_ORIGINS": "https://app.example.com:443",
            }
        )
        self.assertTrue(cfg.origin_allowed("https://app.example.com"))
        self.assertTrue(cfg.origin_allowed("HTTPS://APP.EXAMPLE.COM:443"))
        self.assertFalse(cfg.origin_allowed("https://app.example.com:8443"))
        self.assertFalse(cfg.origin_allowed("http://app.example.com"))

    def test_local_server_origin_is_same_normalizes_default_port_and_case(self) -> None:
        def _check(origin: str, host: str) -> bool:
            dummy = object.__new__(EarnOSHandler)
            dummy.headers = {"Origin": origin, "Host": host}  # type: ignore[assignment]
            return dummy._origin_is_same()

        self.assertTrue(_check("HTTP://127.0.0.1:80", "127.0.0.1"))
        self.assertTrue(_check("http://127.0.0.1:8787", "127.0.0.1:8787"))
        self.assertFalse(_check("https://127.0.0.1:8787", "127.0.0.1:8787"))
        self.assertFalse(_check("http://evil.example:8787", "127.0.0.1:8787"))


class DecimalAnalyticsAndReconciliationTests(unittest.TestCase):
    def test_decimal_aggregates_across_finance_analytics_and_reconciliation(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _, raw_storage, _, auth_service = _setup_stores(tmp)
            with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                auth_service.register("owner_a", "StrongPass!12345")
                token = auth_service.login("owner_a", "StrongPass!12345")
            owner_id = auth_service.profile(token)["id"]
            storage: StateStorage = _DecimalPostgresSimStorage(raw_storage)  # type: ignore[assignment]

            cust = Customers(auth_service, storage).create(
                token, "Acme Co", "billing@acme.test", operation_key="cust-1"
            )
            svc = Services(auth_service, storage).create(
                token, "Audit", "Full audit", "Report PDF", 50_000, 2, operation_key="svc-1"
            )
            Services(auth_service, storage).publish(token, svc, operation_key="svc-pub-1")
            prop = Proposals(auth_service, storage).create(
                token, svc, "Audit Proposal", "Scope", 50_000, 5, customer_id=cust, operation_key="prop-1"
            )
            Proposals(auth_service, storage).send(token, prop, operation_key="prop-send-1")
            Proposals(auth_service, storage).accept(token, prop, operation_key="prop-acc-1")
            order_id = OrderDrafts(auth_service, storage).create_from_proposal(
                token, prop, operation_key="ord-1"
            )
            inv_id = Invoices(auth_service, storage).create(
                token, order_id, operation_key="inv-1"
            )
            Invoices(auth_service, storage).issued(token, inv_id, operation_key="inv-iss-1")
            payments = PaymentRecords(auth_service, storage)
            pay_id = payments.create(
                token, 50_000, "manual", invoice_id=inv_id, verified=0, operation_key="pay-1"
            )
            payments.mark_received(token, pay_id, operation_key="pay-recv-1")
            payments.mark_settled(token, pay_id, verified=1, operation_key="pay-settle-1")
            FeeRecords(auth_service, storage).create(
                token, 1_000, payment_id=pay_id, verified=1, operation_key="fee-1"
            )
            ExpenseRecords(auth_service, storage).create(
                token, 2_000, "ops", verified=1, operation_key="exp-1"
            )
            RefundRecords(auth_service, storage).create(
                token, pay_id, 5_000, "partial", verified=1, operation_key="ref-1"
            )
            cb_id = ChargebackRecords(auth_service, storage).create(
                token, pay_id, 1_000, reason="dispute", verified=1, operation_key="cb-1"
            )
            ChargebackRecords(auth_service, storage).resolve(
                token, cb_id, outcome="lost", operation_key="cb-res-1"
            )

            reports = FinancialReports(auth_service, storage)
            concepts = reports.eleven_concepts(token)
            self.assertEqual(concepts["net_realized_verified"]["amount_paise"], 41_000)
            self.assertIsInstance(concepts["net_realized_verified"]["amount_paise"], int)
            ms = reports.monthly_summary(token, 2026, 1)
            self.assertIsInstance(ms["net_realized_verified"]["amount_paise"], int)
            cf = reports.cash_flow(token, 0, 4_102_444_800)
            self.assertIsInstance(cf["net_cash_flow_verified"], int)
            ref_sum = RefundRecords(auth_service, storage).summary_for_payment(token, pay_id)
            self.assertIsInstance(json.loads(json.dumps(ref_sum)), dict)

            reconciled = ReportingReconciliation(auth_service, storage).reconcile(token)
            self.assertIsInstance(json.loads(json.dumps(reconciled)), dict)

            analytics = Analytics(auth_service, storage).summary(token)
            self.assertIsInstance(json.loads(json.dumps(analytics)), dict)

            rev = RevenueAnalytics(auth_service, storage)
            intel = rev.business_intelligence(token)
            self.assertIsInstance(json.loads(json.dumps(intel)), dict)
            exported = json.loads(rev.export_report(token, fmt="json"))
            self.assertIn("income_separation", exported)
            self.assertEqual(exported["income_separation"]["net_realized"]["amount_paise"], 42_000)

            metrics = DashboardMetrics(auth_service, storage).get(token)
            self.assertIsInstance(json.loads(json.dumps(metrics)), dict)
            self.assertEqual(metrics["finance_v28"]["net_realized_verified"]["amount_paise"], 42_000)
            self.assertEqual(owner_id, auth_service.profile(token)["id"])


@unittest.skipUnless(_HAS_FASTAPI, "fastapi/httpx not installed")
class CloudApiDecimalAndOriginTests(unittest.TestCase):
    def _build_client(self, tmp: str, *, security: CloudSecurityConfig | None = None, pilot: PilotAccessConfig | None = None):
        _, raw_storage, _, auth_service = _setup_stores(tmp)
        storage = _DecimalPostgresSimStorage(raw_storage)
        sec = security or load_cloud_security_config(
            {"AI_EARN_ENV": "development", "AI_EARN_ALLOW_INSECURE_HTTP_COOKIES": "1"}
        )
        app = create_cloud_app(
            auth_service=auth_service,
            state_storage=storage,
            artifact_store=InMemoryArtifactStore(),
            security_config=sec,
            pilot_config=pilot,
        )
        return TestClient(app), storage

    def test_decimal_endpoints_return_200_under_simulated_postgres(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            client, _ = self._build_client(tmp)
            origin = "http://127.0.0.1:8000"
            csrf = client.get("/api/v1/csrf").json()["data"]["csrf_token"]
            headers = {"Origin": origin, "X-CSRF-Token": csrf}

            reg = client.post(
                "/api/v1/auth/register",
                json={"username": "decimal_owner", "password": "StrongPassword!123"},
                headers=headers,
            )
            self.assertEqual(reg.status_code, 201, reg.text)

            for path in (
                "/api/v1/pilot/policy",
                "/api/v1/ai/status",
                "/api/v1/dashboard/metrics",
                "/api/v1/workspace/analytics",
                "/api/v1/workspace/earnings-intel",
                "/api/v1/workspace/reconciliation",
                "/api/v1/workspace/finance/eleven-concepts",
            ):
                resp = client.get(path)
                self.assertEqual(resp.status_code, 200, f"{path} -> {resp.status_code}: {resp.text}")
                self.assertTrue(resp.json()["ok"])

            chat = client.post(
                "/api/v1/ai/chat",
                json={"prompt": "Show quick status."},
                headers={**headers, "Idempotency-Key": "chat-dec-1"},
            )
            self.assertEqual(chat.status_code, 200, chat.text)
            ai_status = client.get("/api/v1/ai/status")
            self.assertEqual(ai_status.status_code, 200, ai_status.text)
            self.assertIsInstance(ai_status.json()["data"]["usage"]["total_tokens"], int)

    def test_origin_port_normalization_and_cross_origin_rejection(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sec = load_cloud_security_config(
                {
                    "AI_EARN_ENV": "production",
                    "AI_EARN_ALLOWED_HOSTS": "app.example.com",
                    "AI_EARN_ALLOWED_ORIGINS": "https://app.example.com:443",
                }
            )
            client, _ = self._build_client(tmp, security=sec)
            client.base_url = "https://app.example.com"
            csrf = client.get("/api/v1/csrf", headers={"Host": "app.example.com"}).json()["data"]["csrf_token"]

            bad = client.post(
                "/api/v1/auth/register",
                json={"username": "evil_user", "password": "StrongPassword!123"},
                headers={"Host": "app.example.com", "Origin": "https://evil.example.com", "X-CSRF-Token": csrf},
            )
            self.assertEqual(bad.status_code, 403)
            self.assertEqual(bad.json()["error"]["code"], "origin_rejected")

            good = client.post(
                "/api/v1/auth/register",
                json={"username": "good_user", "password": "StrongPassword!123"},
                headers={"Host": "app.example.com", "Origin": "https://app.example.com", "X-CSRF-Token": csrf},
            )
            self.assertEqual(good.status_code, 201, good.text)

    def test_frontend_ux_fixes_present(self) -> None:
        html = Path("dashboard/app.html").read_text(encoding="utf-8")
        js = Path("dashboard/app.js").read_text(encoding="utf-8")
        self.assertIn("regInviteWrap", html)
        self.assertIn("regInviteCode", html)
        self.assertIn("/api/v1/pilot/policy", js)
        self.assertIn("csrf_rejected", js)
        self.assertIn("isNetworkError", js)


if __name__ == "__main__":
    unittest.main()
