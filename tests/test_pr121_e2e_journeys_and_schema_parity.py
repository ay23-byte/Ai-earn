"""PR #121 tests (Phases 5-9): Full Cloud API E2E journeys and current schema/DR parity."""

from __future__ import annotations

from contextlib import closing
import io
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from ai_earn.agent.agent_hub import LocalAgentHub, ensure_agent_schema
from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.backup import create_backup, decrypt_backup, encrypt_backup, verify_backup
from ai_earn.cloud_api import create_cloud_app, load_cloud_security_config
from ai_earn.cloud_api.security import PilotAccessConfig
from ai_earn.observability import ObservabilityCollector
from ai_earn.payment_providers import ProviderConfig, ProviderError
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage import S3ArtifactStore
from ai_earn.storage.postgres_schema import build_postgres_schema
from ai_earn.worker import CloudWorker, ensure_worker_schema
from tests.test_pr120_cloud_decimal_origin_ux import _DecimalPostgresSimStorage
from tools.postgres_backup_drill import redact_dsn

try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient

    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False


class _FakeS3Client:
    """In-memory S3 double enforcing private ACL & presigned URL TTL <= 300s."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def head_bucket(self, *, Bucket: str) -> dict[str, object]:
        return {"Bucket": Bucket}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **kwargs: object) -> dict[str, object]:
        assert "ACL" not in kwargs or kwargs["ACL"] == "private"
        self.objects[(Bucket, Key)] = bytes(Body)
        return {"ETag": "fake-etag"}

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
        assert operation == "get_object"
        assert 1 <= ExpiresIn <= 300
        return f"https://s3.example.test/{Params['Bucket']}/{Params['Key']}?X-Amz-Expires={ExpiresIn}"


class _MutableClock:
    def __init__(self, now: int = 1_800_000_000) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


def _make_private_dir(path: Path) -> None:
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(path)
    else:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path, 0o700)


@unittest.skipUnless(_HAS_FASTAPI, "fastapi/httpx not installed")
class Phases5To8CloudE2EJourneysTests(unittest.TestCase):
    def test_full_business_finance_ai_worker_agent_and_isolation_journeys(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "private"
            _make_private_dir(priv)

            clock = _MutableClock()
            raw_state = StateStorage(priv / "app.db", create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(raw_state, f"migrate_to_v{ver}")(priv / f"before-v{ver}.db", confirmed=True)
            state: StateStorage = _DecimalPostgresSimStorage(raw_state)  # type: ignore[assignment]
            auth_service = AuthService(AuthStorage(priv / "auth.db"), clock=clock)

            s3_client = _FakeS3Client()
            artifacts = S3ArtifactStore(
                bucket="ai-earn-test-bucket",
                client=s3_client,
                endpoint_url="https://s3.example.test",
            )
            worker = CloudWorker(state, artifact_store=artifacts, clock=clock)
            ensure_worker_schema(state)
            agent_hub = LocalAgentHub(state, clock=clock)
            ensure_agent_schema(state)
            obs = ObservabilityCollector()
            sec = load_cloud_security_config(
                {"AI_EARN_ENV": "development", "AI_EARN_ALLOW_INSECURE_HTTP_COOKIES": "1"}
            )
            pilot = PilotAccessConfig(mode="invite_only", invite_codes=("PILOT-PHASE5",), max_users=10)
            ops_token = "ops-secret-token-value-at-least-32-chars-long"
            app = create_cloud_app(
                auth_service=auth_service,
                state_storage=state,
                artifact_store=artifacts,
                worker=worker,
                agent_hub=agent_hub,
                security_config=sec,
                pilot_config=pilot,
                observability=obs,
                environ={"AI_EARN_OPS_TOKEN": ops_token},
            )

            origin = "http://127.0.0.1:8000"
            client_a = TestClient(app)
            client_b = TestClient(app)

            with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                # Pilot policy & invite gate
                pol = client_a.get("/api/v1/pilot/policy")
                self.assertEqual(pol.status_code, 200)
                self.assertTrue(pol.json()["data"]["invite_required"])

                csrf_a = client_a.get("/api/v1/csrf").json()["data"]["csrf_token"]
                hdr_a = {"Origin": origin, "X-CSRF-Token": csrf_a}
                bad_inv = client_a.post(
                    "/api/v1/auth/register",
                    json={"username": "bad_invite_user", "password": "StrongPassword!123", "invite_code": "WRONG"},
                    headers=hdr_a,
                )
                self.assertEqual(bad_inv.status_code, 403)

                reg_a = client_a.post(
                    "/api/v1/auth/register",
                    json={"username": "owner_alpha", "password": "StrongPassword!123", "invite_code": "PILOT-PHASE5"},
                    headers=hdr_a,
                )
                self.assertEqual(reg_a.status_code, 201, reg_a.text)

                csrf_b = client_b.get("/api/v1/csrf").json()["data"]["csrf_token"]
                hdr_b = {"Origin": origin, "X-CSRF-Token": csrf_b}
                reg_b = client_b.post(
                    "/api/v1/auth/register",
                    json={"username": "owner_beta", "password": "StrongPassword!123", "invite_code": "PILOT-PHASE5"},
                    headers=hdr_b,
                )
                self.assertEqual(reg_b.status_code, 201, reg_b.text)

            # Journey 1: Opportunities -> Customer -> Service -> Proposal -> Order -> Invoice -> PDF
            opp = client_a.post(
                "/api/v1/workspace/opportunities",
                json={
                    "title": "Security Audit Engagement",
                    "source_url": "https://example.test/opp/1",
                    "source_type": "manual",
                    "budget_paise": 75_000,
                    "operation_key": "e2e-opp-1",
                },
                headers=hdr_a,
            )
            self.assertEqual(opp.status_code, 201, opp.text)
            opp_id = opp.json()["data"]["id"]

            cust = client_a.post(
                "/api/v1/workspace/customers",
                json={"name": "Beta Client", "contact": "cfo@beta.test", "operation_key": "e2e-cust-1"},
                headers=hdr_a,
            )
            self.assertEqual(cust.status_code, 201, cust.text)
            cust_id = cust.json()["data"]["id"]

            svc = client_a.post(
                "/api/v1/workspace/services",
                json={
                    "title": "Architecture Review",
                    "scope": "Backend + Cloud",
                    "deliverable": "Audit PDF",
                    "price_paise": 60_000,
                    "revisions": 2,
                    "operation_key": "e2e-svc-1",
                },
                headers=hdr_a,
            )
            self.assertEqual(svc.status_code, 201, svc.text)
            svc_id = svc.json()["data"]["id"]
            self.assertEqual(
                client_a.post(
                    f"/api/v1/workspace/services/{svc_id}/actions/publish",
                    json={"operation_key": "e2e-svc-pub-1"},
                    headers=hdr_a,
                ).status_code,
                200,
            )

            prop = client_a.post(
                "/api/v1/workspace/proposals",
                json={
                    "service_id": svc_id,
                    "customer_id": cust_id,
                    "title": "Q4 Architecture Review",
                    "description": "Scope + hardening",
                    "price_paise": 60_000,
                    "delivery_days": 7,
                    "operation_key": "e2e-prop-1",
                },
                headers=hdr_a,
            )
            self.assertEqual(prop.status_code, 201, prop.text)
            prop_id = prop.json()["data"]["id"]
            for act in ("approve", "send", "accept"):
                action_payload = {"operation_key": f"e2e-prop-{act}-1"}
                if act == "send":
                    action_payload["submitted_externally"] = True
                r = client_a.post(
                    f"/api/v1/workspace/proposals/{prop_id}/actions/{act}",
                    json=action_payload,
                    headers=hdr_a,
                )
                self.assertEqual(r.status_code, 200, (act, r.text))

            order = client_a.post(
                "/api/v1/workspace/orders",
                json={"proposal_id": prop_id, "operation_key": "e2e-ord-1"},
                headers=hdr_a,
            )
            self.assertEqual(order.status_code, 201, order.text)
            order_id = order.json()["data"]["id"]

            inv = client_a.post(
                "/api/v1/workspace/invoices",
                json={"order_id": order_id, "operation_key": "e2e-inv-1"},
                headers=hdr_a,
            )
            self.assertEqual(inv.status_code, 201, inv.text)
            inv_id = inv.json()["data"]["id"]
            self.assertEqual(
                client_a.post(
                    f"/api/v1/workspace/invoices/{inv_id}/actions/issue",
                    json={"operation_key": "e2e-inv-issue-1"},
                    headers=hdr_a,
                ).status_code,
                200,
            )
            pdf_resp = client_a.get(f"/api/v1/workspace/invoices/{inv_id}/pdf")
            self.assertEqual(pdf_resp.status_code, 200)
            self.assertTrue(pdf_resp.content.startswith(b"%PDF-"))

            # Journey 2: Finance lifecycle + live-payment block + Decimal-safe reporting
            with self.assertRaises(ProviderError):
                ProviderConfig(provider="razorpay", mode="live", webhook_secret=b"w")

            pay = client_a.post(
                "/api/v1/workspace/payments",
                json={
                    "amount_paise": 60_000,
                    "provider": "manual",
                    "provider_ref": "UTR-E2E-1",
                    "invoice_id": inv_id,
                    "operation_key": "e2e-pay-1",
                },
                headers=hdr_a,
            )
            self.assertEqual(pay.status_code, 201, pay.text)
            pay_id = pay.json()["data"]["id"]
            self.assertEqual(
                client_a.post(
                    f"/api/v1/workspace/payments/{pay_id}/actions/received",
                    json={"operation_key": "e2e-pay-recv-1"},
                    headers=hdr_a,
                ).status_code,
                200,
            )
            self.assertEqual(
                client_a.post(
                    f"/api/v1/workspace/payments/{pay_id}/actions/settled",
                    json={"verified": 1, "operation_key": "e2e-pay-set-1"},
                    headers=hdr_a,
                ).status_code,
                200,
            )
            fee = client_a.post(
                "/api/v1/workspace/fees",
                json={"amount_paise": 1_500, "payment_id": pay_id, "verified": 1, "operation_key": "e2e-fee-1"},
                headers=hdr_a,
            )
            self.assertEqual(fee.status_code, 201, fee.text)
            exp = client_a.post(
                "/api/v1/workspace/expenses",
                json={"amount_paise": 2_500, "category": "infra", "verified": 1, "operation_key": "e2e-exp-1"},
                headers=hdr_a,
            )
            self.assertEqual(exp.status_code, 201, exp.text)
            ref = client_a.post(
                "/api/v1/workspace/refunds",
                json={"payment_id": pay_id, "amount_paise": 6_000, "reason": "partial", "verified": 1, "operation_key": "e2e-ref-1"},
                headers=hdr_a,
            )
            self.assertEqual(ref.status_code, 201, ref.text)

            eleven = client_a.get("/api/v1/workspace/finance/eleven-concepts")
            self.assertEqual(eleven.status_code, 200, eleven.text)
            self.assertEqual(eleven.json()["data"]["net_realized_verified"]["amount_paise"], 50_000)

            for ep in (
                "/api/v1/dashboard/metrics",
                "/api/v1/workspace/analytics",
                "/api/v1/workspace/earnings-intel",
                "/api/v1/workspace/reconciliation",
            ):
                resp = client_a.get(ep)
                self.assertEqual(resp.status_code, 200, f"{ep} -> {resp.status_code}: {resp.text}")

            # Journey 3: Product Factory + CloudWorker + S3 presigned download + Marketplace listing
            prod = client_a.post(
                "/api/v1/workspace/products",
                json={
                    "title": "Cloud Security Playbook",
                    "description": "Actionable playbook",
                    "version": "1.0.0",
                    "price_paise": 9_900,
                    "operation_key": "e2e-prod-1",
                },
                headers=hdr_a,
            )
            self.assertEqual(prod.status_code, 201, prod.text)
            prod_id = prod.json()["data"]["id"]

            specification_response = client_a.post(
                "/api/v1/workspace/product-specifications",
                json={
                    "idea": "A cloud security playbook that helps founders review deployment hardening tasks.",
                    "product_type": "pdf_ebook",
                    "product_id": prod_id,
                },
                headers={**hdr_a, "Idempotency-Key": "e2e-spec-create-1"},
            )
            self.assertEqual(specification_response.status_code, 201, specification_response.text)
            specification = specification_response.json()["data"]["specification"]
            approval = client_a.post(
                f"/api/v1/workspace/product-specifications/{specification['id']}/approve",
                json={"revision_id": specification["revision_id"], "content_hash": specification["content_hash"], "confirmed": True},
                headers={**hdr_a, "Idempotency-Key": "e2e-spec-approve-1"},
            )
            self.assertEqual(approval.status_code, 200, approval.text)
            # Generation is gated on the owner confirming the disclosed fit.
            fit = client_a.get(
                f"/api/v1/workspace/product-specifications/{specification['id']}/fit",
                headers=hdr_a,
            )
            self.assertEqual(fit.status_code, 200, fit.text)
            disclosed = fit.json()["data"]["fit"]
            blocking = [
                {"requirement_id": i["requirement_id"], "status": i["status"], "missing": i["missing"]}
                for i in disclosed["requirements"]
                if i["status"] in ("partially_supported", "unsupported")
            ]
            if blocking:
                ack = client_a.post(
                    f"/api/v1/workspace/product-specifications/{specification['id']}/fit/acknowledge",
                    json={
                        "revision_id": disclosed["revision_id"],
                        "content_hash": disclosed["revision_hash"],
                        "blocking_requirements": blocking,
                        "confirmed": True,
                    },
                    headers={**hdr_a, "Idempotency-Key": "e2e-spec-fit-ack-1"},
                )
                self.assertEqual(ack.status_code, 201, ack.text)
            fjob = client_a.post(
                f"/api/v1/workspace/product-specifications/{specification['id']}/factory-job",
                json={"revision_id": specification["revision_id"], "content_hash": specification["content_hash"]},
                headers={**hdr_a, "Idempotency-Key": "e2e-fjob-1"},
            )
            self.assertEqual(fjob.status_code, 201, fjob.text)
            fjob_id = fjob.json()["data"]["job"]["id"]

            wjob = client_a.post(
                "/api/v1/worker/jobs",
                json={"job_type": "product_build", "payload": {"factory_job_id": fjob_id}},
                headers=hdr_a,
            )
            self.assertEqual(wjob.status_code, 201, wjob.text)
            worker.run_once(max_jobs=4)

            presign = client_a.get(f"/api/v1/workspace/factory/jobs/{fjob_id}/download?presign=1")
            self.assertEqual(presign.status_code, 200, presign.text)
            self.assertIn("X-Amz-Expires=", presign.json()["data"]["download_url"])
            dl = client_a.get(f"/api/v1/workspace/factory/jobs/{fjob_id}/download")
            self.assertEqual(dl.status_code, 200)
            self.assertTrue(dl.content.startswith(b"PK"))

            listing = client_a.post(
                "/api/v1/workspace/marketplace/listings",
                json={"product_id": prod_id, "channel": "gumroad", "operation_key": "e2e-mkt-1"},
                headers=hdr_a,
            )
            self.assertEqual(listing.status_code, 201, listing.text)

            # Journey 4: AI Emergency Stop blocks consequential proposals until cleared
            self.assertEqual(
                client_a.post(
                    "/api/v1/ai/emergency/stop",
                    json={"confirmed": True, "reason": "E2E emergency drill"},
                    headers={**hdr_a, "Idempotency-Key": "e2e-emg-stop"},
                ).status_code,
                200,
            )
            blocked_prop = client_a.post(
                "/api/v1/ai/proposals",
                json={"tool_name": "publish_service", "args": {"service_id": svc_id}},
                headers={**hdr_a, "Idempotency-Key": "e2e-appr-blocked"},
            )
            self.assertEqual(blocked_prop.status_code, 400)
            self.assertEqual(
                client_a.post(
                    "/api/v1/ai/emergency/clear",
                    json={"confirmed": True},
                    headers={**hdr_a, "Idempotency-Key": "e2e-emg-clear"},
                ).status_code,
                200,
            )

            # Journey 5: Worker lease recovery + LocalAgentHub pairing/poll/complete/revoke
            owner_a_id = reg_a.json()["data"]["account"]["id"]
            stuck_id = worker.enqueue_job(owner_a_id, "opportunity_sync", payload={"limit": 1})
            claimed = worker.claim_next_job(lease_seconds=5)
            self.assertIsNotNone(claimed)
            clock.now += 20
            requeued = worker.requeue_expired_leases()
            self.assertGreaterEqual(requeued, 1)
            worker.run_once(max_jobs=4)
            jobs_list = client_a.get("/api/v1/worker/jobs").json()["data"]["items"]
            self.assertEqual([j for j in jobs_list if j["id"] == stuck_id][0]["status"], "completed")

            pair = client_a.post(
                "/api/v1/agents/pairing-codes",
                json={"agent_name": "E2E-Workstation", "allowed_capabilities": ["approved_folder_read"]},
                headers=hdr_a,
            )
            self.assertEqual(pair.status_code, 201, pair.text)
            exch = client_a.post(
                "/api/v1/agent/pair/exchange",
                json={"pairing_code": pair.json()["data"]["pairing_code"]},
                headers={"Origin": origin, "X-CSRF-Token": csrf_a},
            )
            self.assertEqual(exch.status_code, 200, exch.text)
            agent_id = exch.json()["data"]["agent_id"]
            agent_tok = exch.json()["data"]["agent_token"]
            agent_hdr = {"Origin": origin, "Authorization": f"Bearer {agent_tok}"}
            ajob = client_a.post(
                "/api/v1/agents/jobs",
                json={"agent_id": agent_id, "capability": "approved_folder_read", "payload": {}},
                headers=hdr_a,
            )
            self.assertEqual(ajob.status_code, 201, ajob.text)
            polled = client_a.post("/api/v1/agent/jobs/poll", json={}, headers=agent_hdr)
            self.assertEqual(polled.status_code, 200)
            polled_job = polled.json()["data"]["job"]
            ajob_id = polled_job["job_id"]
            lease_id = polled_job["lease_id"]
            self.assertEqual(
                client_a.post(
                    f"/api/v1/agent/jobs/{ajob_id}/complete",
                    json={"lease_id": lease_id, "status": "completed", "result": {"ok": True}},
                    headers=agent_hdr,
                ).status_code,
                200,
            )
            self.assertEqual(
                client_a.post(f"/api/v1/agents/{agent_id}/revoke", json={}, headers=hdr_a).status_code,
                200,
            )
            self.assertEqual(
                client_a.post("/api/v1/agent/jobs/poll", json={}, headers=agent_hdr).status_code,
                401,
            )

            # Journey 6: Multi-tenant isolation across Account B vs Account A
            for hidden_path in (
                f"/api/v1/workspace/opportunities/{opp_id}",
                f"/api/v1/workspace/customers/{cust_id}",
                f"/api/v1/workspace/services/{svc_id}",
                f"/api/v1/workspace/proposals/{prop_id}",
                f"/api/v1/workspace/orders/{order_id}",
                f"/api/v1/workspace/invoices/{inv_id}",
                f"/api/v1/workspace/invoices/{inv_id}/pdf",
                f"/api/v1/workspace/products/{prod_id}",
                f"/api/v1/workspace/factory/jobs/{fjob_id}/download?presign=1",
            ):
                res_b = client_b.get(hidden_path)
                self.assertEqual(res_b.status_code, 404, f"Tenant leak on {hidden_path}: {res_b.status_code}")

            # Journey 7: Ops metrics & anonymized pilot cohort telemetry
            ops_hdr = {"Authorization": f"Bearer {ops_token}"}
            ops_m = client_a.get("/api/v1/ops/metrics", headers=ops_hdr)
            self.assertEqual(ops_m.status_code, 200, ops_m.text)
            ops_prom = client_a.get("/api/v1/ops/metrics.prom", headers=ops_hdr)
            self.assertEqual(ops_prom.status_code, 200, ops_prom.text)
            ops_alerts = client_a.get("/api/v1/ops/alerts", headers=ops_hdr)
            self.assertEqual(ops_alerts.status_code, 200, ops_alerts.text)
            ops_p = client_a.get("/api/v1/ops/pilot", headers=ops_hdr)
            self.assertEqual(ops_p.status_code, 200, ops_p.text)
            pilot_data = ops_p.json()["data"]
            self.assertEqual(pilot_data["cohort"]["total_accounts"], 2)
            self.assertEqual(pilot_data["cohort"]["remaining_slots"], 8)
            self.assertGreaterEqual(pilot_data["activation_funnel"]["counts"]["activated_core_workflow"], 1)


class Phase9SchemaParityAndBackupDRTests(unittest.TestCase):
    def test_latest_sqlite_postgres_schema_and_rls_parity(self) -> None:
        schema = build_postgres_schema()
        self.assertEqual(schema.state_version, LATEST_SCHEMA_VERSION)
        self.assertEqual(schema.auth_version, 1)
        # v38 generation, v39 lifecycle, v40 provider events, and v41 consent are owner-scoped.
        self.assertEqual(len(schema.all_state_tables), 92)
        self.assertEqual(len(schema.tenant_tables), 90)
        self.assertEqual(len(schema.auth_tables), 4)
        self.assertEqual(len(schema.all_state_tables) + len(schema.auth_tables), 96)
        lifecycle_tables = {"product_lifecycles", "product_lifecycle_events"}
        self.assertTrue(lifecycle_tables <= set(schema.all_state_tables))
        self.assertIn("product_generation_provider_events", schema.all_state_tables)
        self.assertTrue(lifecycle_tables <= set(schema.tenant_tables))
        generated_ddl = "\n".join(schema.state_statements)
        self.assertIn("CREATE TABLE IF NOT EXISTS product_lifecycles", generated_ddl)
        self.assertIn("CREATE TABLE IF NOT EXISTS product_lifecycle_events", generated_ddl)
        self.assertIn("request_hash BYTEA NOT NULL", generated_ddl)
        self.assertIn("UNIQUE(lifecycle_id, sequence)", generated_ddl)
        self.assertIn("UNIQUE(owner_id, operation_key)", generated_ddl)

        rls_sql = "\n".join(schema.rls_statements)
        for tbl in schema.tenant_tables:
            self.assertIn(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY", rls_sql)
            self.assertIn(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY", rls_sql)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "private"
            _make_private_dir(priv)
            st = StateStorage(priv / "app.db", create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(st, f"migrate_to_v{ver}")(priv / f"before-v{ver}.db", confirmed=True)
            with closing(sqlite3.connect(priv / "app.db")) as conn:
                sqlite_tables = {
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                }
            self.assertEqual(sqlite_tables, set(schema.all_state_tables))

    def test_encrypted_backup_verify_roundtrip_and_dsn_redaction(self) -> None:
        self.assertEqual(
            redact_dsn("postgresql://ai_earn_app:SuperSecretPass@db.example:5432/aiearn"),
            "postgresql://db.example:5432/aiearn",
        )
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "private"
            _make_private_dir(priv)
            st = StateStorage(priv / "app.db", create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(st, f"migrate_to_v{ver}")(priv / f"before-v{ver}.db", confirmed=True)

            backup_dir = priv / "backups"
            _make_private_dir(backup_dir)
            res = create_backup(priv / "app.db", backup_dir / "state-backup.db", confirmed=True)
            self.assertTrue(res.verified)
            self.assertEqual(verify_backup(res.destination)["status"], "ok")

            enc_key = os.urandom(32)
            enc_path = encrypt_backup(res.destination, key=enc_key, confirmed=True)
            dec_path = priv / "restored.db"
            decrypt_backup(enc_path, dec_path, key=enc_key, confirmed=True)
            self.assertEqual(verify_backup(dec_path)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
