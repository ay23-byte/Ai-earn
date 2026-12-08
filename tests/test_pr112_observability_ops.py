"""PR #112 tests: Observability, structured logging, metrics, cost visibility, alerts & ops CLI."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from ai_earn.auth_storage import AuthStorage
from ai_earn.observability import (
    AlertThresholds,
    ObservabilityCollector,
    dispatch_alerts,
)
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.structured_logging import StructuredLogger, sanitize_route_label
from ai_earn.worker.cloud_worker import CloudWorker
from tools.ops_status import evaluate_ops_status, main as ops_status_main


class _HealthyArtifactStore:
    def healthcheck(self) -> bool:
        return True


class _UnhealthyArtifactStore:
    def healthcheck(self) -> bool:
        return False


def _make_migrated_state_store(priv: Path) -> StateStorage:
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(priv)
    else:
        priv.mkdir(mode=0o700, parents=True, exist_ok=True)
    store = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
    for ver in range(2, LATEST_SCHEMA_VERSION + 1):
        migrate = getattr(store, f"migrate_to_v{ver}")
        migrate(priv / f"before-v{ver}.sqlite3", confirmed=True)
    return store


class TestObservabilityAndOps(unittest.TestCase):
    def test_default_5xx_alert_threshold_matches_pilot_slo(self) -> None:
        thresholds = AlertThresholds()
        self.assertEqual(thresholds.max_5xx_rate, 0.01)
        snapshot = {
            "health": {"db_ok": True, "storage_configured": False},
            "http": {"total_requests": 100, "error_5xx_rate": 0.02, "p95_ms": 1000.0},
            "queue": {"available": False},
        }
        alerts = ObservabilityCollector().evaluate_alerts(snapshot)
        five_xx = next(alert for alert in alerts if alert["id"] == "http_5xx_rate_high")
        self.assertEqual(five_xx["threshold"], 0.01)

        snapshot["http"]["error_5xx_rate"] = 0.01
        alerts_at_limit = ObservabilityCollector().evaluate_alerts(snapshot)
        self.assertNotIn("http_5xx_rate_high", {alert["id"] for alert in alerts_at_limit})

        snapshot["http"].update(error_5xx_rate=0.0, p95_ms=1499.0)
        latency_ok = ObservabilityCollector().evaluate_alerts(snapshot)
        self.assertNotIn("http_p95_latency_high", {alert["id"] for alert in latency_ok})
        snapshot["http"]["p95_ms"] = 1500.0
        latency_at_limit = ObservabilityCollector().evaluate_alerts(snapshot)
        self.assertIn("http_p95_latency_high", {alert["id"] for alert in latency_at_limit})

    def test_structured_logging_redacts_secrets_and_normalizes_routes(self) -> None:
        buf = io.StringIO()
        logger = StructuredLogger(stream=buf)
        logger.info(
            "http_request",
            message="GET /api/v1/workspace/products/:id -> 200",
            request_id="req_abc12345",
            fields={
                "method": "GET",
                "route": sanitize_route_label("/api/v1/workspace/products/0123456789abcdef0123456789abcdef"),
                "status_code": 200,
                "latency_ms": 12.5,
                "dsn": "postgresql://user:supersecret@db.internal/app",
                "authorization": "Bearer topsecret",
                "cookie": "session=secret",
                "db_path": "/var/lib/ai_earn/state.sqlite3",
            },
        )
        entry = json.loads(buf.getvalue().strip())
        self.assertEqual(entry["event"], "http_request")
        self.assertEqual(entry["request_id"], "req_abc12345")
        self.assertEqual(entry["fields"]["route"], "/api/v1/workspace/products/:id")
        self.assertEqual(entry["fields"]["latency_ms"], 12.5)
        self.assertNotIn("supersecret", buf.getvalue())
        self.assertNotIn("topsecret", buf.getvalue())
        self.assertNotIn("state.sqlite3", buf.getvalue())
        self.assertTrue(str(entry["fields"]["dsn"]).startswith("[REDACTED]"))
        self.assertTrue(str(entry["fields"]["authorization"]).startswith("[REDACTED]"))
        self.assertTrue(str(entry["fields"]["cookie"]).startswith("[REDACTED]"))
        self.assertTrue(str(entry["fields"]["db_path"]).startswith("[REDACTED]"))
        self.assertEqual(
            sanitize_route_label("/api/v1/agents/aep_secret123/revoke?foo=bar"),
            "/api/v1/agents/:id/revoke",
        )

    def test_metrics_latency_percentiles_costs_and_alerts(self) -> None:
        buf = io.StringIO()
        obs = ObservabilityCollector(logger=StructuredLogger(stream=buf))
        for lat in (10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 1500.0, 2000.0):
            obs.record_http_request("GET", "/api/v1/workspace/products/abcdef0123456789abcdef0123456789", 200, lat)
        for _ in range(10):
            obs.record_http_request("POST", "/api/v1/auth/login", 500, 15.0)
        obs.record_cost_event("s3_put_bytes", units=4096, estimated_paise=12)
        obs.record_cost_event("connector_calls", units=3, estimated_paise=5)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = _make_migrated_state_store(Path(tmp) / "priv")
            worker = CloudWorker(store, observability=obs)
            worker.ensure_schema(apply_rls=False)
            owner = "a" * 32
            worker.enqueue_job(owner, "opportunity_sync")
            with store.transaction() as conn:
                conn.execute(
                    "INSERT INTO ai_token_usage(id, owner_id, provider, model, prompt_tokens, completion_tokens, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    ("b" * 32, owner, "openai", "gpt-5-mini", 1200, 300, 1700000000),
                )

            snap = obs.snapshot(
                store,
                queue_storage=worker._worker_store,
                artifact_store=_HealthyArtifactStore(),
                thresholds=AlertThresholds(
                    max_5xx_rate=0.05,
                    min_5xx_samples=10,
                    max_p95_latency_ms=100.0,
                    max_queue_depth=0,
                ),
                log_alerts=True,
            )
            self.assertTrue(snap["live_blocked"])
            self.assertTrue(snap["health"]["db_ok"])
            self.assertTrue(snap["health"]["storage_ok"])
            self.assertEqual(snap["http"]["total_requests"], 20)
            self.assertEqual(snap["http"]["status_5xx"], 10)
            self.assertGreater(snap["http"]["p95_ms"], 100.0)
            self.assertEqual(snap["queue"]["queued"], 1)
            self.assertEqual(snap["costs"]["cost_basis"], "local_telemetry")
            self.assertTrue(snap["costs"]["estimated_only"])
            self.assertEqual(snap["costs"]["total_estimated_paise"], 17)
            self.assertEqual(snap["costs"]["db_ai_usage"]["prompt_tokens"], 1200)
            self.assertEqual(snap["costs"]["db_ai_usage"]["completion_tokens"], 300)

            alert_ids = {a["id"] for a in snap["alerts"]}
            self.assertIn("http_5xx_rate_high", alert_ids)
            self.assertIn("http_p95_latency_high", alert_ids)
            self.assertIn("worker_queue_backlog", alert_ids)
            prom = obs.to_prometheus_text(snap)
            self.assertIn("ai_earn_db_up 1", prom)
            self.assertIn("ai_earn_estimated_cost_paise 17", prom)

            degraded = obs.snapshot(store, artifact_store=_UnhealthyArtifactStore())
            self.assertFalse(degraded["health"]["ok"])
            self.assertIn("storage_unavailable", {a["id"] for a in degraded["alerts"]})

    def test_worker_observability_and_expired_lease_alert(self) -> None:
        obs = ObservabilityCollector()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = _make_migrated_state_store(Path(tmp) / "priv")
            now_box = [1700000000]
            worker = CloudWorker(store, clock=lambda: float(now_box[0]), lease_seconds=60, observability=obs)
            worker.ensure_schema(apply_rls=False)
            owner = "c" * 32
            worker.enqueue_job(owner, "opportunity_sync")
            claimed = worker.claim_next_job(now=now_box[0], owner_id=owner)
            self.assertIsNotNone(claimed)

            # Simulate expired lease before recovery
            now_box[0] += 120
            snap_expired = worker.collect_metrics(now=now_box[0])
            self.assertEqual(snap_expired["queue"]["expired_leases"], 1)
            self.assertIn("worker_expired_leases_detected", {a["id"] for a in snap_expired["alerts"]})

            recovered = worker.requeue_expired_leases(now=now_box[0], owner_id=owner)
            self.assertEqual(recovered, 1)
            outcome = worker.run_once(now=now_box[0], owner_id=owner)
            self.assertEqual(len(outcome["processed"]), 1)
            self.assertEqual(outcome["processed"][0]["status"], "completed")
            snap_after = worker.collect_metrics(now=now_box[0])
            self.assertEqual(snap_after["worker"]["completed_total"], 1)
            self.assertEqual(snap_after["queue"]["expired_leases"], 0)

    def test_dispatch_alerts_rejects_insecure_webhook_and_delivers_when_valid(self) -> None:
        alerts = [{"id": "db_unavailable", "severity": "critical", "metric": "health.db_ok", "summary": "DB down"}]
        rejected = dispatch_alerts(alerts, webhook_url="http://alerts.example.com/hook")
        self.assertFalse(rejected["webhook_dispatched"])
        self.assertIn("https://", str(rejected["webhook_error"]))

        received: list[dict[str, object]] = []

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                received.append(json.loads(self.rfile.read(length).decode("utf-8")))
                self.send_response(200)
                self.end_headers()

            def log_message(self, _format: str, *_args: object) -> None:
                return

        srv = HTTPServer(("127.0.0.1", 0), _Handler)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/webhook"
            ok = dispatch_alerts(alerts, webhook_url=url, allow_insecure_http_for_test=True)
            self.assertTrue(ok["webhook_dispatched"])
            self.assertEqual(received[0]["count"], 1)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_ops_status_cli_and_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "priv"
            _make_migrated_state_store(priv)
            AuthStorage(priv / "auth.sqlite3", create=True)
            env = {
                "AI_EARN_AUTH_DB": str(priv / "auth.sqlite3"),
                "AI_EARN_STATE_DB": str(priv / "state.sqlite3"),
            }
            snap = evaluate_ops_status(env)
            self.assertTrue(snap["health"]["db_ok"])
            self.assertEqual(snap["alert_summary"]["critical"], 0)

            with patch.dict(os.environ, env, clear=False):
                out_json = io.StringIO()
                with patch("sys.stdout", out_json):
                    rc = ops_status_main(["--json", "--check-alerts"])
                self.assertEqual(rc, 0)
                parsed = json.loads(out_json.getvalue())
                self.assertTrue(parsed["health"]["db_ok"])

                out_prom = io.StringIO()
                with patch("sys.stdout", out_prom):
                    rc_prom = ops_status_main(["--prometheus"])
                self.assertEqual(rc_prom, 0)
                self.assertIn("ai_earn_db_up 1", out_prom.getvalue())

            bad_env = {
                "AI_EARN_AUTH_DB": str(Path(tmp) / "missing" / "auth.sqlite3"),
                "AI_EARN_STATE_DB": str(Path(tmp) / "missing" / "state.sqlite3"),
            }
            with patch.dict(os.environ, bad_env, clear=False):
                out_bad = io.StringIO()
                with patch("sys.stdout", out_bad):
                    rc_bad = ops_status_main(["--check-alerts"])
                self.assertEqual(rc_bad, 1)


if __name__ == "__main__":
    unittest.main()
