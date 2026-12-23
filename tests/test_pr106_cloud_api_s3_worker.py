"""PR #106 tests: S3ArtifactStore, CloudWorker durability/approvals, and FastAPI Cloud API."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from ai_earn.account_deletion import purge_owner_artifacts
from ai_earn.ai_assistant import ApprovalQueue
from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.cloud_api import (
    CSRF_COOKIE,
    MAX_BODY,
    SECURITY_HEADERS,
    SESSION_COOKIE,
    CloudAPIUnavailable,
    CloudSecurityConfig,
    CloudSecurityError,
    create_cloud_app,
    load_cloud_security_config,
)
from ai_earn.local_server import EarnOSHTTPServer, EarnOSHandler
from ai_earn.opportunities import Opportunities
from ai_earn.payment_providers import ProviderConfig, ProviderError
from ai_earn.product_factory import ProductFactory, ProductFactoryError
from ai_earn.products import Products
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage import ArtifactStoreError, InMemoryArtifactStore, S3ArtifactStore, resolve_artifact_store
from ai_earn.worker import CloudWorker, CloudWorkerError
from tests.product_spec_test_utils import approved_factory_job

try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient

    _HAS_FASTAPI = True
except ImportError:
    _HAS_FASTAPI = False


class _FakeClock:
    def __init__(self, now: int = 1_800_000_000) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


class _FakeConditionalWriteConflict(Exception):
    response = {
        "Error": {"Code": "PreconditionFailed"},
        "ResponseMetadata": {"HTTPStatusCode": 412},
    }


class _FakeS3Client:
    """In-memory boto3 S3 client double supporting put/get/head/delete/list/presign."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], dict[str, object]] = {}
        self.healthy = True
        self.accepted_puts = 0
        self._lock = threading.Lock()

    def head_bucket(self, *, Bucket: str) -> dict[str, object]:
        if not self.healthy:
            raise RuntimeError("S3 bucket unreachable")
        return {"Bucket": Bucket}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **kwargs: object) -> dict[str, object]:
        assert "ACL" not in kwargs or kwargs["ACL"] == "private"
        with self._lock:
            if kwargs.get("IfNoneMatch") == "*" and (Bucket, Key) in self.objects:
                raise _FakeConditionalWriteConflict("Object already exists")
            self.objects[(Bucket, Key)] = {"Body": bytes(Body), "Meta": dict(kwargs)}
            self.accepted_puts += 1
        return {"ETag": "fake-etag"}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, object]:
        item = self.objects.get((Bucket, Key))
        if item is None:
            raise KeyError(Key)
        return {"Body": io.BytesIO(item["Body"])}  # type: ignore[arg-type]

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, object]:
        if (Bucket, Key) not in self.objects:
            raise KeyError(Key)
        return {"ContentLength": len(self.objects[(Bucket, Key)]["Body"])}  # type: ignore[arg-type]

    def delete_object(self, *, Bucket: str, Key: str) -> dict[str, object]:
        self.objects.pop((Bucket, Key), None)
        return {}

    def list_objects_v2(self, *, Bucket: str, Prefix: str, ContinuationToken: str | None = None) -> dict[str, object]:
        matched = [
            {"Key": key}
            for (b, key) in sorted(self.objects)
            if b == Bucket and key.startswith(Prefix)
        ]
        return {"Contents": matched, "IsTruncated": False}

    def delete_objects(self, *, Bucket: str, Delete: dict[str, object]) -> dict[str, object]:
        for entry in Delete.get("Objects", []):  # type: ignore[attr-defined]
            self.objects.pop((Bucket, str(entry["Key"])), None)
        return {"Deleted": Delete.get("Objects", [])}

    def generate_presigned_url(
        self,
        operation: str,
        *,
        Params: dict[str, object],
        ExpiresIn: int,
    ) -> str:
        assert operation == "get_object"
        bucket = Params["Bucket"]
        key = Params["Key"]
        disp = Params.get("ResponseContentDisposition", "")
        return f"https://s3.example.test/{bucket}/{key}?X-Amz-Expires={ExpiresIn}&disp={disp}"


def _setup_private_stores(tmp: str):
    priv = Path(tmp) / "private"
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(priv)
    else:
        priv.mkdir(mode=0o700)
    clock = _FakeClock()
    auth_store = AuthStorage(priv / "auth.sqlite3")
    with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
        auth = AuthService(auth_store, clock)
        auth.register("owner_a", "StrongPass!123456")
        auth.register("owner_b", "StrongPass!123456")
        tok_a = auth.login("owner_a", "StrongPass!123456")
        tok_b = auth.login("owner_b", "StrongPass!123456")
    state = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
    for ver in range(2, LATEST_SCHEMA_VERSION + 1):
        getattr(state, f"migrate_to_v{ver}")(priv / f"before-v{ver}.sqlite3", confirmed=True)
    return priv, clock, auth, state, tok_a, tok_b


class TestS3ArtifactStore(unittest.TestCase):
    def test_s3_store_owner_isolation_presign_and_purge(self) -> None:
        client = _FakeS3Client()
        store = resolve_artifact_store(
            {
                "AI_EARN_ARTIFACT_BACKEND": "s3",
                "AI_EARN_S3_BUCKET": "ai-earn-private",
                "AI_EARN_S3_PREFIX": "staging",
            },
            client=client,
        )
        assert isinstance(store, S3ArtifactStore)
        owner_a = "a" * 32
        owner_b = "b" * 32

        ref_a = store.put_bytes(owner_a, "factory/job1", "bundle.zip", b"PK\x03\x04hello")
        ref_b = store.put_bytes(owner_b, "factory/job2", "other.zip", b"PK\x03\x04other")
        self.assertEqual(ref_a, f"s3://ai-earn-private/staging/tenants/{owner_a}/factory/job1/bundle.zip")
        self.assertTrue(store.exists(owner_a, ref_a))
        self.assertEqual(store.get_bytes(owner_a, ref_a), b"PK\x03\x04hello")
        write_once_ref = store.ref_for(owner_a, "factory/write-once", "stable.zip")
        self.assertTrue(store.put_bytes_if_absent(owner_a, "factory/write-once", "stable.zip", b"first"))
        self.assertFalse(store.put_bytes_if_absent(owner_a, "factory/write-once", "stable.zip", b"second"))
        self.assertEqual(store.get_bytes(owner_a, write_once_ref), b"first")
        self.assertEqual(store.display_name(ref_a), "bundle.zip")
        self.assertTrue(store.healthcheck())

        # Cross-tenant access and traversal are blocked
        self.assertFalse(store.exists(owner_b, ref_a))
        with self.assertRaises(ArtifactStoreError):
            store.get_bytes(owner_b, ref_a)
        with self.assertRaises(ArtifactStoreError):
            store.presigned_get_url(owner_b, ref_a)
        with self.assertRaises(ArtifactStoreError):
            store.put_bytes(owner_a, "../escape", "bundle.zip", b"bad")
        with self.assertRaises(ArtifactStoreError):
            store.presigned_get_url(owner_a, ref_a, expires_in=3600)

        url = store.presigned_get_url(owner_a, ref_a, expires_in=120)
        self.assertIn("X-Amz-Expires=120", url)
        self.assertIn('attachment; filename="bundle.zip"', url)

        # Account deletion object purge removes only owner_a objects
        purged = purge_owner_artifacts(owner_a, store)
        self.assertEqual(purged, 2)
        self.assertFalse(store.exists(owner_a, ref_a))
        self.assertTrue(store.exists(owner_b, ref_b))

    def test_s3_store_fails_closed_without_bucket_or_boto3(self) -> None:
        with self.assertRaises(ArtifactStoreError):
            resolve_artifact_store({"AI_EARN_ARTIFACT_BACKEND": "s3"})
        with patch.dict(sys.modules, {"boto3": None}):
            with self.assertRaises(ArtifactStoreError):
                resolve_artifact_store({"AI_EARN_ARTIFACT_BACKEND": "s3", "AI_EARN_S3_BUCKET": "bucket"})


