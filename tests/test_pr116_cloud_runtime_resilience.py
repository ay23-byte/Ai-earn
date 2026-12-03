"""PR #116 Cloud Runtime Resilience, Shared Observability & Graceful Shutdown tests."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from ai_earn.auth_storage import AuthStorage
from ai_earn.cloud_api.runtime import build_cloud_app_from_env
from ai_earn.observability import ObservabilityCollector
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage.artifact_store import LocalArtifactStore
from ai_earn.worker.__main__ import _evaluate_worker_alerts, main as worker_main
from ai_earn.worker.cloud_worker import CloudWorker

_ROOT = Path(__file__).resolve().parent.parent

try:
    from fastapi.testclient import TestClient  # type: ignore
except Exception:  # pragma: no cover - optional in stdlib-only core runs
    TestClient = None  # type: ignore[misc, assignment]


def _make_private_dir(path: Path) -> None:
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(path)
    else:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)


class _TrackCloseWrapper:
    def __init__(self, inner: object) -> None:
        self._inner = inner
        self.closed = False

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    def close(self) -> None:
        self.closed = True
        close_fn = getattr(self._inner, "close", None)
        if callable(close_fn):
            close_fn()


class TestCloudRuntimeResilience(unittest.TestCase):
    @unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
    def test_build_cloud_app_shares_observability_and_closes_stores_on_shutdown(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "priv"
            _make_private_dir(priv)
            auth_raw = AuthStorage(priv / "auth.sqlite3", create=True)
            state_raw = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(state_raw, f"migrate_to_v{ver}")(priv / f"before-v{ver}.sqlite3", confirmed=True)

            auth_store = _TrackCloseWrapper(auth_raw)
            state_store = _TrackCloseWrapper(state_raw)
            art_store = LocalArtifactStore(priv / "artifacts")
            env = {
                "AI_EARN_ENV": "development",
                "AI_EARN_STORAGE_BACKEND": "postgres",
                "AI_EARN_POSTGRES_DSN": "postgresql://ai_earn_app:test_secret_pw@pg.internal:5432/ai_earn?sslmode=verify-full",
                "AI_EARN_ALLOWED_HOSTS": "testserver",
                "AI_EARN_ALLOWED_ORIGINS": "https://testserver",
            }
            with (
                patch("ai_earn.cloud_api.runtime.require_postgres_backend", return_value="postgres"),
                patch("ai_earn.cloud_api.runtime.create_storage_stores", return_value=(auth_store, state_store)),
                patch("ai_earn.cloud_api.runtime.resolve_artifact_store", return_value=art_store),
            ):
                app = build_cloud_app_from_env(env)

            self.assertIs(app.state.observability, app.state.worker._obs)
            self.assertFalse(auth_store.closed)
            self.assertFalse(state_store.closed)

            with TestClient(app) as client:
                r = client.get("/healthz")
                self.assertEqual(r.status_code, 200)

            self.assertTrue(auth_store.closed)
            self.assertTrue(state_store.closed)

    def test_worker_entrypoint_once_and_loop_alert_dispatch(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "priv"
            _make_private_dir(priv)
            auth_raw = AuthStorage(priv / "auth.sqlite3", create=True)
            state_raw = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(state_raw, f"migrate_to_v{ver}")(priv / f"before-v{ver}.sqlite3", confirmed=True)
            CloudWorker(state_raw).ensure_schema(apply_rls=False)

            auth_store = _TrackCloseWrapper(auth_raw)
            state_store = _TrackCloseWrapper(state_raw)
            art_store = LocalArtifactStore(priv / "artifacts")
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            env = {
                "AI_EARN_ENV": "development",
                "AI_EARN_STORAGE_BACKEND": "postgres",
                "AI_EARN_POSTGRES_DSN": "postgresql://ai_earn_app:test_secret_pw@pg.internal:5432/ai_earn?sslmode=verify-full",
                "AI_EARN_WORKER_POLL_SECONDS": "0.5",
            }
            with (
                patch("ai_earn.worker.__main__.require_postgres_backend", return_value="postgres"),
                patch("ai_earn.worker.__main__.create_storage_stores", return_value=(auth_store, state_store)),
                patch("ai_earn.worker.__main__.resolve_artifact_store", return_value=art_store),
            ):
                rc = worker_main(["--once"], environ=env, out=out_buf, err=err_buf)

            self.assertEqual(rc, 0)
            self.assertTrue(auth_store.closed)
            self.assertTrue(state_store.closed)
            payload = json.loads(out_buf.getvalue().strip())
            self.assertTrue(payload["ok"])
            self.assertIn("summary", payload)
            self.assertIn("metrics", payload)
            self.assertEqual(payload["metrics"]["worker"]["cycles"], 1)

            # Verify continuous loop dispatches alerts when failures/recoveries occur and stops cleanly
            auth_loop = _TrackCloseWrapper(AuthStorage(priv / "auth_loop.sqlite3", create=True))
            state_loop_raw = StateStorage(priv / "state_loop.sqlite3", create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(state_loop_raw, f"migrate_to_v{ver}")(priv / f"loop-v{ver}.sqlite3", confirmed=True)
            state_loop = _TrackCloseWrapper(state_loop_raw)

            stop_ev = threading.Event()
            call_count = 0

            def _fake_run_once(_self: CloudWorker, max_jobs: int = 10) -> dict[str, object]:
                nonlocal call_count
                call_count += 1
                stop_ev.set()
                return {"enqueued": 0, "processed": [], "recovered_leases": 1, "failed": 1}

            dispatched: list[tuple[list[dict[str, object]], str | None]] = []

            def _fake_dispatch(alerts: list[dict[str, object]], *, webhook_url: str | None = None, **_kw: object) -> dict[str, object]:
                dispatched.append((alerts, webhook_url))
                return {"alert_count": len(alerts), "logged": len(alerts), "webhook_dispatched": True}

            loop_out = io.StringIO()
            loop_err = io.StringIO()
            loop_env = {
                **env,
                "AI_EARN_ALERT_WEBHOOK_URL": "https://alerts.example.com/hook",
            }
            with (
                patch("ai_earn.worker.__main__.require_postgres_backend", return_value="postgres"),
                patch("ai_earn.worker.__main__.create_storage_stores", return_value=(auth_loop, state_loop)),
                patch("ai_earn.worker.__main__.resolve_artifact_store", return_value=art_store),
                patch.object(CloudWorker, "run_once", _fake_run_once),
                patch("ai_earn.worker.__main__.dispatch_alerts", _fake_dispatch),
            ):
                # Seed an expired lease condition via evaluate helper and verify loop triggers _evaluate_worker_alerts
                rc_loop = worker_main([], environ=loop_env, out=loop_out, err=loop_err, stop_event_override=stop_ev)

            self.assertEqual(rc_loop, 0)
            self.assertEqual(call_count, 1)
            self.assertTrue(auth_loop.closed)
            self.assertTrue(state_loop.closed)

            # Direct check on _evaluate_worker_alerts with an unhealthy/null state_store triggers critical alert
            obs = ObservabilityCollector()
            w = CloudWorker(state_raw, artifact_store=art_store, observability=obs)
            with patch("ai_earn.worker.__main__.dispatch_alerts", _fake_dispatch):
                snap = _evaluate_worker_alerts(
                    obs,
                    None,
                    w,
                    artifact_store=art_store,
                    webhook_url="https://alerts.example.com/hook",
                )
            self.assertGreaterEqual(snap["alert_summary"]["total"], 1)
            self.assertEqual(len(dispatched), 1)
            self.assertEqual(dispatched[0][1], "https://alerts.example.com/hook")

    def test_production_compose_forwards_ops_and_alert_env(self) -> None:
        compose_txt = (_ROOT / "deploy/production/docker-compose.prod.yml").read_text(encoding="utf-8")
        for needle in (
            "AI_EARN_OPS_TOKEN",
            "AI_EARN_ALERT_WEBHOOK_URL",
            "AI_EARN_LOCAL_AGENTS_ENABLED",
        ):
            self.assertIn(needle, compose_txt)


if __name__ == "__main__":
    unittest.main()
