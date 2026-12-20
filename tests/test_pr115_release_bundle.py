"""PR #115 Release Evidence Bundle & Cloud Production Promotion Hardening tests."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from ai_earn.state_storage import LATEST_SCHEMA_VERSION
from tools.release_bundle import (
    CRITICAL_RELEASE_ARTIFACTS,
    build_release_manifest,
    main as release_bundle_main,
    verify_release_manifest,
)

_ROOT = Path(__file__).resolve().parent.parent


class TestReleaseBundleAndPromotionHardening(unittest.TestCase):
    def test_build_and_verify_release_manifest_round_trip(self) -> None:
        manifest = build_release_manifest(skip_load_benchmark=True)
        self.assertTrue(manifest["ok"])
        self.assertEqual(manifest["schema_version"], LATEST_SCHEMA_VERSION)
        self.assertEqual(manifest["postgres_parity"]["auth_tables"], 4)
        # v40 adds the owner-scoped provider evidence table and its RLS policy.
        self.assertEqual(manifest["postgres_parity"]["state_tables"], 91)
        self.assertEqual(manifest["postgres_parity"]["rls_tables"], 89)
        self.assertEqual(len(CRITICAL_RELEASE_ARTIFACTS), 160)
        self.assertEqual(len(CRITICAL_RELEASE_ARTIFACTS), len(set(CRITICAL_RELEASE_ARTIFACTS)))
        self.assertTrue(manifest["live_blocked"])
        self.assertFalse(manifest["ready_for_public_launch"])
        self.assertIn("payment_configuration_approved", manifest["public_launch_blockers"])
        self.assertIn("operational_readiness_confirmed", manifest["public_launch_blockers"])
        self.assertEqual(manifest["missing_artifacts"], [])
        self.assertEqual(set(manifest["artifact_digests"].keys()), set(CRITICAL_RELEASE_ARTIFACTS))
        self.assertTrue(
            {
                "ai_earn/migrations/v37.py",
                "ai_earn/migrations/v38.py",
                "ai_earn/connectors/safe_http.py",
                "ai_earn/generation/routes.py",
                "tests/test_safe_http.py",
                "tools/staging_http.py",
                "tools/audit_e2e_demo.py",
                "tests/test_staging_http_clients.py",
                "ai_earn/worker/backup.py",
                "ai_earn/worker/__init__.py",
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
                "docs/REQUIREMENTS.md",
                "docs/SECURITY_REVIEW.md",
                "tools/release_bundle.py",
                "tools/phase5_release_gate.py",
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
                "tools/sqlite_worker_backup.py",
                "tests/test_sqlite_worker_backup.py",
                "tests/test_generation_acceptance.py",
            }.issubset(manifest["artifact_digests"])
        )
        self.assertEqual(len(str(manifest["bundle_digest_sha256"])), 64)

        verified = verify_release_manifest(manifest, expected_sha=str(manifest["git"]["commit"]))
        self.assertTrue(verified["ok"])
        self.assertTrue(verified["digest_match"])
        self.assertTrue(verified["sha_match"])
        self.assertEqual(verified["missing_artifacts"], [])
        self.assertEqual(verified["mismatched_artifacts"], [])

    def test_verify_release_manifest_fails_closed_on_tampering_or_drift(self) -> None:
        manifest = build_release_manifest(skip_load_benchmark=True)

        tampered_digest = copy.deepcopy(manifest)
        tampered_digest["bundle_digest_sha256"] = "0" * 64
        res_digest = verify_release_manifest(tampered_digest)
        self.assertFalse(res_digest["ok"])
        self.assertFalse(res_digest["digest_match"])

        tampered_live = copy.deepcopy(manifest)
        tampered_live["live_blocked"] = False
        res_live = verify_release_manifest(tampered_live)
        self.assertFalse(res_live["ok"])
        self.assertFalse(res_live["live_blocked_ok"])

        res_sha = verify_release_manifest(manifest, expected_sha="0000000000000000000000000000000000000000")
        self.assertFalse(res_sha["ok"])
        self.assertFalse(res_sha["sha_match"])

        with tempfile.TemporaryDirectory() as tmp:
            copy_root = Path(tmp) / "repo"
            for rel in CRITICAL_RELEASE_ARTIFACTS:
                src = _ROOT / rel
                dst = copy_root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            (copy_root / "Dockerfile").write_text("# drifted\n", encoding="utf-8")
            res_drift = verify_release_manifest(manifest, root=copy_root)
            self.assertFalse(res_drift["ok"])
            self.assertEqual(res_drift["mismatched_artifacts"], ["Dockerfile"])

    def test_cli_output_verify_and_production_workflow_hardening(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "release-evidence.json"
            rc = release_bundle_main(
                ["--skip-load-benchmark", "--output", str(out_file), "--json"]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(out_file.is_file())
            payload = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertTrue(payload["live_blocked"])

            rc_verify = release_bundle_main(
                ["--verify", str(out_file), "--expected-sha", str(payload["git"]["commit"]), "--json"]
            )
            self.assertEqual(rc_verify, 0)

            payload["artifact_digests"]["Dockerfile"] = "f" * 64
            out_file.write_text(json.dumps(payload), encoding="utf-8")
            rc_bad = release_bundle_main(["--verify", str(out_file), "--json"])
            self.assertEqual(rc_bad, 1)

        wf_txt = (_ROOT / ".github/workflows/cloud_production.yml").read_text(encoding="utf-8")
        for needle in (
            "tools.security_verification",
            "tools.launch_readiness",
            "tools.release_bundle",
            "actions/checkout@v7",
            "actions/setup-python@v7",
            "actions/upload-artifact@v7",
        ):
            self.assertIn(needle, wf_txt)


if __name__ == "__main__":
    unittest.main()
