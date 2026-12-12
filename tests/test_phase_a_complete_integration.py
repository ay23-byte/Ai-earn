"""Phase A Complete Integration Suite: Full business workflows end-to-end across Local HTTP & Cloud API."""

from __future__ import annotations

import http.client
from http.cookies import SimpleCookie
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from ai_earn.agent.agent_hub import LocalAgentHub, ensure_agent_schema
from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.cloud_api import create_cloud_app, load_cloud_security_config
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.observability import ObservabilityCollector
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage import S3ArtifactStore
from ai_earn.worker import CloudWorker, ensure_worker_schema
from tests.test_pr120_cloud_decimal_origin_ux import _DecimalPostgresSimStorage

try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient

    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False


def _make_private_dir(path: Path) -> None:
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(path)
    else:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)


class _LocalHTTPClient:
    def __init__(self, port: int, username: str) -> None:
        self.port = port
        self.host = f"127.0.0.1:{port}"
        self.username = username
        self.csrf = ""
        self.session = ""
        self.counter = 0

    @staticmethod
    def _cookie(headers: list[tuple[str, str]], name: str) -> str:
        jar: SimpleCookie = SimpleCookie()
        for key, value in headers:
            if key.lower() == "set-cookie":
                jar.load(value)
        return jar[name].value if name in jar else ""

    def request(
        self,
        method: str,
        path: str,
        payload: dict | None = None,
        *,
        authenticated: bool = True,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict | bytes, list[tuple[str, str]]]:
        headers: dict[str, str] = {"Host": self.host}
        cookies: list[str] = []
        if authenticated and self.session:
            cookies.append(f"ai_earn_session={self.session}")
        if self.csrf:
            cookies.append(f"ai_earn_csrf={self.csrf}")
        if cookies:
            headers["Cookie"] = "; ".join(cookies)
        body = None
        if payload is not None:
            body = json.dumps(payload)
            headers["Content-Type"] = "application/json"
            headers["Origin"] = "http://" + self.host
            headers["X-CSRF-Token"] = self.csrf
            self.counter += 1
            headers["Idempotency-Key"] = f"phase-a-{self.username}-{self.counter:04d}"
        if extra_headers:
            headers.update(extra_headers)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            resp_headers = resp.getheaders()
            ctype = resp.getheader("Content-Type", "")
            decoded: dict | bytes = (
                json.loads(raw) if raw and ctype.startswith("application/json") else raw
            )
            if method == "GET" and path == "/api/v1/csrf":
                self.csrf = self._cookie(resp_headers, "ai_earn_csrf")
            sess = self._cookie(resp_headers, "ai_earn_session")
            if sess:
                self.session = sess
            if path == "/api/v1/auth/logout" and resp.status == 200:
                self.session = ""
            return resp.status, decoded, resp_headers
        finally:
            conn.close()


class _FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def head_bucket(self, *, Bucket: str) -> dict[str, object]:
        return {"Bucket": Bucket}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **kwargs: object) -> dict[str, object]:
        self.objects[(Bucket, Key)] = bytes(Body)
        return {"ETag": "phase-a-etag"}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, object]:
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, object]:
        return {"ContentLength": len(self.objects[(Bucket, Key)])}

    def delete_object(self, *, Bucket: str, Key: str) -> dict[str, object]:
        self.objects.pop((Bucket, Key), None)
        return {}

    def list_objects_v2(self, *, Bucket: str, Prefix: str, ContinuationToken: str | None = None) -> dict[str, object]:
        items = [{"Key": k} for (b, k) in sorted(self.objects) if b == Bucket and k.startswith(Prefix)]
        return {"Contents": items, "IsTruncated": False}

    def generate_presigned_url(self, operation: str, *, Params: dict[str, object], ExpiresIn: int) -> str:
        return f"https://s3.example.test/{Params['Bucket']}/{Params['Key']}?X-Amz-Expires={ExpiresIn}"