class TestCloudSecurityConfigAndLoopbackGuard(unittest.TestCase):
    def test_cloud_security_config_rejects_wildcards_and_insecure_prod_origins(self) -> None:
        with self.assertRaises(CloudSecurityError):
            load_cloud_security_config({"AI_EARN_ENV": "production"})
        with self.assertRaises(CloudSecurityError):
            load_cloud_security_config(
                {
                    "AI_EARN_ENV": "production",
                    "AI_EARN_ALLOWED_HOSTS": "*",
                    "AI_EARN_ALLOWED_ORIGINS": "https://app.example.com",
                }
            )
        with self.assertRaises(CloudSecurityError):
            load_cloud_security_config(
                {
                    "AI_EARN_ENV": "production",
                    "AI_EARN_ALLOWED_HOSTS": "api.example.com",
                    "AI_EARN_ALLOWED_ORIGINS": "http://app.example.com",
                }
            )
        cfg = load_cloud_security_config(
            {
                "AI_EARN_ENV": "production",
                "AI_EARN_ALLOWED_HOSTS": "api.example.com",
                "AI_EARN_ALLOWED_ORIGINS": "https://app.example.com",
            }
        )
        self.assertTrue(cfg.host_allowed("api.example.com:443"))
        self.assertFalse(cfg.host_allowed("evil.example.com"))
        self.assertTrue(cfg.origin_allowed("https://app.example.com"))
        self.assertFalse(cfg.origin_allowed("https://evil.example.com"))
        self.assertTrue(cfg.csrf_valid("tok-1", "tok-1"))
        self.assertFalse(cfg.csrf_valid("tok-1", "tok-2"))

    def test_local_server_remains_strictly_loopback_only_and_live_payments_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                EarnOSHTTPServer(("0.0.0.0", 0), EarnOSHandler, object(), object(), object(), Path(tmp))
        with self.assertRaises(ProviderError):
            ProviderConfig(provider="razorpay", mode="live", webhook_secret=b"s" * 32)

    def test_cloud_api_fails_closed_without_fastapi(self) -> None:
        with patch.dict(sys.modules, {"fastapi": None}):
            with self.assertRaises(CloudAPIUnavailable):
                create_cloud_app(object(), object())


