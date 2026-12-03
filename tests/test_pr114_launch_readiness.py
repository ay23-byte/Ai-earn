"""PR #114 tests: Load benchmark, unified launch readiness gate & rollout docs."""

from __future__ import annotations

import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from tools.launch_readiness import (
    evaluate_launch_readiness,
    main as launch_readiness_main,
    run_load_benchmark,
)

_ROOT = Path(__file__).resolve().parent.parent


class TestLaunchReadinessAndLoadBenchmark(unittest.TestCase):
    def test_concurrent_load_benchmark_completes_exactly_once_within_slo(self) -> None:
        result = run_load_benchmark(tenants=3, jobs_per_tenant=3, p95_slo_ms=2000.0)
        self.assertTrue(result["ok"], f"Load benchmark failed: {result}")
        self.assertTrue(result["exactly_once_ok"])
        self.assertEqual(result["jobs_expected"], 9)
        self.assertEqual(result["jobs_completed"], 9)
        self.assertEqual(result["unique_jobs_completed"], 9)
        self.assertEqual(result["critical_alerts"], 0)
        self.assertLessEqual(result["http_p95_ms"], 2000.0)

    def test_unified_launch_readiness_aggregates_gates_and_stays_truthful(self) -> None:
        report = evaluate_launch_readiness(with_load_benchmark=True)
        self.assertTrue(report["ok"])
        self.assertTrue(report["ready_for_controlled_staging_soak"])
        self.assertFalse(report["ready_for_public_launch"])
        self.assertTrue(report["live_blocked"])

        gates = report["human_and_external_gates"]
        self.assertFalse(gates["infra_provisioned"])
        self.assertFalse(gates["external_pentest_completed"])
        self.assertFalse(gates["human_accessibility_walkthrough_completed"])
        self.assertFalse(gates["m11_live_payments_signed_off"])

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


if __name__ == "__main__":
    unittest.main()