class LocalServerCompleteWorkflowE2ETests(unittest.TestCase):
    def test_complete_local_http_business_workflows_and_isolation(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "private"
            _make_private_dir(priv)
            state = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(state, f"migrate_to_v{ver}")(priv / f"before-v{ver}.sqlite3", confirmed=True)
            auth = AuthService(AuthStorage(priv / "auth.sqlite3", create=True))
            server = EarnOSHTTPServer(
                ("127.0.0.1", 0),
                EarnOSHandler,
                auth=auth,
                state=state,
                metrics=DashboardMetrics(auth, state),
                dashboard_root=DASHBOARD_ROOT,
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_address[1]
                a = _LocalHTTPClient(port, "owner_alpha")
                b = _LocalHTTPClient(port, "owner_beta")

                # 1. Static assets, security headers, and Host/Origin boundary
                st, html_bytes, hdrs = a.request("GET", "/app.html", authenticated=False)
                self.assertEqual(st, 200)
                self.assertIn(b"<html", html_bytes.lower())
                hdr_map = {k.lower(): v for k, v in hdrs}
                self.assertEqual(hdr_map.get("x-frame-options"), "DENY")
                self.assertEqual(hdr_map.get("cross-origin-resource-policy"), "same-origin")

                st_env, _, _ = a.request("GET", "/.env", authenticated=False)
                self.assertEqual(st_env, 404)
                st_host, _, _ = a.request(
                    "GET", "/api/v1/csrf", authenticated=False, extra_headers={"Host": "evil.attacker.test"}
                )
                self.assertEqual(st_host, 403)

                st_csrf, _, _ = a.request("GET", "/api/v1/csrf", authenticated=False)
                self.assertEqual(st_csrf, 200)
                st_bad_origin, _, _ = a.request(
                    "POST",
                    "/api/v1/auth/login",
                    payload={"username": "nobody", "password": "wrong"},
                    authenticated=False,
                    extra_headers={"Origin": "https://evil.attacker.test"},
                )
                self.assertEqual(st_bad_origin, 403)

                # 2. Full Auth lifecycle: register -> /me -> logout (401) -> recover -> login
                with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                    st, reg, _ = a.request(
                        "POST",
                        "/api/v1/auth/register",
                        payload={"username": "owner_alpha", "password": "PhaseAPassword!123"},
                    )
                    self.assertEqual(st, 201, reg)
                    rec_code = reg["data"]["recovery_code"]

                    st, me, _ = a.request("GET", "/api/v1/me")
                    self.assertEqual(st, 200)
                    self.assertEqual(me["data"]["account"]["username"], "owner_alpha")

                    st, _, _ = a.request("POST", "/api/v1/auth/logout", payload={})
                    self.assertEqual(st, 200)
                    st_after_logout, _, _ = a.request("GET", "/api/v1/me")
                    self.assertEqual(st_after_logout, 401)

                    st, rec_resp, _ = a.request(
                        "POST",
                        "/api/v1/auth/recover",
                        payload={
                            "username": "owner_alpha",
                            "recovery_code": rec_code,
                            "new_password": "PhaseARotated!456",
                        },
                        authenticated=False,
                    )
                    self.assertEqual(st, 200, rec_resp)
                    self.assertTrue(rec_resp["data"]["recovered"])

                    st, _, _ = a.request(
                        "POST",
                        "/api/v1/auth/login",
                        payload={"username": "owner_alpha", "password": "PhaseARotated!456"},
                        authenticated=False,
                    )
                    self.assertEqual(st, 200)

                    # Register Tenant B
                    self.assertEqual(b.request("GET", "/api/v1/csrf", authenticated=False)[0], 200)
                    st_b, _, _ = b.request(
                        "POST",
                        "/api/v1/auth/register",
                        payload={"username": "owner_beta", "password": "PhaseBPassword!123"},
                    )
                    self.assertEqual(st_b, 201)

                # 3. Intel -> Opp-Agent -> Service Template -> Proposal -> Order -> Invoice/PDF
                st, prof, _ = a.request(
                    "POST",
                    "/api/v1/workspace/intel/profile",
                    payload={"skills": ["python", "fastapi"], "min_budget_paise": 25000, "bio": "Backend engineer"},
                )
                self.assertEqual(st, 200, prof)
                st, imp, _ = a.request(
                    "POST",
                    "/api/v1/workspace/intel/import-url",
                    payload={
                        "title": "FastAPI Audit Lead",
                        "source_url": "https://example.test/leads/fastapi-audit",
                        "budget_paise": 45000,
                        "skill_tags": "python,fastapi",
                    },
                )
                self.assertEqual(st, 201, imp)
                opp_id = imp["data"]["id"]
                st, radar, _ = a.request("GET", "/api/v1/workspace/intel/radar")
                self.assertEqual(st, 200, radar)
                self.assertGreaterEqual(len(radar["data"]["items"]), 1)

                st, tpls, _ = a.request("GET", "/api/v1/workspace/service-templates")
                self.assertEqual(st, 200, tpls)
                tpl_name = tpls["data"]["items"][0]["id"] if isinstance(tpls["data"]["items"][0], dict) else tpls["data"]["items"][0]
                st, svc_tpl, _ = a.request("POST", f"/api/v1/workspace/service-templates/{tpl_name}/create", payload={})
                self.assertEqual(st, 201, svc_tpl)
                svc_id = svc_tpl["data"]["id"]
                self.assertEqual(a.request("POST", f"/api/v1/workspace/services/{svc_id}/actions/publish", payload={})[0], 200)

                st, cust, _ = a.request(
                    "POST",
                    "/api/v1/workspace/customers",
                    payload={"name": "Acme Robotics", "contact": "ops@acme.test", "source": "referral"},
                )
                self.assertEqual(st, 201, cust)
                cust_id = cust["data"]["id"]
                self.assertEqual(
                    a.request("POST", f"/api/v1/workspace/customers/{cust_id}/notes", payload={"note": "Confirmed scope"})[0],
                    201,
                )
                self.assertEqual(
                    a.request(
                        "POST",
                        f"/api/v1/workspace/customers/{cust_id}/requirements",
                        payload={"requirement": "Deliver PDF + test checklist"},
                    )[0],
                    201,
                )
                st, tl, _ = a.request("GET", f"/api/v1/workspace/customers/{cust_id}/timeline")
                self.assertEqual(st, 200, tl)
                self.assertGreaterEqual(tl["data"]["count"], 2)

                # Linked Project + Task workflow
                st, proj, _ = a.request(
                    "POST",
                    "/api/v1/workspace/projects",
                    payload={"customer_id": cust_id, "title": "Phase A Delivery Milestone", "priority": 2},
                )
                self.assertEqual(st, 201, proj)
                proj_task_id = proj["data"]["task_id"]
                for act in ("submit_for_review", "approve", "start", "complete"):
                    self.assertEqual(
                        a.request("POST", f"/api/v1/workspace/projects/{proj_task_id}/actions/{act}", payload={})[0],
                        200,
                    )

                # Followups + Communications
                st, fu, _ = a.request(
                    "POST",
                    "/api/v1/workspace/followups",
                    payload={"customer_id": cust_id, "due_at": 1900000000, "note": "Check feedback"},
                )
                self.assertEqual(st, 201, fu)
                self.assertEqual(a.request("POST", f"/api/v1/workspace/followups/{fu['data']['id']}/actions/complete", payload={})[0], 200)
                st, comm, _ = a.request(
                    "POST",
                    "/api/v1/workspace/communications",
                    payload={"customer_id": cust_id, "channel": "email", "body": "Sent milestone proposal."},
                )
                self.assertEqual(st, 201, comm)
                self.assertEqual(
                    a.request(
                        "POST",
                        f"/api/v1/workspace/communications/{comm['data']['id']}/actions/send",
                        payload={"sent_externally": True},
                    )[0],
                    200,
                )

                # Opp-Agent analyze & draft + Proposal -> Order -> Invoice -> PDF
                st, ana, _ = a.request("POST", "/api/v1/workspace/opp-agent/analyze", payload={"opportunity_id": opp_id})
                self.assertEqual(st, 201, ana)
                st, drf, _ = a.request(
                    "POST",
                    "/api/v1/workspace/opp-agent/draft",
                    payload={"opportunity_id": opp_id, "service_id": svc_id, "customer_id": cust_id},
                )
                self.assertEqual(st, 201, drf)
                prop_id = drf["data"]["proposal"]["id"]
                self.assertEqual(
                    a.request("POST", f"/api/v1/workspace/proposals/{prop_id}/actions/approve", payload={})[0],
                    200,
                )
                self.assertEqual(
                    a.request(
                        "POST",
                        f"/api/v1/workspace/proposals/{prop_id}/actions/send",
                        payload={"submitted_externally": True, "submission_ref": "synthetic-phase-a-submission"},
                    )[0],
                    200,
                )
                self.assertEqual(
                    a.request("POST", f"/api/v1/workspace/proposals/{prop_id}/actions/accept", payload={})[0],
                    200,
                )

                st, ord_resp, _ = a.request("POST", "/api/v1/workspace/orders", payload={"proposal_id": prop_id})
                self.assertEqual(st, 201, ord_resp)
                st, inv_resp, _ = a.request("POST", "/api/v1/workspace/invoices", payload={"order_id": ord_resp["data"]["id"]})
                self.assertEqual(st, 201, inv_resp)
                inv_id = inv_resp["data"]["id"]
                self.assertEqual(a.request("POST", f"/api/v1/workspace/invoices/{inv_id}/actions/issue", payload={})[0], 200)
                st_pdf, pdf_bytes, _ = a.request("GET", f"/api/v1/workspace/invoices/{inv_id}/pdf")
                self.assertEqual(st_pdf, 200)
                self.assertTrue(pdf_bytes.startswith(b"%PDF-"))

                # 4. Product Research -> Factory -> Marketplace -> Marketing -> Settlement CSV & Safety
                st, idea, _ = a.request(
                    "POST", "/api/v1/workspace/product-ideas", payload={"title": "API Checklist", "description": "Kit"}
                )
                self.assertEqual(st, 201, idea)
                st, res_rep, _ = a.request(
                    "POST",
                    "/api/v1/workspace/product-research",
                    payload={
                        "idea_id": idea["data"]["id"],
                        "customer_problem": "Teams miss pre-launch checks",
                        "target_buyer": "Solo SaaS founders",
                        "verify_evidence": False,
                    },
                )
                self.assertEqual(st, 201, res_rep)
                self.assertEqual(a.request("GET", f"/api/v1/workspace/product-research/{res_rep['data']['id']}/freshness")[0], 200)

                st, prod, _ = a.request(
                    "POST",
                    "/api/v1/workspace/products",
                    payload={"title": "Launch Playbook", "description": "Checklist ZIP", "version": "1.0.0", "price_paise": 9900},
                )
                self.assertEqual(st, 201, prod)
                prod_id = prod["data"]["id"]
                st, specification_response, _ = a.request(
                    "POST",
                    "/api/v1/workspace/product-specifications",
                    payload={
                        "idea": "A practical launch audit guide for founders to review release readiness.",
                        "product_type": "pdf_ebook",
                        "product_id": prod_id,
                    },
                )
                self.assertEqual(st, 201, specification_response)
                specification = specification_response["data"]["specification"]
                st, approved_specification, _ = a.request(
                    "POST",
                    f"/api/v1/workspace/product-specifications/{specification['id']}/approve",
                    payload={"revision_id": specification["revision_id"], "content_hash": specification["content_hash"], "confirmed": True},
                )
                self.assertEqual(st, 200, approved_specification)
                # Generation is gated on the owner confirming the disclosed fit.
                st, fit_body, _ = a.request(
                    "GET",
                    f"/api/v1/workspace/product-specifications/{specification['id']}/fit",
                )
                self.assertEqual(st, 200, fit_body)
                disclosed = fit_body["data"]["fit"]
                blocking = [
                    {"requirement_id": i["requirement_id"], "status": i["status"], "missing": i["missing"]}
                    for i in disclosed["requirements"]
                    if i["status"] in ("partially_supported", "unsupported")
                ]
                if blocking:
                    st, ack_body, _ = a.request(
                        "POST",
                        f"/api/v1/workspace/product-specifications/{specification['id']}/fit/acknowledge",
                        payload={
                            "revision_id": disclosed["revision_id"],
                            "content_hash": disclosed["revision_hash"],
                            "blocking_requirements": blocking,
                            "confirmed": True,
                        },
                    )
                    self.assertEqual(st, 201, ack_body)
                st, fj, _ = a.request(
                    "POST",
                    f"/api/v1/workspace/product-specifications/{specification['id']}/factory-job",
                    payload={"revision_id": specification["revision_id"], "content_hash": specification["content_hash"]},
                )
                self.assertEqual(st, 201, fj)
                fj_id = fj["data"]["id"]
                self.assertEqual(a.request("POST", f"/api/v1/workspace/factory/jobs/{fj_id}/run", payload={})[0], 200)
                self.assertEqual(a.request("POST", f"/api/v1/workspace/factory/jobs/{fj_id}/approve", payload={})[0], 200)
                self.assertEqual(a.request("POST", f"/api/v1/workspace/factory/jobs/{fj_id}/verify", payload={})[0], 200)
                st_dl, zip_bytes, _ = a.request("GET", f"/api/v1/workspace/factory/jobs/{fj_id}/download")
                self.assertEqual(st_dl, 200)
                self.assertTrue(zip_bytes.startswith(b"PK"))

                st, mkt, _ = a.request("POST", "/api/v1/workspace/marketing/pack", payload={"product_id": prod_id})
                self.assertEqual(st, 201, mkt)
                asset_id = mkt["data"]["assets"][0]["id"]
                self.assertEqual(
                    a.request("PATCH", f"/api/v1/workspace/marketing/assets/{asset_id}", payload={"title": "Updated Hook"})[0],
                    200,
                )

                # Manual payment -> CSV reconcile -> confirm; sandbox payment cannot be verified
                st, pay, _ = a.request(
                    "POST",
                    "/api/v1/workspace/payments",
                    payload={"amount_paise": 45000, "provider": "manual", "provider_ref": "UTR-PHASEA-1", "invoice_id": inv_id},
                )
                self.assertEqual(st, 201, pay)
                pay_id = pay["data"]["id"]
                self.assertEqual(a.request("POST", f"/api/v1/workspace/payments/{pay_id}/actions/received", payload={})[0], 200)
                self.assertEqual(a.request("POST", f"/api/v1/workspace/payments/{pay_id}/actions/settled", payload={})[0], 200)
                st, stl, _ = a.request(
                    "POST",
                    "/api/v1/workspace/settlement/reconcile",
                    payload={"csv_text": "provider_ref,amount_paise\nUTR-PHASEA-1,45000\n"},
                )
                self.assertEqual(st, 200, stl)
                st, conf, _ = a.request("POST", f"/api/v1/workspace/settlement/{pay_id}/confirm", payload={"confirmed": True})
                self.assertEqual(st, 200, conf)
                self.assertTrue(conf["data"]["verified"])
                self.assertEqual(a.request("GET", f"/api/v1/workspace/settlement/{pay_id}/evidence")[0], 200)

                st, sbx, _ = a.request(
                    "POST",
                    "/api/v1/workspace/payments",
                    payload={"amount_paise": 1000, "provider": "razorpay", "provider_ref": "SBX-PHASEA-1"},
                )
                self.assertEqual(st, 201, sbx)
                sbx_id = sbx["data"]["id"]
                self.assertEqual(a.request("POST", f"/api/v1/workspace/payments/{sbx_id}/actions/received", payload={})[0], 200)
                self.assertEqual(a.request("POST", f"/api/v1/workspace/payments/{sbx_id}/actions/settled", payload={})[0], 200)
                st_bad_verify, _, _ = a.request(
                    "POST", f"/api/v1/workspace/payments/{sbx_id}/actions/verify", payload={"verified": 1}
                )
                self.assertEqual(st_bad_verify, 400)

                # Chargebacks + FX differences + reconciliation + onboarding + audit
                st, cb, _ = a.request(
                    "POST",
                    "/api/v1/workspace/chargebacks",
                    payload={"payment_id": pay_id, "amount_paise": 5000, "fee_paise": 500, "reason": "partial dispute", "verified": 1},
                )
                self.assertEqual(st, 201, cb)
                self.assertEqual(
                    a.request("POST", f"/api/v1/workspace/chargebacks/{cb['data']['id']}/actions/resolve", payload={"outcome": "won"})[0],
                    200,
                )
                self.assertEqual(
                    a.request(
                        "POST",
                        "/api/v1/workspace/fx-differences",
                        payload={
                            "payment_id": pay_id,
                            "source_currency": "USD",
                            "source_amount_minor": 50000,
                            "expected_inr_paise": 45000,
                            "settled_inr_paise": 44500,
                            "verified": 1,
                        },
                    )[0],
                    201,
                )
                self.assertEqual(a.request("GET", "/api/v1/workspace/reconciliation")[0], 200)
                self.assertEqual(a.request("GET", "/api/v1/workspace/earnings-intel")[0], 200)
                st, onb, _ = a.request("GET", "/api/v1/workspace/onboarding")
                self.assertEqual(st, 200, onb)
                self.assertEqual(a.request("GET", "/api/v1/workspace/audit")[0], 200)

                # 5. Orchestrator scheduler + run + emergency stop + Tenant B isolation
                self.assertEqual(a.request("GET", "/api/v1/workspace/agents/scheduler")[0], 200)
                self.assertEqual(a.request("POST", "/api/v1/workspace/agents/scheduler/pause", payload={"reason": "test"})[0], 200)
                self.assertEqual(a.request("POST", "/api/v1/workspace/agents/scheduler/resume", payload={})[0], 200)
                self.assertEqual(a.request("POST", "/api/v1/workspace/agents/run", payload={"agent_name": "opportunity_scout"})[0], 201)
                self.assertEqual(a.request("POST", "/api/v1/workspace/agents/emergency-stop", payload={"paused": True})[0], 200)
                self.assertEqual(a.request("POST", "/api/v1/workspace/agents/emergency-stop", payload={"paused": False})[0], 200)

                for hidden_path in (
                    f"/api/v1/workspace/customers/{cust_id}/notes",
                    f"/api/v1/workspace/customers/{cust_id}/requirements",
                    f"/api/v1/workspace/customers/{cust_id}/timeline",
                    f"/api/v1/workspace/followups/{fu['data']['id']}",
                    f"/api/v1/workspace/communications/{comm['data']['id']}",
                    f"/api/v1/workspace/settlement/{pay_id}/evidence",
                    f"/api/v1/workspace/invoices/{inv_id}/pdf",
                ):
                    st_leak, body_leak, _ = b.request("GET", hidden_path)
                    self.assertIn(st_leak, (400, 404), f"Tenant leak on {hidden_path}: {st_leak}")
                    if isinstance(body_leak, dict):
                        self.assertFalse(body_leak.get("ok"))
                        self.assertIsNone(body_leak.get("data"))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


@unittest.skipUnless(_HAS_FASTAPI, "fastapi/httpx not installed")
class CloudFastAPICompleteIntegrationTests(unittest.TestCase):
    def test_cloud_api_auth_recovery_crm_settlement_and_isolation(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "private"
            _make_private_dir(priv)
            raw_state = StateStorage(priv / "app.db", create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(raw_state, f"migrate_to_v{ver}")(priv / f"before-v{ver}.db", confirmed=True)
            state: StateStorage = _DecimalPostgresSimStorage(raw_state)  # type: ignore[assignment]
            auth_service = AuthService(AuthStorage(priv / "auth.db", create=True))
            artifacts = S3ArtifactStore(bucket="phase-a-bucket", client=_FakeS3Client(), endpoint_url="https://s3.example.test")
            worker = CloudWorker(state, artifact_store=artifacts)
            ensure_worker_schema(state)
            agent_hub = LocalAgentHub(state)
            ensure_agent_schema(state)
            sec = load_cloud_security_config(
                {"AI_EARN_ENV": "development", "AI_EARN_ALLOW_INSECURE_HTTP_COOKIES": "1"}
            )
            app = create_cloud_app(
                auth_service=auth_service,
                state_storage=state,
                artifact_store=artifacts,
                worker=worker,
                agent_hub=agent_hub,
                security_config=sec,
                observability=ObservabilityCollector(),
            )
            origin = "http://127.0.0.1:8000"
            ca = TestClient(app)
            cb = TestClient(app)
            csrf_a = ca.get("/api/v1/csrf").json()["data"]["csrf_token"]
            hdr_a = {"Origin": origin, "X-CSRF-Token": csrf_a}
            csrf_b = cb.get("/api/v1/csrf").json()["data"]["csrf_token"]
            hdr_b = {"Origin": origin, "X-CSRF-Token": csrf_b}

            with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                reg = ca.post(
                    "/api/v1/auth/register",
                    json={"username": "cloud_alpha", "password": "CloudAlpha!12345"},
                    headers=hdr_a,
                )
                self.assertEqual(reg.status_code, 201, reg.text)
                rec_code = reg.json()["data"]["recovery_code"]
                self.assertEqual(ca.get("/api/v1/me").status_code, 200)
                self.assertEqual(ca.post("/api/v1/auth/logout", json={}, headers=hdr_a).status_code, 200)
                self.assertEqual(ca.get("/api/v1/me").status_code, 401)
                rec = ca.post(
                    "/api/v1/auth/recover",
                    json={"username": "cloud_alpha", "recovery_code": rec_code, "new_password": "CloudAlphaRotated!99"},
                    headers=hdr_a,
                )
                self.assertEqual(rec.status_code, 200, rec.text)
                self.assertEqual(
                    ca.post(
                        "/api/v1/auth/login",
                        json={"username": "cloud_alpha", "password": "CloudAlphaRotated!99"},
                        headers=hdr_a,
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    cb.post(
                        "/api/v1/auth/register",
                        json={"username": "cloud_beta", "password": "CloudBeta!12345"},
                        headers=hdr_b,
                    ).status_code,
                    201,
                )

            cust = ca.post(
                "/api/v1/workspace/customers",
                json={"name": "Cloud Client", "contact": "cloud@client.test", "operation_key": "ca-cust-phase-a-001"},
                headers=hdr_a,
            )
            self.assertEqual(cust.status_code, 201, cust.text)
            cust_id = cust.json()["data"]["id"]
            self.assertEqual(
                ca.post(f"/api/v1/workspace/customers/{cust_id}/notes", json={"note": "Cloud CRM note"}, headers=hdr_a).status_code,
                201,
            )
            proj = ca.post(
                "/api/v1/workspace/projects",
                json={"customer_id": cust_id, "title": "Cloud Project Task", "priority": 3},
                headers=hdr_a,
            )
            self.assertEqual(proj.status_code, 201, proj.text)
            task_id = proj.json()["data"]["task_id"]
            self.assertEqual(ca.post(f"/api/v1/workspace/projects/{task_id}/actions/start", json={}, headers=hdr_a).status_code, 200)
            self.assertEqual(ca.post(f"/api/v1/workspace/projects/{task_id}/actions/complete", json={}, headers=hdr_a).status_code, 200)

            pay = ca.post(
                "/api/v1/workspace/payments",
                json={"amount_paise": 30000, "provider": "manual", "provider_ref": "UTR-CLOUD-1", "operation_key": "ca-pay-phase-a-001"},
                headers=hdr_a,
            )
            self.assertEqual(pay.status_code, 201, pay.text)
            pay_id = pay.json()["data"]["id"]
            self.assertEqual(ca.post(f"/api/v1/workspace/payments/{pay_id}/actions/received", json={}, headers=hdr_a).status_code, 200)
            self.assertEqual(ca.post(f"/api/v1/workspace/payments/{pay_id}/actions/settled", json={}, headers=hdr_a).status_code, 200)
            self.assertEqual(
                ca.post(
                    "/api/v1/workspace/settlement/reconcile",
                    json={"csv_text": "provider_ref,amount_paise\nUTR-CLOUD-1,30000\n"},
                    headers=hdr_a,
                ).status_code,
                200,
            )
            self.assertEqual(
                ca.post(f"/api/v1/workspace/settlement/{pay_id}/confirm", json={"confirmed": True}, headers=hdr_a).status_code,
                200,
            )
            self.assertEqual(ca.get("/api/v1/workspace/reconciliation").status_code, 200)
            self.assertEqual(ca.get("/api/v1/workspace/onboarding").status_code, 200)
            leak_notes = cb.get(f"/api/v1/workspace/customers/{cust_id}/notes")
            self.assertIn(leak_notes.status_code, (400, 404))
            self.assertFalse(leak_notes.json()["ok"])
            leak_ev = cb.get(f"/api/v1/workspace/settlement/{pay_id}/evidence")
            self.assertIn(leak_ev.status_code, (400, 404))
            self.assertFalse(leak_ev.json()["ok"])


if __name__ == "__main__":
    unittest.main()
