"""PR 4 tests: Marketplace field-level read-back, duplicate prevention, listing edits/archive, and live harness."""

from __future__ import annotations

import http.client
from http.cookies import SimpleCookie
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_earn.auth import AccessDenied, AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.marketplace_engine import (
    EtsyOpenAPIPublisher,
    MarketplaceEngine,
    MarketplaceEngineError,
    ShopifyAdminPublisher,
    ShopifyOrdersFetcher,
)
from ai_earn.product_factory import ProductFactory
from ai_earn.products import Products
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage, _check_integrity
from tests.product_spec_test_utils import approved_factory_job
from tools.marketplace_live_harness import main as harness_main, run_harness


class _FakeResp:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self._status = status

    def getcode(self) -> int:
        return self._status

    def read(self, _limit: int = -1) -> bytes:
        return self._body

    def close(self) -> None:
        return None


class PR4MarketplaceTests(unittest.TestCase):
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
            raw = None
            if body is not None:
                raw = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=raw, headers=headers)
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            hdrs = resp.getheaders()
        finally:
            conn.close()
        if path == "/api/v1/csrf":
            jar = SimpleCookie()
            for k, v in hdrs:
                if k.lower() == "set-cookie":
                    jar.load(v)
            if "ai_earn_csrf" in jar:
                data.setdefault("_cookies", {})["csrf"] = jar["ai_earn_csrf"].value
        if path == "/api/v1/auth/login":
            jar = SimpleCookie()
            for k, v in hdrs:
                if k.lower() == "set-cookie":
                    jar.load(v)
            if "ai_earn_session" in jar:
                data.setdefault("_cookies", {})["session"] = jar["ai_earn_session"].value
        return resp.status, data

    def _login(self, username: str, password: str) -> tuple[str, str]:
        _, csrf_res = self._http("GET", "/api/v1/csrf")
        csrf = csrf_res["_cookies"]["csrf"]
        st, login_res = self._http(
            "POST",
            "/api/v1/auth/login",
            {"username": username, "password": password},
            csrf=csrf,
        )
        self.assertEqual(st, 200)
        return login_res["_cookies"]["session"], csrf

    def test_field_level_readback_mismatch_blocking_and_downgrade(self) -> None:
        tok = self.auth.login("owner1", "StrongPass!1234")
        prods = Products(self.auth, self.state)
        pid = prods.create(tok, "Margin Calc Pro", "Full spreadsheet & SOP kit", "1.0.0", 49900, operation_key="pr4_p1")

        factory = ProductFactory(self.auth, self.state)
        _spec_engine, _spec, job = approved_factory_job(
            self.auth, self.state, tok, pid, "python_tool",
            operation_prefix="pr4_readback_factory", factory=factory,
        )
        factory.run_job(tok, job["id"])
        factory.approve_job(tok, job["id"])

        shopify_remote = {
            "id": 8801,
            "handle": "margin-calc-pro",
            "title": "Wrong Remote Title",
            "body_html": "Full spreadsheet & SOP kit",
            "tags": "digital-product, template, productivity",
            "status": "active",
            "variants": [{"price": "499.00"}],
        }

        def shopify_opener(req_obj, timeout=12):
            if req_obj.get_method() == "GET":
                return _FakeResp(json.dumps({"product": shopify_remote}).encode("utf-8"), 200)
            return _FakeResp(json.dumps({"product": {"id": 8801, "handle": "margin-calc-pro"}}).encode("utf-8"), 201)

        etsy_remote = {
            "listing_id": 7711,
            "state": "active",
            "url": "https://www.etsy.com/listing/7711",
            "title": "Margin Calc Pro",
            "description": "Full spreadsheet & SOP kit",
            "price": {"amount": 49900, "divisor": 100, "currency_code": "INR"},
            "tags": ["digital-product", "template", "productivity"],
        }

        def etsy_opener(req_obj, timeout=12):
            if req_obj.get_method() == "GET":
                return _FakeResp(json.dumps(etsy_remote).encode("utf-8"), 200)
            if "/files" in req_obj.full_url:
                return _FakeResp(json.dumps({"listing_file_id": 12}).encode("utf-8"), 201)
            return _FakeResp(json.dumps({"listing_id": 7711, "state": "active"}).encode("utf-8"), 201)

        sh_pub = ShopifyAdminPublisher(shop="verify-shop", access_token="sh_tok", opener=shopify_opener, sleep_fn=lambda _s: None)
        et_pub = EtsyOpenAPIPublisher(shop_id="12345", api_key="ek", oauth_token="et", opener=etsy_opener, sleep_fn=lambda _s: None)
        mp = MarketplaceEngine(self.auth, self.state, publishers={"shopify": sh_pub, "etsy": et_pub})

        # 1. Shopify title mismatch on publish -> publish_failed, NEVER published
        sh_lst = mp.create_listing_draft(tok, product_id=pid, provider="shopify")
        with self.assertRaises(MarketplaceEngineError) as exc:
            mp.approve_and_publish(tok, sh_lst["id"], confirm_publish=True, publish_active=True)
        self.assertIn("title", str(exc.exception))
        failed_sh = mp.get_listing(tok, sh_lst["id"])
        self.assertEqual(failed_sh["status"], "publish_failed")
        self.assertEqual(failed_sh["verification"], "unverified")
        self.assertFalse(failed_sh["evidence"]["readback_matched"])

        # Fix remote title & mismatched price -> price mismatch still blocked
        shopify_remote["title"] = "Margin Calc Pro"
        shopify_remote["variants"] = [{"price": "199.00"}]
        with self.assertRaises(MarketplaceEngineError) as exc2:
            mp.approve_and_publish(tok, sh_lst["id"], confirm_publish=True, publish_active=True)
        self.assertIn("price_paise", str(exc2.exception))

        # Fix remote price -> publish succeeds and all fields verified
        shopify_remote["variants"] = [{"price": "499.00"}]
        ok_sh = mp.approve_and_publish(tok, sh_lst["id"], confirm_publish=True, publish_active=True)
        self.assertEqual(ok_sh["status"], "published")
        self.assertEqual(ok_sh["verification"], "externally_confirmed")
        self.assertTrue(ok_sh["evidence"]["readback_matched"])
        self.assertIn("price_paise", ok_sh["evidence"]["readback_comparison"]["checked_fields"])

        # 2. Etsy matches on publish -> published, then remote drift detected on re-verify -> downgraded
        et_lst = mp.create_listing_draft(tok, product_id=pid, provider="etsy")
        ok_et = mp.approve_and_publish(tok, et_lst["id"], confirm_publish=True, publish_active=True)
        self.assertEqual(ok_et["status"], "published")
        self.assertEqual(ok_et["verification"], "externally_confirmed")

        # Remote price drifts on Etsy -> verify_listing_status downgrades & refuses externally_confirmed
        etsy_remote["price"] = {"amount": 29900, "divisor": 100, "currency_code": "INR"}
        drifted = mp.verify_listing_status(tok, et_lst["id"])
        self.assertEqual(drifted["status"], "approved")
        self.assertEqual(drifted["verification"], "unverified")
        self.assertFalse(drifted["evidence"]["readback_matched"])
        self.assertEqual(drifted["evidence"]["readback_comparison"]["mismatches"][0]["field"], "price_paise")

        with self.state.transaction() as conn:
            _check_integrity(conn)

    def test_duplicate_listing_prevention_edit_archive_and_http_routes(self) -> None:
        s1, c1 = self._login("owner1", "StrongPass!1234")
        s2, c2 = self._login("owner2", "StrongPass!5678")

        st, p1_res = self._http(
            "POST",
            "/api/v1/workspace/products",
            {"title": "SOP Kit", "description": "Clean SOP kit", "version": "1.0.0", "price_paise": 79900},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        pid1 = p1_res["data"]["id"]

        st, p2_res = self._http(
            "POST",
            "/api/v1/workspace/products",
            {"title": "SOP Kit 2", "description": "Second kit", "version": "1.0.0", "price_paise": 89900},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        pid2 = p2_res["data"]["id"]

        # Owner 1 creates Gumroad listing
        st, lst_res = self._http(
            "POST",
            "/api/v1/workspace/marketplace/listings",
            {"product_id": pid1, "provider": "gumroad"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        lid1 = lst_res["data"]["id"]

        # Duplicate active listing for same product + provider is blocked (400)
        st, dup_res = self._http(
            "POST",
            "/api/v1/workspace/marketplace/listings",
            {"product_id": pid1, "provider": "gumroad"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)
        self.assertIn("already exists", dup_res["error"]["message"])

        # Different provider for same product IS allowed
        st, _ = self._http(
            "POST",
            "/api/v1/workspace/marketplace/listings",
            {"product_id": pid1, "provider": "etsy"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)

        # PATCH edit draft listing works; cross-owner PATCH/archive returns 404
        st, patched = self._http(
            "PATCH",
            f"/api/v1/workspace/marketplace/listings/{lid1}",
            {"title": "SOP Kit Revised", "price_paise": 99900, "tags": ["sop", "ops"]},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(patched["data"]["listing"]["title"], "SOP Kit Revised")
        self.assertEqual(patched["data"]["listing"]["price_paise"], 99900)

        st, _ = self._http(
            "PATCH",
            f"/api/v1/workspace/marketplace/listings/{lid1}",
            {"title": "Hijack"},
            session=s2,
            csrf=c2,
        )
        self.assertEqual(st, 404)
        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/marketplace/listings/{lid1}/archive",
            {},
            session=s2,
            csrf=c2,
        )
        self.assertEqual(st, 404)

        # Archive listing 1 -> replacement listing for same product + provider now succeeds
        st, arch = self._http(
            "POST",
            f"/api/v1/workspace/marketplace/listings/{lid1}/archive",
            {},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)
        self.assertEqual(arch["data"]["listing"]["status"], "archived")

        st, repl = self._http(
            "POST",
            "/api/v1/workspace/marketplace/listings",
            {"product_id": pid1, "provider": "gumroad"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        lid1_new = repl["data"]["id"]

        # Duplicate external_listing_id / external_url across two products on same provider blocked
        st, p2_lst = self._http(
            "POST",
            "/api/v1/workspace/marketplace/listings",
            {"product_id": pid2, "provider": "gumroad"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        lid2 = p2_lst["data"]["id"]

        st, _ = self._http(
            "POST",
            f"/api/v1/workspace/marketplace/listings/{lid1_new}/confirm-manual",
            {"external_url": "https://gumroad.com/l/sop-kit", "external_id": "gr_ext_1"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 200)

        st, dup_ext = self._http(
            "POST",
            f"/api/v1/workspace/marketplace/listings/{lid2}/confirm-manual",
            {"external_url": "https://gumroad.com/l/sop-kit-2", "external_id": "gr_ext_1"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)
        self.assertIn("already linked", dup_ext["error"]["message"])

        st, dup_url = self._http(
            "POST",
            f"/api/v1/workspace/marketplace/listings/{lid2}/confirm-manual",
            {"external_url": "https://gumroad.com/l/sop-kit", "external_id": "gr_ext_2"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)
        self.assertIn("already linked", dup_url["error"]["message"])

        # Cannot edit an already published listing
        st, _ = self._http(
            "PATCH",
            f"/api/v1/workspace/marketplace/listings/{lid1_new}",
            {"title": "Cannot edit live"},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)

        st, audit_res = self._http("GET", "/api/v1/workspace/audit?limit=100", session=s1)
        self.assertEqual(st, 200)
        events = {item["event"] for item in audit_res["data"]["items"]}
        self.assertIn("marketplace_listing_created", events)
        self.assertIn("marketplace_listing_updated", events)
        self.assertIn("marketplace_listing_archived", events)

        # Owner2 cross-owner AccessDenied check at domain layer
        tok2 = self.auth.login("owner2", "StrongPass!5678")
        mp = MarketplaceEngine(self.auth, self.state)
        with self.assertRaises(AccessDenied):
            mp.update_listing_draft(tok2, lid2, title="Blocked")

    def test_controlled_live_marketplace_harness(self) -> None:
        # Unconfigured skip vs require_configured
        env_keys = (
            "AI_EARN_SHOPIFY_SHOP",
            "AI_EARN_SHOPIFY_TOKEN",
            "AI_EARN_ETSY_SHOP_ID",
            "AI_EARN_ETSY_API_KEY",
            "AI_EARN_ETSY_OAUTH_TOKEN",
            "AI_EARN_GUMROAD_TOKEN",
            "AI_EARN_LEMONSQUEEZY_API_KEY",
        )
        saved = {k: os.environ.pop(k, None) for k in env_keys}
        try:
            skipped = run_harness(require_configured=False)
            self.assertTrue(skipped["ok"])
            self.assertTrue(skipped["skipped"])
            missing_pair = run_harness(providers=["shopify", "etsy"], require_configured=True)
            self.assertFalse(missing_pair["ok"])
            self.assertEqual(missing_pair["missing_providers"], ["shopify", "etsy"])
            self.assertEqual(harness_main(["--require-configured"]), 1)
        finally:
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v

        # Configured mocked adapter harness (read-only + draft-only allow_live_write)
        def shopify_opener(req_obj, timeout=12):
            if req_obj.get_method() == "GET":
                if req_obj.full_url.endswith("/shop.json"):
                    return _FakeResp(json.dumps({"shop": {"id": 501, "domain": "sandbox-shop.myshopify.com"}}).encode(), 200)
                if "/orders.json" in req_obj.full_url:
                    return _FakeResp(json.dumps({"orders": []}).encode(), 200)
                return _FakeResp(
                    json.dumps({
                        "product": {
                            "id": 9001,
                            "handle": "harness-pack",
                            "status": "draft",
                            "title": "Harness Verification Pack",
                            "variants": [{"price": "499.00"}],
                        }
                    }).encode(),
                    200,
                )
            return _FakeResp(json.dumps({"product": {"id": 9001, "status": "draft"}}).encode(), 201)

        sh_pub = ShopifyAdminPublisher(shop="sandbox-shop", access_token="sh_sandbox_secret", opener=shopify_opener, sleep_fn=lambda _s: None)
        sh_fetch = ShopifyOrdersFetcher(shop="sandbox-shop", access_token="sh_sandbox_secret", opener=shopify_opener, sleep_fn=lambda _s: None)
        with patch.dict(os.environ, {}, clear=True):
            partial_pair = run_harness(
                providers=["shopify", "etsy"],
                require_configured=True,
                publishers={"shopify": sh_pub},
            )
        self.assertFalse(partial_pair["ok"])
        self.assertEqual(partial_pair["missing_providers"], ["etsy"])

        report = run_harness(
            providers=["shopify"],
            allow_live_write=True,
            require_configured=True,
            publishers={"shopify": sh_pub},
            sales_fetchers={"shopify": sh_fetch},
        )
        self.assertTrue(report["ok"])
        self.assertFalse(report["skipped"])
        self.assertEqual(len(report["results"]), 1)
        res0 = report["results"][0]
        self.assertTrue(res0["ok"])
        self.assertTrue(res0["credential_check"]["ok"])
        self.assertTrue(res0["sales_probe"]["ok"])
        self.assertTrue(res0["draft_readback"]["ok"])
        self.assertTrue(res0["draft_readback"]["readback_matched"])
        self.assertNotIn("sh_sandbox_secret", json.dumps(report))

        app_js = (Path(__file__).resolve().parents[1] / "dashboard" / "app.js").read_text(encoding="utf-8")
        self.assertIn("data-mp-archive", app_js)
        self.assertIn("Read-back mismatch", app_js)