class TestCloudWorker(unittest.TestCase):
    def test_cloud_worker_autonomous_cycle_retries_and_approval_gates(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _priv, clock, auth, state, tok_a, _tok_b = _setup_private_stores(tmp)
            owner_a = str(auth.profile(tok_a)["id"])
            s3_client = _FakeS3Client()
            s3_store = S3ArtifactStore(bucket="ai-earn-worker-bucket", client=s3_client)

            worker = CloudWorker(state, artifact_store=s3_store, clock=clock, lease_seconds=120)
            worker.ensure_schema()
            with self.assertRaises(CloudWorkerError):
                worker.enqueue_job(owner_a, "marketplace_publish", payload={"listing_id": "a" * 32})

            # 1. Schedule + autonomous opportunity_sync + financial_reconciliation (no browser token or local_server)
            Opportunities(auth, state).create(
                tok_a,
                "Cloud Migration Project",
                "https://example.com/jobs/1",
                85000,
                operation_key="opp-w-1",
            )
            sched_id = worker.create_schedule(owner_a, "opportunity_sync", interval_seconds=60)
            recon_job_id = worker.enqueue_job(owner_a, "financial_reconciliation")
            summary = worker.run_once(owner_id=owner_a)
            self.assertEqual(len(summary["enqueued_from_schedules"]), 1)
            self.assertEqual(len(summary["processed"]), 2)
            self.assertTrue(all(item["status"] == "completed" for item in summary["processed"]))

            # Verify schedule advanced next_run_at
            scheds = worker.list_schedules(owner_a)
            self.assertEqual(scheds[0]["id"], sched_id)
            self.assertGreater(scheds[0]["next_run_at"], clock())

            invalid_boolean_job = worker.enqueue_job(
                owner_a,
                "scheduled_cycle",
                payload={"sync_sources": "false"},
            )
            invalid_boolean_result = worker.run_once(owner_id=owner_a)
            self.assertEqual(invalid_boolean_result["processed"][0]["status"], "failed")
            self.assertEqual(
                {item["id"]: item for item in worker.list_jobs(owner_a)}[invalid_boolean_job]["failure_class"],
                "permanent",
            )

            # 2. Lease fencing: stale lease cannot heartbeat or overwrite
            self.assertFalse(worker.heartbeat(recon_job_id, owner_a, "0" * 32))

            # 3. Invalid build payloads fail without touching the owner-approved factory job
            prod_id = Products(auth, state).create(
                tok_a,
                "Cloud Ops Guide",
                "Operational handbook",
                "1.0.0",
                9900,
                operation_key="prod-w-1",
            )
            factory = ProductFactory(auth, state, artifact_store=s3_store)
            _spec_engine, _spec, fjob = approved_factory_job(
                auth, state, tok_a, prod_id, "pdf_ebook",
                operation_prefix="pr106_worker_build", factory=factory,
            )
            invalid_wjob = worker.enqueue_job(owner_a, "product_build", payload={})
            res_invalid = worker.run_once(owner_id=owner_a)
            self.assertEqual(res_invalid["processed"][0]["status"], "failed")
            self.assertFalse(factory.get_job(tok_a, fjob["id"])["package_path"])

            # Generic AI consent is not a worker capability. The build is
            # authorized by ProductFactory's exact owner-approved spec revision.
            with self.assertRaises(CloudWorkerError):
                worker.enqueue_job(
                    owner_a,
                    "product_build",
                    payload={"factory_job_id": fjob["id"]},
                    approval_id=fjob["id"],
                )
            approved_wjob = worker.enqueue_job(
                owner_a,
                "product_build",
                payload={"factory_job_id": fjob["id"]},
            )
            res_approved = worker.run_once(owner_id=owner_a)
            self.assertEqual(res_approved["processed"][0]["status"], "completed")
            built = factory.get_job(tok_a, fjob["id"])
            self.assertTrue(str(built["package_path"]).startswith(f"s3://ai-earn-worker-bucket/tenants/{owner_a}/"))
            self.assertTrue(s3_store.exists(owner_a, str(built["package_path"])))

            # 5. Emergency stop halts worker jobs cleanly
            q = ApprovalQueue(auth, state)
            q.emergency_stop(tok_a, confirmed=True, reason="Pause automation", operation_key="emg-w-1")
            blocked_wjob = worker.enqueue_job(owner_a, "financial_reconciliation")
            res_blocked = worker.run_once(owner_id=owner_a)
            self.assertEqual(res_blocked["processed"][0]["status"], "blocked_emergency")
            jobs_map = {j["id"]: j for j in worker.list_jobs(owner_a)}
            self.assertEqual(jobs_map[invalid_wjob]["status"], "failed")
            self.assertEqual(jobs_map[approved_wjob]["status"], "completed")
            self.assertEqual(jobs_map[blocked_wjob]["status"], "blocked_emergency")

            # 6. Clear emergency stop, then verify transient vs permanent failure retry classification
            q.emergency_clear(tok_a, confirmed=True, operation_key="emg-clr-1")
            bad_wjob = worker.enqueue_job(owner_a, "financial_reconciliation")
            with patch.object(worker, "_run_job_action", side_effect=RuntimeError("503 temporary timeout")):
                r1 = worker.run_once(owner_id=owner_a)
                self.assertEqual(r1["processed"][0]["status"], "requeued")
            # Permanent error fails immediately without requeue
            perm_wjob = worker.enqueue_job(owner_a, "financial_reconciliation")
            with patch.object(worker, "_run_job_action", side_effect=CloudWorkerError("invalid payload")):
                r2 = worker.run_once(owner_id=owner_a)
                self.assertEqual(r2["processed"][0]["status"], "failed")
            jobs_map2 = {j["id"]: j for j in worker.list_jobs(owner_a)}
            self.assertEqual(jobs_map2[bad_wjob]["status"], "queued")
            self.assertEqual(jobs_map2[perm_wjob]["status"], "failed")

    def test_approved_factory_build_recovers_after_transient_error_and_worker_restart(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _priv, clock, auth, state, token, _other_token = _setup_private_stores(tmp)
            owner_id = str(auth.profile(token)["id"])
            s3_client = _FakeS3Client()
            artifact_store = S3ArtifactStore(bucket="ai-earn-restart-test", client=s3_client)
            product_id = Products(auth, state).create(
                token,
                "Restart-safe Factory Pack",
                "A synthetic guide used to verify durable build retry behavior.",
                "1.0.0",
                9900,
                operation_key="restart_factory_product",
            )
            factory = ProductFactory(auth, state, artifact_store=artifact_store)
            _spec_engine, _spec, factory_job = approved_factory_job(
                auth,
                state,
                token,
                product_id,
                "pdf_ebook",
                operation_prefix="restart_factory_spec",
                factory=factory,
            )

            first_worker = CloudWorker(state, artifact_store=artifact_store, clock=clock, lease_seconds=120)
            first_worker.ensure_schema()
            worker_job_id = first_worker.enqueue_job(
                owner_id,
                "product_build",
                payload={"factory_job_id": factory_job["id"]},
                max_attempts=3,
            )
            with patch.object(first_worker, "_run_job_action", side_effect=RuntimeError("503 temporary timeout")):
                first_attempt = first_worker.run_once(owner_id=owner_id)
            self.assertEqual(first_attempt["processed"][0]["status"], "requeued")
            first_record = {row["id"]: row for row in first_worker.list_jobs(owner_id)}[worker_job_id]
            self.assertEqual(first_record["status"], "queued")
            self.assertEqual(first_record["attempts"], 1)
            self.assertFalse(factory.get_job(token, factory_job["id"])["package_path"])

            # A new Worker instance uses the durable queue, factory state, and
            # artifact store after the transient error's backoff has elapsed.
            clock.now = int(first_record["available_at"])
            restarted_worker = CloudWorker(state, artifact_store=artifact_store, clock=clock, lease_seconds=120)
            restarted_worker.ensure_schema()
            recovered = restarted_worker.run_once(owner_id=owner_id)
            self.assertEqual(recovered["processed"][0]["status"], "completed")
            final_record = {row["id"]: row for row in restarted_worker.list_jobs(owner_id)}[worker_job_id]
            self.assertEqual(final_record["status"], "completed")
            self.assertEqual(final_record["attempts"], 2)
            persisted_factory_job = factory.get_job(token, factory_job["id"])
            self.assertTrue(persisted_factory_job["package_path"])
            self.assertTrue(artifact_store.exists(owner_id, persisted_factory_job["package_path"]))
            verified = factory.verify_package(token, factory_job["id"])
            self.assertTrue(verified["verified"])
            package_bytes, _filename = factory.read_package_bytes(token, factory_job["id"], verify=True)
            self.assertTrue(package_bytes.startswith(b"PK"))

    def test_product_build_reclaim_reconciles_accepted_artifact_before_fenced_completion(self) -> None:
        """At-least-once worker delivery must reconcile a completed build after a lost lease."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _priv, clock, auth, state, token, _other_token = _setup_private_stores(tmp)
            owner_id = str(auth.profile(token)["id"])
            s3_client = _FakeS3Client()
            artifact_store = S3ArtifactStore(bucket="ai-earn-effect-reconcile", client=s3_client)
            product_id = Products(auth, state).create(
                token,
                "Lease Reconciliation Pack",
                "Synthetic content for the worker side-effect recovery regression.",
                "1.0.0",
                0,
                operation_key="lease_reconcile_product",
            )
            factory = ProductFactory(auth, state, artifact_store=artifact_store)
            _spec_engine, _spec, factory_job = approved_factory_job(
                auth,
                state,
                token,
                product_id,
                "pdf_ebook",
                operation_prefix="lease_reconcile_spec",
                factory=factory,
            )
            worker = CloudWorker(state, artifact_store=artifact_store, clock=clock, lease_seconds=120)
            worker.ensure_schema()
            worker_job_id = worker.enqueue_job(
                owner_id,
                "product_build",
                payload={"factory_job_id": factory_job["id"]},
                max_attempts=3,
            )

            original_finish = worker._finish_job_fenced
            reclaimed_claim: dict[str, object] | None = None

            def reclaim_before_fenced_completion(**kwargs: object) -> bool:
                nonlocal reclaimed_claim
                clock.now = int(first_claim["lease_until"]) + 1  # type: ignore[index]
                self.assertEqual(worker.requeue_expired_leases(now=clock(), owner_id=owner_id), 1)
                reclaimed_claim = worker.claim_next_job(now=clock(), owner_id=owner_id)
                self.assertIsNotNone(reclaimed_claim)
                return original_finish(**kwargs)  # type: ignore[arg-type]

            with patch.object(s3_client, "put_object", wraps=s3_client.put_object) as put_object:
                first_claim = worker.claim_next_job(now=clock(), owner_id=owner_id)
                self.assertIsNotNone(first_claim)
                with patch.object(worker, "_finish_job_fenced", side_effect=reclaim_before_fenced_completion):
                    first_outcome = worker.execute_claimed_job(first_claim)  # type: ignore[arg-type]
                self.assertEqual(first_outcome["status"], "lease_lost")
                self.assertIsNotNone(reclaimed_claim)

                accepted = factory.get_job(token, factory_job["id"])
                self.assertEqual(accepted["stage"], "quality_review")
                self.assertEqual(accepted["status"], "completed")
                self.assertEqual(accepted["attempts"], 1)
                self.assertTrue(accepted["package_path"])
                accepted_package_ref = accepted["package_path"]
                self.assertEqual(put_object.call_count, 1)
                with state.transaction() as conn:
                    accepted_files = conn.execute(
                        "SELECT count(*) FROM product_files WHERE owner_id=? AND product_id=?",
                        (owner_id, product_id),
                    ).fetchone()[0]
                    accepted_deliverables = conn.execute(
                        "SELECT count(*) FROM product_deliverables WHERE owner_id=? AND product_id=?",
                        (owner_id, product_id),
                    ).fetchone()[0]
                self.assertEqual(accepted_files, 1)
                self.assertEqual(accepted_deliverables, 1)

                second_claim = reclaimed_claim
                self.assertEqual(second_claim["attempts"], 2)  # type: ignore[index]
                stale_finish_record = {
                    row["id"]: row for row in worker.list_jobs(owner_id)
                }[worker_job_id]
                self.assertEqual(stale_finish_record["status"], "leased")
                self.assertEqual(stale_finish_record["lease_id"], second_claim["lease_id"])  # type: ignore[index]
                recovered = worker.execute_claimed_job(second_claim)  # type: ignore[arg-type]

                self.assertEqual(recovered["status"], "completed")
                self.assertEqual(put_object.call_count, 1, "replay must reuse the accepted artifact, not write again")
                reconciled_factory_job = factory.get_job(token, factory_job["id"])
                self.assertEqual(reconciled_factory_job["attempts"], 1)
                self.assertEqual(reconciled_factory_job["package_path"], accepted_package_ref)
                final_worker_job = {row["id"]: row for row in worker.list_jobs(owner_id)}[worker_job_id]
                self.assertEqual(final_worker_job["status"], "completed")
                self.assertEqual(final_worker_job["attempts"], 2)
                verified = factory.verify_package(token, factory_job["id"])
                self.assertTrue(verified["verified"])
                with state.transaction() as conn:
                    final_files = conn.execute(
                        "SELECT count(*) FROM product_files WHERE owner_id=? AND product_id=?",
                        (owner_id, product_id),
                    ).fetchone()[0]
                    final_deliverables = conn.execute(
                        "SELECT count(*) FROM product_deliverables WHERE owner_id=? AND product_id=?",
                        (owner_id, product_id),
                    ).fetchone()[0]
                    stable_operations = conn.execute(
                        "SELECT count(*) FROM state_operations WHERE owner_id=? AND operation_key LIKE ?",
                        (owner_id, f"factory_{factory_job['id']}%"),
                    ).fetchone()[0]
                self.assertEqual(final_files, 1)
                self.assertEqual(final_deliverables, 1)
                self.assertEqual(stable_operations, 2)

    def test_product_build_renews_worker_and_factory_leases_while_build_runs(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _priv, clock, auth, state, token, _other_token = _setup_private_stores(tmp)
            owner_id = str(auth.profile(token)["id"])
            product_id = Products(auth, state).create(
                token,
                "Heartbeat Reconciliation Pack",
                "Synthetic content for worker and factory lease heartbeat coverage.",
                "1.0.0",
                0,
                operation_key="heartbeat_factory_product",
            )
            artifact_store = InMemoryArtifactStore()
            factory = ProductFactory(auth, state, artifact_store=artifact_store)
            _spec_engine, _spec, factory_job = approved_factory_job(
                auth,
                state,
                token,
                product_id,
                "pdf_ebook",
                operation_prefix="heartbeat_factory_spec",
                factory=factory,
            )
            worker = CloudWorker(state, artifact_store=artifact_store, clock=clock, lease_seconds=120)
            worker.ensure_schema()
            worker_job_id = worker.enqueue_job(
                owner_id,
                "product_build",
                payload={"factory_job_id": factory_job["id"]},
            )
            claim = worker.claim_next_job(now=clock(), owner_id=owner_id)
            self.assertIsNotNone(claim)
            initial_time = clock()
            build_started = threading.Event()
            continue_build = threading.Event()
            worker_heartbeat_seen = threading.Event()
            factory_heartbeat_seen = threading.Event()
            original_build = ProductFactory._build_and_qa_package
            original_worker_heartbeat = worker.heartbeat
            original_factory_heartbeat = ProductFactory._renew_build_job_lease

            def delayed_build(factory_instance: ProductFactory, *args: object, **kwargs: object):
                build_started.set()
                # Full Windows discovery can heavily constrain thread scheduling;
                # keep synchronization bounded but avoid a five-second false fail.
                if not continue_build.wait(timeout=30):
                    raise RuntimeError("timed out waiting for heartbeat assertions")
                return original_build(factory_instance, *args, **kwargs)  # type: ignore[arg-type]

            def observe_worker_heartbeat(*args: object, **kwargs: object) -> bool:
                # Read the clock first: a renewal that began before it moved used the old time.
                began = clock()
                renewed = original_worker_heartbeat(*args, **kwargs)  # type: ignore[arg-type]
                if renewed and began > initial_time:
                    worker_heartbeat_seen.set()
                return renewed

            def observe_factory_heartbeat(
                factory_instance: ProductFactory, heartbeat_token: str, job_id: str, lease_id: str
            ) -> bool:
                began = clock()
                renewed = original_factory_heartbeat(
                    factory_instance, heartbeat_token, job_id, lease_id
                )
                if renewed and began > initial_time:
                    factory_heartbeat_seen.set()
                return renewed

            with patch.object(worker, "_lease_heartbeat_interval_seconds", return_value=0.01):
                with patch("ai_earn.product_factory._FACTORY_JOB_HEARTBEAT_INTERVAL_SECONDS", 0.01):
                    with patch.object(worker, "heartbeat", side_effect=observe_worker_heartbeat):
                        with patch.object(
                            ProductFactory,
                            "_renew_build_job_lease",
                            observe_factory_heartbeat,
                        ):
                            with patch.object(ProductFactory, "_build_and_qa_package", delayed_build):
                                with ThreadPoolExecutor(max_workers=1) as pool:
                                    future = pool.submit(worker.execute_claimed_job, claim)  # type: ignore[arg-type]
                                    self.assertTrue(build_started.wait(timeout=30))
                                    clock.now = initial_time + 50
                                    self.assertTrue(worker_heartbeat_seen.wait(timeout=30))
                                    self.assertTrue(factory_heartbeat_seen.wait(timeout=30))

                                    worker_record = {
                                        row["id"]: row for row in worker.list_jobs(owner_id)
                                    }[worker_job_id]
                                    self.assertGreater(worker_record["lease_until"], initial_time + 120)
                                    with state.transaction() as conn:
                                        factory_lease = conn.execute(
                                            "SELECT leased_until FROM product_jobs WHERE id=? AND owner_id=?",
                                            (factory_job["id"], owner_id),
                                        ).fetchone()[0]
                                    self.assertGreater(factory_lease, initial_time + 120)
                                    self.assertIsNone(worker.claim_next_job(now=clock(), owner_id=owner_id))
                                    continue_build.set()
                                    outcome = future.result(timeout=30)

            self.assertEqual(outcome["status"], "completed")
            self.assertEqual(
                {row["id"]: row for row in worker.list_jobs(owner_id)}[worker_job_id]["status"],
                "completed",
            )

    def test_product_build_recovers_artifact_store_acceptance_before_factory_completion(self) -> None:
        """A crash after object-store acceptance must resume from its durable effect receipt."""
        class SimulatedProcessCrash(BaseException):
            pass

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _priv, clock, auth, state, token, _other_token = _setup_private_stores(tmp)
            owner_id = str(auth.profile(token)["id"])
            s3_client = _FakeS3Client()
            artifact_store = S3ArtifactStore(bucket="ai-earn-effect-intent", client=s3_client)
            product_id = Products(auth, state).create(
                token,
                "Interrupted Artifact Pack",
                "Synthetic content for the artifact acceptance recovery regression.",
                "1.0.0",
                0,
                operation_key="interrupted_artifact_product",
            )
            factory = ProductFactory(auth, state, artifact_store=artifact_store)
            _spec_engine, _spec, factory_job = approved_factory_job(
                auth,
                state,
                token,
                product_id,
                "pdf_ebook",
                operation_prefix="interrupted_artifact_spec",
                factory=factory,
            )
            worker = CloudWorker(state, artifact_store=artifact_store, clock=clock, lease_seconds=120)
            worker.ensure_schema()
            worker_job_id = worker.enqueue_job(
                owner_id,
                "product_build",
                payload={"factory_job_id": factory_job["id"]},
                max_attempts=3,
            )
            original_put_once = artifact_store.put_bytes_if_absent

            def accept_then_crash(owner: str, namespace: str, filename: str, data: bytes) -> bool:
                created = original_put_once(owner, namespace, filename, data)
                self.assertTrue(created)
                raise SimulatedProcessCrash("crash after object store accepted the package")

            with patch.object(s3_client, "put_object", wraps=s3_client.put_object) as put_object:
                first_claim = worker.claim_next_job(now=clock(), owner_id=owner_id)
                self.assertIsNotNone(first_claim)
                with patch.object(artifact_store, "put_bytes_if_absent", side_effect=accept_then_crash):
                    with self.assertRaises(SimulatedProcessCrash):
                        worker.execute_claimed_job(first_claim)  # type: ignore[arg-type]

                interrupted = factory.get_job(token, factory_job["id"])
                self.assertEqual(interrupted["stage"], "generating")
                self.assertEqual(interrupted["status"], "running")
                self.assertFalse(interrupted["package_path"])
                self.assertEqual(interrupted["qa_report"]["artifact_effect"]["status"], "prepared")
                self.assertEqual(len(s3_client.objects), 1)
                self.assertEqual(put_object.call_count, 1)
                with state.transaction() as conn:
                    self.assertEqual(
                        conn.execute(
                            "SELECT count(*) FROM product_files WHERE owner_id=? AND product_id=?",
                            (owner_id, product_id),
                        ).fetchone()[0],
                        0,
                    )
                    self.assertEqual(
                        conn.execute(
                            "SELECT count(*) FROM product_deliverables WHERE owner_id=? AND product_id=?",
                            (owner_id, product_id),
                        ).fetchone()[0],
                        0,
                    )

                clock.now = int(first_claim["lease_until"]) + 1  # type: ignore[index]
                self.assertEqual(worker.requeue_expired_leases(now=clock(), owner_id=owner_id), 1)
                second_claim = worker.claim_next_job(now=clock(), owner_id=owner_id)
                self.assertIsNotNone(second_claim)
                recovered = worker.execute_claimed_job(second_claim)  # type: ignore[arg-type]

                self.assertEqual(recovered["status"], "completed")
                self.assertEqual(put_object.call_count, 1, "recovery must verify and reuse the existing object")
                final_factory_job = factory.get_job(token, factory_job["id"])
                self.assertEqual(final_factory_job["stage"], "quality_review")
                self.assertEqual(final_factory_job["qa_report"]["artifact_effect"]["status"], "accepted")
                self.assertTrue(factory.verify_package(token, factory_job["id"])["verified"])
                final_worker_job = {row["id"]: row for row in worker.list_jobs(owner_id)}[worker_job_id]
                self.assertEqual(final_worker_job["status"], "completed")
                self.assertEqual(final_worker_job["attempts"], 2)
                with state.transaction() as conn:
                    self.assertEqual(
                        conn.execute(
                            "SELECT count(*) FROM product_files WHERE owner_id=? AND product_id=?",
                            (owner_id, product_id),
                        ).fetchone()[0],
                        1,
                    )
                    self.assertEqual(
                        conn.execute(
                            "SELECT count(*) FROM product_deliverables WHERE owner_id=? AND product_id=?",
                            (owner_id, product_id),
                        ).fetchone()[0],
                        1,
                    )


class TestProductFactoryArtifactEffect(unittest.TestCase):
    def test_conflicting_package_at_job_key_is_detected_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _priv, _clock, auth, state, token, _other_token = _setup_private_stores(tmp)
            owner_id = str(auth.profile(token)["id"])
            store = InMemoryArtifactStore()
            factory = ProductFactory(auth, state, artifact_store=store)
            namespace = f"{'a' * 32}/factory_jobs/{'b' * 32}"
            filename = "conflict-pack.zip"
            prior_bytes = b"previously accepted package"
            ref = store.put_bytes(owner_id, namespace, filename, prior_bytes)
            candidate_bytes = b"different package for the same factory job"

            with self.assertRaisesRegex(ProductFactoryError, "refusing to overwrite"):
                factory._put_build_package_once(
                    owner_id=owner_id,
                    namespace=namespace,
                    filename=filename,
                    package_bytes=candidate_bytes,
                    package_sha256=hashlib.sha256(candidate_bytes).hexdigest(),
                )

            self.assertEqual(store.get_bytes(owner_id, ref), prior_bytes)

    def test_concurrent_build_retries_create_one_s3_package_and_reconcile_winner(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _priv, _clock, auth, state, token, _other_token = _setup_private_stores(tmp)
            owner_id = str(auth.profile(token)["id"])
            s3_client = _FakeS3Client()
            store = S3ArtifactStore(bucket="ai-earn-write-once", client=s3_client)
            factory = ProductFactory(auth, state, artifact_store=store)
            namespace = f"{'a' * 32}/factory_jobs/{'b' * 32}"
            filename = "concurrent-pack.zip"
            package_bytes = b"same accepted bytes from both at-least-once attempts"
            package_sha256 = hashlib.sha256(package_bytes).hexdigest()
            original_exists = store.exists
            initial_checks = 0
            initial_checks_lock = threading.Lock()
            both_retries_observed_absence = threading.Barrier(2)

            def synchronized_exists(owner: str, ref: str) -> bool:
                nonlocal initial_checks
                exists = original_exists(owner, ref)
                with initial_checks_lock:
                    initial_checks += 1
                    synchronize = initial_checks <= 2
                if synchronize:
                    both_retries_observed_absence.wait(timeout=5)
                return exists

            def write_once() -> str:
                return factory._put_build_package_once(
                    owner_id=owner_id,
                    namespace=namespace,
                    filename=filename,
                    package_bytes=package_bytes,
                    package_sha256=package_sha256,
                )

            with patch.object(store, "exists", side_effect=synchronized_exists):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    refs = list(pool.map(lambda _index: write_once(), range(2)))

            self.assertEqual(refs[0], refs[1])
            self.assertEqual(s3_client.accepted_puts, 1)
            self.assertEqual(len(s3_client.objects), 1)
            self.assertEqual(store.get_bytes(owner_id, refs[0]), package_bytes)


@unittest.skipUnless(_HAS_FASTAPI, "requires optional FastAPI/httpx from requirements-cloud.txt")
class TestCloudAPIFastAPI(unittest.TestCase):
    def _build_client(self, tmp: str):
        _priv, clock, auth, state, _tok_a, _tok_b = _setup_private_stores(tmp)
        s3_client = _FakeS3Client()
        s3_store = S3ArtifactStore(bucket="ai-earn-cloud-artifacts", client=s3_client)
        worker = CloudWorker(state, artifact_store=s3_store, clock=clock)
        worker.ensure_schema()
        sec = load_cloud_security_config(
            {
                "AI_EARN_ENV": "production",
                "AI_EARN_ALLOWED_HOSTS": "testserver",
                "AI_EARN_ALLOWED_ORIGINS": "https://testserver",
            }
        )
        app = create_cloud_app(
            auth,
            state,
            artifact_store=s3_store,
            worker=worker,
            security_config=sec,
        )
        client = TestClient(app, base_url="https://testserver")
        return client, auth, state, s3_client, s3_store, worker

    def _login_session(self, client: "TestClient", username: str, password: str) -> str:
        csrf_resp = client.get("/api/v1/csrf")
        self.assertEqual(csrf_resp.status_code, 200)
        self.assertIn(f"{CSRF_COOKIE}=", csrf_resp.headers.get("set-cookie", ""))
        csrf = csrf_resp.json()["data"]["csrf_token"]
        resp = client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": password},
            headers={"Origin": "https://testserver", "X-CSRF-Token": csrf},
        )
        self.assertEqual(resp.status_code, 200)
        set_cookie = resp.headers.get("set-cookie", "")
        self.assertIn(f"{SESSION_COOKIE}=", set_cookie)
        self.assertIn("httponly", set_cookie.lower())
        self.assertIn("secure", set_cookie.lower())
        self.assertIn("samesite=strict", set_cookie.lower())
        self.assertNotIn("token", json.dumps(resp.json()))
        return csrf

    def test_security_headers_host_origin_csrf_body_limits_and_probes(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            client, _auth, _state, s3_client, _s3_store, _worker = self._build_client(tmp)

            hz = client.get("/healthz")
            self.assertEqual(hz.status_code, 200)
            for hdr, expected in SECURITY_HEADERS.items():
                self.assertEqual(hz.headers.get(hdr), expected)

            rz = client.get("/readyz")
            self.assertEqual(rz.status_code, 200)
            self.assertEqual(rz.json()["data"]["schema_version"], LATEST_SCHEMA_VERSION)

            # Fail closed when S3 dependency is unreachable (503)
            s3_client.healthy = False
            rz_fail = client.get("/readyz")
            self.assertEqual(rz_fail.status_code, 503)
            s3_client.healthy = True

            # Reject bad Host
            bad_host = client.get("/api/v1/csrf", headers={"Host": "evil.attacker.test"})
            self.assertEqual(bad_host.status_code, 403)
            self.assertEqual(bad_host.json()["error"]["code"], "host_rejected")

            # Reject missing/cross-origin Origin and missing CSRF
            csrf = client.get("/api/v1/csrf").json()["data"]["csrf_token"]
            bad_origin = client.post(
                "/api/v1/auth/login",
                json={"username": "owner_a", "password": "StrongPass!123456"},
                headers={"Origin": "https://attacker.example", "X-CSRF-Token": csrf},
            )
            self.assertEqual(bad_origin.status_code, 403)
            self.assertEqual(bad_origin.json()["error"]["code"], "origin_rejected")

            bad_csrf = client.post(
                "/api/v1/auth/login",
                json={"username": "owner_a", "password": "StrongPass!123456"},
                headers={"Origin": "https://testserver", "X-CSRF-Token": "wrong-csrf"},
            )
            self.assertEqual(bad_csrf.status_code, 403)
            self.assertEqual(bad_csrf.json()["error"]["code"], "csrf_rejected")

            # Reject oversized >16 KB JSON body
            csrf2 = self._login_session(client, "owner_a", "StrongPass!123456")
            oversized = json.dumps({"title": "x" * (MAX_BODY + 512)})
            too_big = client.post(
                "/api/v1/workspace/products",
                content=oversized,
                headers={
                    "Origin": "https://testserver",
                    "X-CSRF-Token": csrf2,
                    "Content-Type": "application/json",
                },
            )
            self.assertEqual(too_big.status_code, 413)

            # Logout clears cookie and invalidates session
            out = client.post(
                "/api/v1/auth/logout",
                json={},
                headers={"Origin": "https://testserver", "X-CSRF-Token": csrf2},
            )
            self.assertEqual(out.status_code, 200)
            self.assertEqual(client.get("/api/v1/me").status_code, 401)

    def test_cloud_api_end_to_end_s3_presign_worker_and_cross_tenant_isolation(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            client_a, auth, state, _s3c, s3_store, worker = self._build_client(tmp)
            # Separate TestClient for tenant B
            client_b = TestClient(client_a.app, base_url="https://testserver")

            csrf_a = self._login_session(client_a, "owner_a", "StrongPass!123456")
            csrf_b = self._login_session(client_b, "owner_b", "StrongPass!123456")

            headers_a = {"Origin": "https://testserver", "X-CSRF-Token": csrf_a}
            headers_b = {"Origin": "https://testserver", "X-CSRF-Token": csrf_b}

            # Tenant A creates product and factory job via Cloud API
            prod_resp = client_a.post(
                "/api/v1/workspace/products",
                json={
                    "title": "S3 SaaS Kit",
                    "description": "Cloud product pack",
                    "version": "1.0.0",
                    "price_paise": 14900,
                    "operation_key": "cprod-a-1",
                },
                headers=headers_a,
            )
            self.assertEqual(prod_resp.status_code, 201)
            prod_id = prod_resp.json()["data"]["id"]

            spec_resp = client_a.post(
                "/api/v1/workspace/product-specifications",
                json={
                    "idea": "A practical onboarding guide for teams that need repeatable employee setup.",
                    "product_type": "pdf_ebook",
                    "product_id": prod_id,
                },
                headers={**headers_a, "Idempotency-Key": "fjob-spec-create-a-1"},
            )
            self.assertEqual(spec_resp.status_code, 201, spec_resp.text)
            spec = spec_resp.json()["data"]["specification"]
            approval_resp = client_a.post(
                f"/api/v1/workspace/product-specifications/{spec['id']}/approve",
                json={"revision_id": spec["revision_id"], "content_hash": spec["content_hash"], "confirmed": True},
                headers={**headers_a, "Idempotency-Key": "fjob-spec-approve-a-1"},
            )
            self.assertEqual(approval_resp.status_code, 200, approval_resp.text)
            # Generation is gated on the owner confirming the disclosed fit.
            fit_resp = client_a.get(
                f"/api/v1/workspace/product-specifications/{spec['id']}/fit",
                headers=headers_a,
            )
            self.assertEqual(fit_resp.status_code, 200, fit_resp.text)
            disclosed = fit_resp.json()["data"]["fit"]
            blocking = [
                {"requirement_id": i["requirement_id"], "status": i["status"], "missing": i["missing"]}
                for i in disclosed["requirements"]
                if i["status"] in ("partially_supported", "unsupported")
            ]
            if blocking:
                ack_resp = client_a.post(
                    f"/api/v1/workspace/product-specifications/{spec['id']}/fit/acknowledge",
                    json={
                        "revision_id": disclosed["revision_id"],
                        "content_hash": disclosed["revision_hash"],
                        "blocking_requirements": blocking,
                        "confirmed": True,
                    },
                    headers={**headers_a, "Idempotency-Key": "fjob-spec-fit-ack-a-1"},
                )
                self.assertEqual(ack_resp.status_code, 201, ack_resp.text)
            fjob_resp = client_a.post(
                f"/api/v1/workspace/product-specifications/{spec['id']}/factory-job",
                json={"revision_id": spec["revision_id"], "content_hash": spec["content_hash"]},
                headers={**headers_a, "Idempotency-Key": "fjob-a-1"},
            )
            self.assertEqual(fjob_resp.status_code, 201, fjob_resp.text)
            fjob_id = fjob_resp.json()["data"]["job"]["id"]

            # Create proposal + approve via AI Cloud API routes
            prop_resp = client_a.post(
                "/api/v1/ai/proposals",
                json={
                    "tool_name": "publish_service",
                    "args": {"service_id": fjob_id},
                },
                headers={**headers_a, "Idempotency-Key": "cappr-a-1"},
            )
            self.assertEqual(prop_resp.status_code, 201)
            appr_id = prop_resp.json()["data"]["proposal"]["approval_id"]
            dec_resp = client_a.post(
                f"/api/v1/ai/approvals/{appr_id}/decision",
                json={"decision": "approved", "confirmed": True},
                headers={**headers_a, "Idempotency-Key": "cappr-a-1-ok"},
            )
            self.assertEqual(dec_resp.status_code, 200)

            wrong_authority = client_a.post(
                "/api/v1/worker/jobs",
                json={
                    "job_type": "product_build",
                    "payload": {"factory_job_id": fjob_id},
                    "approval_id": appr_id,
                },
                headers=headers_a,
            )
            self.assertEqual(wrong_authority.status_code, 400, wrong_authority.text)
            wjob_resp = client_a.post(
                "/api/v1/worker/jobs",
                json={"job_type": "product_build", "payload": {"factory_job_id": fjob_id}},
                headers=headers_a,
            )
            self.assertEqual(wjob_resp.status_code, 201, wjob_resp.text)

            # Worker executes build only because ProductFactory has already
            # checked the exact owner-approved specification revision.
            run_res = worker.run_once()
            self.assertEqual(run_res["processed"][0]["status"], "completed")

            # Tenant A gets presigned S3 GET URL and streamed ZIP download
            presign_resp = client_a.get(f"/api/v1/workspace/factory/jobs/{fjob_id}/download?presign=1")
            self.assertEqual(presign_resp.status_code, 200)
            self.assertIn("https://s3.example.test/ai-earn-cloud-artifacts/tenants/", presign_resp.json()["data"]["download_url"])

            dl_resp = client_a.get(f"/api/v1/workspace/factory/jobs/{fjob_id}/download")
            self.assertEqual(dl_resp.status_code, 200)
            self.assertTrue(dl_resp.content.startswith(b"PK"))

            # Cross-tenant isolation: Tenant B cannot read Tenant A's product, factory job, presigned URL, or worker jobs
            self.assertEqual(client_b.get(f"/api/v1/workspace/products/{prod_id}").status_code, 404)
            self.assertEqual(client_b.get(f"/api/v1/workspace/factory/jobs/{fjob_id}/download?presign=1").status_code, 404)
            self.assertEqual(client_b.get("/api/v1/worker/jobs").json()["data"]["items"], [])

            # Schedule creation + pause/resume check
            s_resp = client_a.post(
                "/api/v1/worker/schedules",
                json={"job_type": "opportunity_sync", "interval_seconds": 120},
                headers=headers_a,
            )
            self.assertEqual(s_resp.status_code, 201)
            sid = s_resp.json()["data"]["schedule_id"]
            self.assertEqual(client_b.post(f"/api/v1/worker/schedules/{sid}/pause", json={}, headers=headers_b).status_code, 404)
            p_resp = client_a.post(f"/api/v1/worker/schedules/{sid}/pause", json={}, headers=headers_a)
            self.assertEqual(p_resp.status_code, 200)
            self.assertEqual(p_resp.json()["data"]["schedule"]["paused"], 1)

    @unittest.skipUnless(_HAS_FASTAPI, "FastAPI/httpx not installed")
    def test_cloud_api_enforces_proxy_tls_when_configured(self) -> None:
        from fastapi.testclient import TestClient

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "priv"
            if os.name == "nt":
                from ai_earn.windows_security import create_private_directory

                create_private_directory(priv)
            else:
                priv.mkdir(mode=0o700)
            auth_store = AuthStorage(priv / "auth.sqlite3")
            state_store = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                migrate = getattr(state_store, f"migrate_to_v{ver}")
                backup_path = priv / f"before-v{ver}.sqlite3"
                migrate(backup_path, confirmed=True)
            auth_service = AuthService(auth_store)
            sec = CloudSecurityConfig(
                allowed_hosts=frozenset({"app.example.com"}),
                allowed_origins=frozenset({"https://app.example.com"}),
                require_https_cookies=True,
            )
            app = create_cloud_app(
                auth_service,
                state_store,
                artifact_store=InMemoryArtifactStore(),
                security_config=sec,
                environ={
                    "AI_EARN_ENV": "production",
                    "AI_EARN_TRUST_PROXY_TLS": "1",
                    "AI_EARN_PILOT_MODE": "closed",
                },
            )
            client = TestClient(app, base_url="http://app.example.com")
            no_tls = client.get("/api/v1/csrf", headers={"Host": "app.example.com"})
            self.assertEqual(no_tls.status_code, 403)
            self.assertEqual(no_tls.json()["error"]["code"], "tls_required")

            with_tls = client.get(
                "/api/v1/csrf",
                headers={"Host": "app.example.com", "X-Forwarded-Proto": "https"},
            )
            self.assertEqual(with_tls.status_code, 200)

    @unittest.skipUnless(_HAS_FASTAPI, "FastAPI/httpx not installed")
    def test_cloud_api_observability_endpoints_and_request_id(self) -> None:
        from fastapi.testclient import TestClient

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "priv"
            if os.name == "nt":
                from ai_earn.windows_security import create_private_directory

                create_private_directory(priv)
            else:
                priv.mkdir(mode=0o700)
            auth_store = AuthStorage(priv / "auth.sqlite3")
            state_store = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                migrate = getattr(state_store, f"migrate_to_v{ver}")
                backup_path = priv / f"before-v{ver}.sqlite3"
                migrate(backup_path, confirmed=True)
            auth_service = AuthService(auth_store)
            ops_token = "ops-telemetry-token-0123456789abcdef0123"
            sec = CloudSecurityConfig(
                allowed_hosts=frozenset({"testserver"}),
                allowed_origins=frozenset({"http://testserver"}),
                require_https_cookies=False,
            )
            app = create_cloud_app(
                auth_service,
                state_store,
                artifact_store=InMemoryArtifactStore(),
                security_config=sec,
                environ={"AI_EARN_OPS_TOKEN": ops_token},
            )
            client = TestClient(app)

            ready = client.get("/readyz")
            self.assertEqual(ready.status_code, 200)
            self.assertIn("X-Request-Id", ready.headers)
            self.assertIn("db_latency_ms", ready.json()["data"])
            self.assertTrue(ready.json()["data"]["storage_ok"])

            # Fail closed without auth or ops token
            self.assertEqual(client.get("/api/v1/ops/metrics").status_code, 401)
            self.assertEqual(client.get("/api/v1/ops/metrics.prom").status_code, 401)
            self.assertEqual(client.get("/api/v1/ops/alerts").status_code, 401)
            self.assertEqual(
                client.get("/api/v1/ops/metrics", headers={"Authorization": "Bearer wrong"}).status_code,
                401,
            )

            # Authorized via Bearer ops token
            ops_headers = {"Authorization": f"Bearer {ops_token}"}
            snap_resp = client.get("/api/v1/ops/metrics", headers=ops_headers)
            self.assertEqual(snap_resp.status_code, 200)
            snap = snap_resp.json()["data"]
            self.assertTrue(snap["live_blocked"])
            self.assertTrue(snap["health"]["db_ok"])
            self.assertGreaterEqual(snap["http"]["total_requests"], 1)

            prom_resp = client.get("/api/v1/ops/metrics.prom", headers=ops_headers)
            self.assertEqual(prom_resp.status_code, 200)
            self.assertIn("ai_earn_db_up 1", prom_resp.text)
            self.assertIn("ai_earn_http_requests_total", prom_resp.text)

            alerts_resp = client.get("/api/v1/ops/alerts", headers=ops_headers)
            self.assertEqual(alerts_resp.status_code, 200)
            self.assertEqual(alerts_resp.json()["data"]["summary"]["critical"], 0)

    @unittest.skipUnless(_HAS_FASTAPI, "FastAPI/httpx not installed")
    def test_cloud_api_pentest_boundary_regressions(self) -> None:
        from fastapi.testclient import TestClient

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "priv"
            if os.name == "nt":
                from ai_earn.windows_security import create_private_directory

                create_private_directory(priv)
            else:
                priv.mkdir(mode=0o700)
            auth_store = AuthStorage(priv / "auth.sqlite3")
            state_store = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                migrate = getattr(state_store, f"migrate_to_v{ver}")
                backup_path = priv / f"before-v{ver}.sqlite3"
                migrate(backup_path, confirmed=True)
            auth_service = AuthService(auth_store)
            sec = CloudSecurityConfig(
                allowed_hosts=frozenset({"app.example.com"}),
                allowed_origins=frozenset({"https://app.example.com"}),
                require_https_cookies=False,
                local_agents_enabled=False,
            )
            app = create_cloud_app(
                auth_service,
                state_store,
                artifact_store=InMemoryArtifactStore(),
                security_config=sec,
                environ={"AI_EARN_LOCAL_AGENTS_ENABLED": "0"},
            )
            client = TestClient(app, base_url="http://app.example.com")

            # Swagger / OpenAPI disabled
            for doc_path in ("/docs", "/redoc", "/openapi.json"):
                self.assertEqual(client.get(doc_path).status_code, 404)

            # Static path traversal / arbitrary file access rejected
            self.assertEqual(client.get("/../../etc/passwd").status_code, 404)

            # Disallowed Host rejected across endpoints
            self.assertEqual(client.get("/api/v1/csrf", headers={"Host": "evil.attacker.com"}).status_code, 403)

            # Unauthenticated access denied on protected endpoints
            for path in (
                "/api/v1/me",
                "/api/v1/dashboard/metrics",
                "/api/v1/ops/metrics",
                "/api/v1/ops/alerts",
                "/api/v1/worker/jobs",
                "/api/v1/workspace/products",
            ):
                self.assertEqual(client.get(path).status_code, 401)
            self.assertEqual(client.get("/api/v1/agents").status_code, 503)

            # Local agent kill switch fails closed
            csrf_resp = client.get("/api/v1/csrf")
            csrf = csrf_resp.json()["data"]["csrf_token"]
            self.assertEqual(
                client.post(
                    "/api/v1/agent/pair/exchange",
                    json={"pairing_code": "aep_dummy", "device_name": "laptop"},
                ).status_code,
                503,
            )

            # Cross-origin & malformed JSON & oversized payload rejected
            self.assertEqual(
                client.post(
                    "/api/v1/auth/login",
                    json={"username": "u", "password": "p"},
                    headers={"Origin": "https://evil.attacker.com", "X-CSRF-Token": csrf},
                ).status_code,
                403,
            )
            self.assertEqual(
                client.post(
                    "/api/v1/auth/login",
                    content=b"{not-json",
                    headers={"Origin": "https://app.example.com", "X-CSRF-Token": csrf, "Content-Type": "application/json"},
                ).status_code,
                400,
            )
            self.assertEqual(
                client.post(
                    "/api/v1/auth/login",
                    content=b'{"x":"' + b"a" * 20000 + b'"}',
                    headers={"Origin": "https://app.example.com", "X-CSRF-Token": csrf, "Content-Type": "application/json"},
                ).status_code,
                413,
            )


if __name__ == "__main__":
    unittest.main()
