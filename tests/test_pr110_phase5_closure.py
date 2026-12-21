"""PR #110 tests: Phase 5 closure release gate, CI evidence verification, and checkpoint docs."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.phase5_release_gate import (
    REQUIRED_CI_JOBS,
    REQUIRED_PHASE5_PATHS,
    evaluate_phase5_closure,
    main as release_gate_cli,
    verify_ci_jobs_for_sha,
)

ROOT = Path(__file__).resolve().parents[1]


class TestPhase5ReleaseGate(unittest.TestCase):
    def test_evaluate_phase5_closure_passes_on_repo(self) -> None:
        report = evaluate_phase5_closure()
        self.assertTrue(report["ok"], json.dumps(report, indent=2))
        # v39 lifecycle, v40 provider events, and v41 consent remain owner-scoped.
        # Exact counts prevent PostgreSQL parity drift from being absorbed by a range.
        self.assertEqual(report["checks"]["schema_parity"]["schema_version"], 41)
        self.assertEqual(report["checks"]["schema_parity"]["auth_tables"], 4)
        self.assertEqual(report["checks"]["schema_parity"]["state_tables"], 92)
        self.assertEqual(report["checks"]["schema_parity"]["rls_tables"], 90)
        self.assertEqual(
            report["checks"]["phase5_artifacts"]["total_required"],
            len(REQUIRED_PHASE5_PATHS),
        )
        self.assertEqual(len(REQUIRED_PHASE5_PATHS), len(set(REQUIRED_PHASE5_PATHS)))
        self.assertTrue(report["checks"]["live_payments_gate"]["live_blocked"])
        self.assertFalse(report["checks"]["live_payments_gate"]["live_ready"])
        self.assertEqual(report["checks"]["phase5_artifacts"]["missing"], [])
        self.assertTrue(
            {
                "ai_earn/backup.py",
                "ai_earn/storage/sqlite_backend.py",
                "tests/test_pr104_storage_abstraction.py",
                "ai_earn/doctor_cli.py",
                "tests/test_doctor_cli.py",
                "tests/test_state_storage.py",
                "tests/test_recovery_drill.py",
                "tests/test_state_recovery_comparison.py",
                "tests/test_state_crash_recovery.py",
                "tests/test_pr121_e2e_journeys_and_schema_parity.py",
                "ai_earn/worker/backup.py",
                "tools/sqlite_worker_backup.py",
                "tests/test_sqlite_worker_backup.py",
                "tools/phase5_release_gate.py",
                "tools/release_bundle.py",
                "tools/launch_readiness.py",
                "ai_earn/production_readiness.py",
                "tools/production_deploy_gate.py",
                "tools/security_verification.py",
                "tools/security_check.py",
                "tests/test_pr110_phase5_closure.py",
                "tests/test_pr111_production_deployment.py",
                "tests/test_pr113_security_pentest_readiness.py",
                "tests/test_pr114_launch_readiness.py",
                "tests/test_pr115_release_bundle.py",
                "tests/test_production_readiness.py",
                "ai_earn/lifecycle_states.py",
                "ai_earn/migrations/v37.py",
                "ai_earn/migrations/v38.py",
                "ai_earn/migrations/v39.py",
                "ai_earn/worker/__init__.py",
                "tests/test_migration_modules.py",
                "tests/test_pr105_postgres_persistence.py",
                "tests/test_state_migration_v37.py",
                "tests/test_state_migration_v38.py",
                "tests/test_state_migration_v39.py",
            }.issubset(REQUIRED_PHASE5_PATHS)
        )
        self.assertTrue(report["checks"]["workflow_gates"]["ok"])
        self.assertEqual(release_gate_cli(["--json"]), 0)

    def test_evaluate_phase5_closure_fails_closed_when_required_artifact_missing(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            empty_root = Path(td)
            report = evaluate_phase5_closure(root=empty_root)
            self.assertFalse(report["ok"])
            self.assertFalse(report["checks"]["phase5_artifacts"]["ok"])
            self.assertEqual(
                len(report["checks"]["phase5_artifacts"]["missing"]),
                len(REQUIRED_PHASE5_PATHS),
            )
            self.assertFalse(report["checks"]["workflow_gates"]["ok"])

    def test_verify_ci_jobs_for_sha_parses_all_required_jobs(self) -> None:
        runs_payload = json.dumps({"workflow_runs": [{"id": 101}, {"id": 102}]})
        jobs_101 = json.dumps(
            {
                "jobs": [
                    {"name": name, "status": "completed", "conclusion": "success"}
                    for name in REQUIRED_CI_JOBS[:6]
                ]
            }
        )
        jobs_102 = json.dumps(
            {
                "jobs": [
                    {"name": name, "status": "completed", "conclusion": "success"}
                    for name in REQUIRED_CI_JOBS[6:]
                ]
            }
        )

        def _fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            url = cmd[2]
            if "actions/runs?head_sha=" in url:
                return subprocess.CompletedProcess(cmd, 0, stdout=runs_payload, stderr="")
            if "/runs/101/jobs" in url:
                return subprocess.CompletedProcess(cmd, 0, stdout=jobs_101, stderr="")
            if "/runs/102/jobs" in url:
                return subprocess.CompletedProcess(cmd, 0, stdout=jobs_102, stderr="")
            raise AssertionError(f"Unexpected gh api call: {cmd}")

        with patch("tools.phase5_release_gate.subprocess.run", side_effect=_fake_run):
            res = verify_ci_jobs_for_sha("59af3001285d3e8d18ee9b321d0ad71f033d8996")
        self.assertTrue(res["ok"])
        self.assertEqual(res["missing"], [])
        self.assertEqual(res["non_success"], {})

        # Non-success job must fail closed
        jobs_102_fail = json.dumps(
            {
                "jobs": [
                    {"name": REQUIRED_CI_JOBS[6], "status": "completed", "conclusion": "success"},
                    {"name": REQUIRED_CI_JOBS[7], "status": "completed", "conclusion": "failure"},
                ]
            }
        )

        def _fake_run_fail(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            url = cmd[2]
            if "actions/runs?head_sha=" in url:
                return subprocess.CompletedProcess(cmd, 0, stdout=runs_payload, stderr="")
            if "/runs/101/jobs" in url:
                return subprocess.CompletedProcess(cmd, 0, stdout=jobs_101, stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout=jobs_102_fail, stderr="")

        with patch("tools.phase5_release_gate.subprocess.run", side_effect=_fake_run_fail):
            res_fail = verify_ci_jobs_for_sha("59af3001285d3e8d18ee9b321d0ad71f033d8996")
        self.assertFalse(res_fail["ok"])
        self.assertIn(REQUIRED_CI_JOBS[7], res_fail["non_success"])

    def test_release_checkpoint_and_acceptance_docs_reflect_phase5_closure(self) -> None:
        checkpoint = (ROOT / "docs" / "CURRENT_RELEASE_CHECKPOINT.md").read_text(encoding="utf-8")
        acceptance = (ROOT / "docs" / "PHASE_5_ACCEPTANCE_REPORT.md").read_text(encoding="utf-8")

        self.assertIn("LATEST_SCHEMA_VERSION = 33", checkpoint)
        self.assertIn("59af3001285d3e8d18ee9b321d0ad71f033d8996", checkpoint)
        self.assertIn("PR #109", checkpoint)
        self.assertIn("tools/phase5_release_gate.py", checkpoint)
        self.assertIn("live_blocked", checkpoint)

        self.assertIn("59af3001285d3e8d18ee9b321d0ad71f033d8996", acceptance)
        self.assertIn("tools/phase5_release_gate.py", acceptance)


if __name__ == "__main__":
    unittest.main()
