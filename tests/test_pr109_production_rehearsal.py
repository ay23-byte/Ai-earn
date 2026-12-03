"""PR #109 tests: Phase 5 production rehearsal, worker lease recovery, S3 version recovery, concurrency & acceptance gates."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
import secrets
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from ai_earn.agent.agent_hub import LocalAgentHub
from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.cloud_api import create_cloud_app, load_cloud_security_config
from ai_earn.payment_providers import ProviderConfig, ProviderError
from ai_earn.production_readiness import evaluate as evaluate_production_readiness
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage.s3_store import S3ArtifactStore
from ai_earn.worker.cloud_worker import CloudWorker
from tools.phase5_rehearsal import run_phase5_rehearsal, verify_s3_artifact_recovery
from tools.postgres_backup_drill import verify_postgres_backup_readiness

ROOT = Path(__file__).resolve().parents[1]

try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    import uvicorn  # noqa: F401

    _HAS_CLOUD_STACK = True
except ImportError:
    _HAS_CLOUD_STACK = False


def _private_dir(base: str | Path) -> Path:
    priv = Path(base) / "private"
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(priv)
    else:
        priv.mkdir(mode=0o700, parents=True, exist_ok=True)
    return priv


class _FakeClock:
    def __init__(self, now: int = 1_800_000_000) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


class _VersionedS3Client:
    """Thread-safe in-memory S3 client supporting Bucket Versioning, DeleteMarkers, and presigned URLs."""

    def __init__(self, *, bucket: str = "ai-earn-staging", versioning_status: str = "Enabled") -> None:
        self._bucket = bucket
        self._versioning = versioning_status
        self._lock = threading.Lock()
        # key -> list of dicts {"VersionId": str, "Body": bytes | None, "IsDeleteMarker": bool, "ContentType": str}
        self._history: dict[str, list[dict[str, object]]] = {}

    def head_bucket(self, *, Bucket: str) -> dict[str, object]:
        if Bucket != self._bucket:
            raise KeyError(Bucket)
        return {}

    def get_bucket_versioning(self, *, Bucket: str) -> dict[str, object]:
        if Bucket != self._bucket:
            raise KeyError(Bucket)
        return {"Status": self._versioning} if self._versioning else {}

    def put_object(
        self,
        *,
        Bucket: str,
        Key: str,
        Body: bytes,
        ContentType: str = "application/octet-stream",
        **kwargs: object,
    ) -> dict[str, object]:
        if Bucket != self._bucket:
            raise KeyError(Bucket)
        vid = f"v-{secrets.token_hex(6)}"
        with self._lock:
            self._history.setdefault(Key, []).append(
                {"VersionId": vid, "Body": bytes(Body), "IsDeleteMarker": False, "ContentType": ContentType}
            )
        return {"VersionId": vid}

    def head_object(self, *, Bucket: str, Key: str, VersionId: str | None = None) -> dict[str, object]:
        obj = self._find(Bucket, Key, VersionId)
        return {"VersionId": obj["VersionId"], "ContentLength": len(obj["Body"])}  # type: ignore[arg-type]

    def get_object(self, *, Bucket: str, Key: str, VersionId: str | None = None) -> dict[str, object]:
        obj = self._find(Bucket, Key, VersionId)
        return {"VersionId": obj["VersionId"], "Body": io.BytesIO(obj["Body"])}  # type: ignore[arg-type]

    def delete_object(self, *, Bucket: str, Key: str) -> dict[str, object]:
        if Bucket != self._bucket:
            raise KeyError(Bucket)
        vid = f"dm-{secrets.token_hex(6)}"
        with self._lock:
            self._history.setdefault(Key, []).append(
                {"VersionId": vid, "Body": b"", "IsDeleteMarker": True, "ContentType": ""}
            )
        return {"DeleteMarker": True, "VersionId": vid}

    def list_objects_v2(self, *, Bucket: str, Prefix: str = "", **kwargs: object) -> dict[str, object]:
        if Bucket != self._bucket:
            raise KeyError(Bucket)
        contents: list[dict[str, object]] = []
        with self._lock:
            for key, versions in sorted(self._history.items()):
                if key.startswith(Prefix) and versions and not versions[-1]["IsDeleteMarker"]:
                    contents.append({"Key": key})
        return {"Contents": contents, "IsTruncated": False}

    def list_object_versions(self, *, Bucket: str, Prefix: str = "") -> dict[str, object]:
        if Bucket != self._bucket:
            raise KeyError(Bucket)
        versions_out: list[dict[str, object]] = []
        markers_out: list[dict[str, object]] = []
        with self._lock:
            for key, entries in sorted(self._history.items()):
                if not key.startswith(Prefix):
                    continue
                for idx, item in enumerate(entries):
                    rec = {"Key": key, "VersionId": item["VersionId"], "IsLatest": idx == len(entries) - 1}
                    if item["IsDeleteMarker"]:
                        markers_out.append(rec)
                    else:
                        versions_out.append(rec)
        return {"Versions": versions_out, "DeleteMarkers": markers_out}

    def delete_objects(self, *, Bucket: str, Delete: dict[str, object]) -> dict[str, object]:
        if Bucket != self._bucket:
            raise KeyError(Bucket)
        objs = Delete.get("Objects") or []
        with self._lock:
            for item in objs:  # type: ignore[attr-defined]
                key = str(item["Key"])
                vid = item.get("VersionId")
                if vid is None:
                    self._history.pop(key, None)
                else:
                    entries = self._history.get(key, [])
                    self._history[key] = [e for e in entries if e["VersionId"] != vid]
                    if not self._history[key]:
                        self._history.pop(key, None)
        return {"Deleted": objs}

    def generate_presigned_url(
        self, ClientMethod: str, Params: dict[str, object], ExpiresIn: int = 300
    ) -> str:
        return f"https://s3.staging.invalid/{Params['Bucket']}/{Params['Key']}?expires={ExpiresIn}"

    def _find(self, bucket: str, key: str, version_id: str | None) -> dict[str, object]:
        if bucket != self._bucket:
            raise KeyError(bucket)
        with self._lock:
            entries = list(self._history.get(key) or [])
        if not entries:
            raise KeyError(key)
        if version_id is None:
            latest = entries[-1]
            if latest["IsDeleteMarker"]:
                raise KeyError(f"Deleted: {key}")
            return latest
        for item in entries:
            if item["VersionId"] == version_id and not item["IsDeleteMarker"]:
                return item
        raise KeyError(f"Version not found: {key}@{version_id}")


class TestPhase5DocsAndReadinessGates(unittest.TestCase):
    def test_staging_infra_and_pitr_drill_hardening(self) -> None:
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        compose = (ROOT / "docker-compose.staging.yml").read_text(encoding="utf-8")
        staging_wf = (ROOT / ".github" / "workflows" / "cloud_staging.yml").read_text(encoding="utf-8")

        self.assertIn("postgresql-client", dockerfile)
        self.assertIn("USER 10001:10001", dockerfile)
        self.assertIn("archive_mode=on", compose)
        self.assertIn("put_bucket_versioning", compose)
        self.assertIn("tools.phase5_rehearsal", staging_wf)
        self.assertIn("--full-restore-drill --require-archive-mode", staging_wf)

    def test_phase5_acceptance_and_ops_docs_complete_and_live_blocked(self) -> None:
        report_doc = (ROOT / "docs" / "PHASE_5_ACCEPTANCE_REPORT.md").read_text(encoding="utf-8")
        readiness_doc = (ROOT / "docs" / "PRODUCTION_READINESS.md").read_text(encoding="utf-8")
        backup_doc = (ROOT / "docs" / "BACKUP_AND_RECOVERY.md").read_text(encoding="utf-8")
        runbook_doc = (ROOT / "docs" / "OPERATIONAL_RUNBOOKS.md").read_text(encoding="utf-8")

        self.assertIn("PR #109", report_doc)
        self.assertIn("windows-latest", report_doc)
        self.assertIn("verify_s3_artifact_recovery", report_doc)
        self.assertIn("live_blocked: true", report_doc)
        self.assertIn("PHASE_5_ACCEPTANCE_REPORT.md", readiness_doc)
        self.assertIn("--require-archive-mode", backup_doc)
        self.assertIn("Runbook 11", runbook_doc)

        with self.assertRaises(ProviderError):
            ProviderConfig(provider="razorpay", mode="live", webhook_secret=b"x" * 32)
        readiness = evaluate_production_readiness({})
        self.assertTrue(readiness["production_ready"])
        self.assertTrue(readiness["live_blocked"])
        self.assertFalse(readiness["live_ready"])

    def test_postgres_connection_adapter_normalizes_bool_params_to_int(self) -> None:
        from ai_earn.finance import _verified
        from ai_earn.storage.postgres_backend import PostgresConnectionAdapter

        captured: list[tuple[str, tuple[object, ...]]] = []

        class _RawPG:
            def execute(self, sql: str, params: tuple[object, ...]) -> object:
                captured.append((sql, params))
                return object()

        adapter = PostgresConnectionAdapter(_RawPG())
        adapter.execute("UPDATE fee_records SET verified=? WHERE id=?", (True, "abc"))
        self.assertEqual(captured[0][1], (1, "abc"))
        self.assertIs(type(captured[0][1][0]), int)
        self.assertIs(type(_verified(True)), int)
        self.assertEqual(_verified(True), 1)
        self.assertEqual(_verified(False), 0)


class TestWorkerCrashRecoveryAndS3Versioning(unittest.TestCase):
    def test_worker_expired_lease_recovery_and_stale_fence(self) -> None:
        clock = _FakeClock(1_800_000_000)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            priv = _private_dir(td)
            with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                auth = AuthService(AuthStorage(priv / "auth.sqlite3"), clock=clock)
                auth.register("owner1", "StrongPass!123456")
                tok = auth.login("owner1", "StrongPass!123456")
                owner_id = str(auth.profile(tok)["id"])
            state = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
            for v in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(state, f"migrate_to_v{v}")(priv / f"before-v{v}.sqlite3", confirmed=True)
            state = StateStorage(priv / "state.sqlite3")

            worker_a = CloudWorker(state, clock=clock, lease_seconds=30)
            worker_b = CloudWorker(state, clock=clock, lease_seconds=30)
            worker_a.ensure_schema(apply_rls=False)

            job_id = worker_a.enqueue_job(owner_id, "opportunity_sync", max_attempts=2)
            claimed_1 = worker_a.claim_next_job(now=clock.now)
            assert claimed_1 is not None
            lease_1 = str(claimed_1["lease_id"])
            self.assertEqual(claimed_1["attempts"], 1)

            # Before lease expiration, Worker B must not steal the active lease
            clock.now += 15
            self.assertIsNone(worker_b.claim_next_job(now=clock.now))

            # Simulate Worker A crash; past lease_until, Worker B recovers and claims a fresh lease
            clock.now += 20
            claimed_2 = worker_b.claim_next_job(now=clock.now)
            assert claimed_2 is not None
            self.assertEqual(claimed_2["id"], job_id)
            lease_2 = str(claimed_2["lease_id"])
            self.assertNotEqual(lease_1, lease_2)
            self.assertEqual(claimed_2["attempts"], 2)

            # Stale Worker A wakes up with expired lease_1 -> heartbeat & fenced completion both rejected
            self.assertFalse(worker_a.heartbeat(job_id, owner_id, lease_1, now=clock.now))
            self.assertFalse(
                worker_a._finish_job_fenced(
                    job_id=job_id,
                    owner_id=owner_id,
                    lease_id=lease_1,
                    schedule_id=None,
                    status="completed",
                    failure_class="none",
                    error_detail="",
                    result={"stale": True},
                )
            )

            # Worker B finishes cleanly with lease_2
            outcome = worker_b.execute_claimed_job(claimed_2)
            self.assertEqual(outcome["status"], "completed")

            # Exhausted max_attempts after repeated crashes fails closed instead of looping forever
            job2_id = worker_a.enqueue_job(owner_id, "opportunity_sync", max_attempts=1)
            c2 = worker_a.claim_next_job(now=clock.now)
            assert c2 is not None
            clock.now += 40
            self.assertIsNone(worker_b.claim_next_job(now=clock.now))
            jobs = {j["id"]: j for j in worker_b.list_jobs(owner_id)}
            self.assertEqual(jobs[job2_id]["status"], "failed")
            self.assertIn("expired", jobs[job2_id]["error_detail"])

    def test_multi_worker_concurrent_claim_and_completion(self) -> None:
        clock = _FakeClock(1_800_000_000)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            priv = _private_dir(td)
            with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                auth = AuthService(AuthStorage(priv / "auth.sqlite3"), clock=clock)
                auth.register("conc_a", "StrongPass!123456")
                auth.register("conc_b", "StrongPass!123456")
                owner_a = str(auth.profile(auth.login("conc_a", "StrongPass!123456"))["id"])
                owner_b = str(auth.profile(auth.login("conc_b", "StrongPass!123456"))["id"])
            state = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
            for v in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(state, f"migrate_to_v{v}")(priv / f"before-v{v}.sqlite3", confirmed=True)
            state = StateStorage(priv / "state.sqlite3")

            seeder = CloudWorker(state, clock=clock, lease_seconds=60)
            seeder.ensure_schema(apply_rls=False)
            job_ids = [
                seeder.enqueue_job(owner_a if i % 2 == 0 else owner_b, "opportunity_sync")
                for i in range(10)
            ]

            def _worker_drain(_idx: int) -> list[str]:
                worker = CloudWorker(state, clock=clock, lease_seconds=60)
                completed_here: list[str] = []
                while True:
                    claimed = worker.claim_next_job(now=clock.now)
                    if claimed is None:
                        break
                    res = worker.execute_claimed_job(claimed)
                    if res["status"] == "completed":
                        completed_here.append(str(claimed["id"]))
                return completed_here

            with ThreadPoolExecutor(max_workers=4) as pool:
                per_worker = list(pool.map(_worker_drain, range(4)))

            all_completed = [jid for sub in per_worker for jid in sub]
            self.assertEqual(len(all_completed), 10)
            self.assertEqual(set(all_completed), set(job_ids))

    def test_s3_versioned_artifact_recovery_drill_and_fail_closed(self) -> None:
        client = _VersionedS3Client(bucket="ai-earn-staging", versioning_status="Enabled")
        report = verify_s3_artifact_recovery(client, "ai-earn-staging")
        self.assertTrue(report["ok"])
        self.assertEqual(report["versioning"], "Enabled")
        self.assertEqual(len(report["sha256"]), 64)

        # Unversioned bucket must fail closed
        unversioned = _VersionedS3Client(bucket="ai-earn-staging", versioning_status="")
        with self.assertRaises(RuntimeError):
            verify_s3_artifact_recovery(unversioned, "ai-earn-staging")

        # S3ArtifactStore owner isolation + GDPR purge preserves other owner's artifacts
        store = S3ArtifactStore(bucket="ai-earn-staging", client=client, server_side_encryption="AES256")
        ref_a = store.put_bytes("a" * 32, "factory", "kit-a.zip", b"PK\x03\x04A")
        ref_b = store.put_bytes("b" * 32, "factory", "kit-b.zip", b"PK\x03\x04B")
        self.assertEqual(store.delete_owner_prefix("a" * 32), 1)
        self.assertFalse(store.exists("a" * 32, ref_a))
        self.assertTrue(store.exists("b" * 32, ref_b))


@unittest.skipUnless(_HAS_CLOUD_STACK, "requires fastapi, uvicorn, and httpx from requirements-cloud.txt")
class TestPhase5EndToEndLiveHTTPRehearsal(unittest.TestCase):
    def test_live_http_end_to_end_business_workflow_concurrency_and_s3_recovery(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            priv = _private_dir(td)
            with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                auth = AuthService(AuthStorage(priv / "auth.sqlite3"))
                state = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
                for v in range(2, LATEST_SCHEMA_VERSION + 1):
                    getattr(state, f"migrate_to_v{v}")(priv / f"before-v{v}.sqlite3", confirmed=True)
                state = StateStorage(priv / "state.sqlite3")

                s3_client = _VersionedS3Client(bucket="ai-earn-staging", versioning_status="Enabled")
                artifact_store = S3ArtifactStore(
                    bucket="ai-earn-staging",
                    client=s3_client,
                    server_side_encryption="AES256",
                )
                worker = CloudWorker(state, artifact_store=artifact_store, poll_interval_seconds=0.15)
                worker.ensure_schema(apply_rls=False)
                agent_hub = LocalAgentHub(state)
                agent_hub.ensure_schema(apply_rls=False)

                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.bind(("127.0.0.1", 0))
                port = int(sock.getsockname()[1])
                sock.close()

                sec = load_cloud_security_config(
                    {
                        "AI_EARN_ENV": "test",
                        "AI_EARN_ALLOWED_HOSTS": "127.0.0.1,localhost",
                        "AI_EARN_ALLOWED_ORIGINS": f"http://127.0.0.1:{port}",
                        "AI_EARN_ALLOW_INSECURE_HTTP_COOKIES": "1",
                    }
                )
                app = create_cloud_app(
                    auth,
                    state,
                    artifact_store=artifact_store,
                    worker=worker,
                    agent_hub=agent_hub,
                    security_config=sec,
                )

                config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
                server = uvicorn.Server(config)
                server_thread = threading.Thread(target=server.run, daemon=True)
                server_thread.start()
                worker.start()
                try:
                    deadline = time.time() + 10.0
                    while not server.started and time.time() < deadline:
                        time.sleep(0.05)
                    self.assertTrue(server.started, "Uvicorn test server failed to start.")

                    with patch.dict("sys.modules", {"boto3": _FakeBotoModule(s3_client)}):
                        report = run_phase5_rehearsal(
                            f"http://127.0.0.1:{port}",
                            s3_bucket="ai-earn-staging",
                            concurrent_requests=6,
                        )
                    self.assertTrue(report["ok"])
                    self.assertEqual(report["concurrent_products_created"], 6)
                    self.assertTrue(report["s3_recovery"]["ok"])
                finally:
                    worker.stop(timeout=2.0)
                    server.should_exit = True
                    server_thread.join(timeout=5.0)


class _FakeBotoModule:
    def __init__(self, client: object) -> None:
        self._client = client

    def client(self, service: str, **kwargs: object) -> object:
        assert service == "s3"
        return self._client


@unittest.skipUnless(
    bool(os.environ.get("AI_EARN_POSTGRES_DSN")),
    "requires live PostgreSQL DSN in AI_EARN_POSTGRES_DSN",
)
class TestPostgresRealConcurrencyAndPITR(unittest.TestCase):
    def test_postgres_skip_locked_worker_contention_and_lease_recovery(self) -> None:
        from ai_earn.cloud_api.runtime import run_cloud_migrations
        from ai_earn.storage.postgres_backend import PostgresAuthStorage, PostgresStateStorage

        admin_dsn = os.environ["AI_EARN_POSTGRES_DSN"]
        app_dsn = os.environ.get("AI_EARN_POSTGRES_APP_DSN", "").strip() or admin_dsn
        run_cloud_migrations(
            {
                "AI_EARN_STORAGE_BACKEND": "postgres",
                "AI_EARN_POSTGRES_ADMIN_DSN": admin_dsn,
                "AI_EARN_POSTGRES_DSN": app_dsn,
                "AI_EARN_POSTGRES_APP_ROLE": "ai_earn_app" if app_dsn != admin_dsn else "",
            }
        )

        clock = _FakeClock(1_800_000_000)
        auth = AuthService(PostgresAuthStorage(dsn=app_dsn, use_pool=False), clock=clock)
        state = PostgresStateStorage(dsn=app_dsn, admin_dsn=admin_dsn, use_pool=False)
        suffix = secrets.token_hex(4)
        with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
            auth.register(f"pg_a_{suffix}", "StrongPass!123456")
            auth.register(f"pg_b_{suffix}", "StrongPass!123456")
            owner_a = str(auth.profile(auth.login(f"pg_a_{suffix}", "StrongPass!123456"))["id"])
            owner_b = str(auth.profile(auth.login(f"pg_b_{suffix}", "StrongPass!123456"))["id"])

        seeder = CloudWorker(state, clock=clock, lease_seconds=30)
        job_ids = [
            seeder.enqueue_job(owner_a if i % 2 == 0 else owner_b, "opportunity_sync")
            for i in range(8)
        ]

        # 4 concurrent CloudWorkers competing on real PostgreSQL FOR UPDATE SKIP LOCKED
        def _drain(_idx: int) -> list[str]:
            w_state = PostgresStateStorage(dsn=app_dsn, admin_dsn=admin_dsn, use_pool=False)
            worker = CloudWorker(w_state, clock=clock, lease_seconds=30)
            done: list[str] = []
            try:
                while True:
                    claimed = worker.claim_next_job(now=clock.now)
                    if claimed is None:
                        break
                    res = worker.execute_claimed_job(claimed)
                    if res["status"] == "completed":
                        done.append(str(claimed["id"]))
            finally:
                w_state.close()
            return done

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_drain, range(4)))
        flat = [jid for sub in results for jid in sub]
        self.assertEqual(len(flat), 8)
        self.assertEqual(set(flat), set(job_ids))

        # Crash & expired-lease recovery via ai_earn_claim_next_worker_job on real PostgreSQL
        crash_job = seeder.enqueue_job(owner_a, "opportunity_sync", max_attempts=2)
        c1 = seeder.claim_next_job(now=clock.now)
        assert c1 is not None and c1["id"] == crash_job
        clock.now += 40
        c2 = seeder.claim_next_job(now=clock.now)
        assert c2 is not None and c2["id"] == crash_job
        self.assertNotEqual(c1["lease_id"], c2["lease_id"])
        self.assertEqual(seeder.execute_claimed_job(c2)["status"], "completed")

        # Verify RLS readiness includes worker_jobs and local_agents tables
        psycopg = __import__("psycopg")
        with psycopg.connect(admin_dsn) as conn:
            readiness = verify_postgres_backup_readiness(conn, require_archive_mode=False)
            self.assertEqual(readiness["schema_version"], LATEST_SCHEMA_VERSION)
            self.assertEqual(readiness["missing_rls_tables"], [])

        state.close()
        auth.storage.close()


if __name__ == "__main__":
    unittest.main()
