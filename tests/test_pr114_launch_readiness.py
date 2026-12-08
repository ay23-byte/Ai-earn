"""PR #114 tests: Load benchmark, unified launch readiness gate & rollout docs."""

from __future__ import annotations

import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from ai_earn.observability import ObservabilityCollector
from tools.launch_readiness import (
    evaluate_launch_readiness,
    main as launch_readiness_main,
    run_load_benchmark,
)

_ROOT = Path(__file__).resolve().parent.parent


class TestLaunchReadinessAndLoadBenchmark(unittest.TestCase):
    def test_concurrent_load_benchmark_completes_exactly_once_and_enforces_slo(self) -> None:
        class FixedLatencyCollector(ObservabilityCollector):
            """Control the latency samples while exercising the real stores and workers."""

            def __init__(self, latency_ms: float):
                super().__init__()
                self.latency_ms = latency_ms

            def record_http_request(self, method, path, status_code, duration_ms, **kwargs):
                super().record_http_request(method, path, status_code, self.latency_ms, **kwargs)

        for latency_ms, expected_ok in ((1499.0, True), (1500.0, False)):
            with self.subTest(latency_ms=latency_ms):
                with patch("tools.launch_readiness.ObservabilityCollector",
                           return_value=FixedLatencyCollector(latency_ms)):
                    result = run_load_benchmark(tenants=3, jobs_per_tenant=3)
                self.assertEqual(result["ok"], expected_ok, f"Unexpected result: {result}")
                self.assertTrue(result["exactly_once_ok"])
                self.assertEqual(result["jobs_expected"], 9)
                self.assertEqual(result["jobs_completed"], 9)
                self.assertEqual(result["unique_jobs_completed"], 9)
                self.assertEqual(result["critical_alerts"], 0)
                self.assertEqual(result["http_p95_ms"], latency_ms)

    def test_unified_launch_readiness_aggregates_gates_and_stays_truthful(self) -> None:
        with patch("tools.launch_readiness.run_load_benchmark", return_value={"ok": True}) as benchmark:
            report = evaluate_launch_readiness(with_load_benchmark=True)
        benchmark.assert_called_once_with()
        self.assertTrue(report["ok"])
        self.assertTrue(report["ready_for_controlled_staging_soak"])
        self.assertFalse(report["ready_for_public_launch"])
        self.assertTrue(report["live_blocked"])

        gates = report["human_and_external_gates"]
        self.assertFalse(gates["infra_provisioned"])
        self.assertFalse(gates["external_pentest_completed"])
        self.assertFalse(gates["human_accessibility_walkthrough_completed"])
        self.assertFalse(gates["documented_acceptance_completed"])
        self.assertFalse(gates["payment_configuration_approved"])
        self.assertFalse(gates["operational_readiness_confirmed"])
        self.assertFalse(gates["m11_live_payments_signed_off"])
        self.assertIn("payment_configuration_approved", report["public_launch_blockers"])
        self.assertIn("documented_acceptance_completed", report["public_launch_blockers"])
        self.assertIn("operational_readiness_confirmed", report["public_launch_blockers"])
        self.assertFalse(report["public_launch_gates"]["m11_live_payments_signed_off"])
        self.assertEqual(
            report["public_launch_blockers"],
            [key for key, passed in report["public_launch_gates"].items() if not passed],
        )

        for key in (
            "phase5_release_gate",
            "production_deploy_gate",
            "security_verification",
            "load_benchmark",
        ):
            self.assertTrue(report["checks"][key]["ok"], f"Gate {key} failed: {report['checks'][key]}")

    def test_launch_readiness_cli_json_and_docs(self) -> None:
        buf = io.StringIO()
        with patch("sys.stdout", buf):
            rc = launch_readiness_main(["--json", "--skip-load-benchmark"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertTrue(parsed["ok"])
        self.assertTrue(parsed["live_blocked"])
        self.assertFalse(parsed["ready_for_public_launch"])

        doc = (_ROOT / "docs" / "LAUNCH_READINESS.md").read_text(encoding="utf-8")
        self.assertIn("tools.launch_readiness", doc)
        self.assertIn("live_blocked: true", doc)
        self.assertIn("Stage D — Live Payments (`M11`", doc)
        target3 = (_ROOT / "docs" / "TARGET_3_PUBLIC_COMMERCIAL_LAUNCH.md").read_text(encoding="utf-8")
        self.assertIn("BLOCKED", target3)
        self.assertIn("DigitalOcean", target3)
        self.assertIn("AWS S3", target3)
        self.assertIn("payment provider", target3.lower())


if __name__ == "__main__":
    unittest.main()
