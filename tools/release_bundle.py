#!/usr/bin/env python3
"""Tamper-evident Release Evidence Manifest generator and verifier (PR #115).

Produces a reproducible, secret-free JSON manifest capturing the exact Git SHA,
current schema / RLS posture, unified launch-readiness verdict, and SHA-256 digests
of critical deployment, security, workflow, and runtime files.

Usage:
  python -m tools.release_bundle --json
  python -m tools.release_bundle --skip-load-benchmark --output /tmp/release-evidence.json --json
  python -m tools.release_bundle --verify /tmp/release-evidence.json --expected-sha <sha> --json
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Mapping

from ai_earn.state_storage import LATEST_SCHEMA_VERSION
from ai_earn.storage.postgres_schema import build_postgres_schema
from tools.launch_readiness import evaluate_launch_readiness

_ROOT = Path(__file__).resolve().parent.parent

CRITICAL_RELEASE_ARTIFACTS: tuple[str, ...] = (
    "Dockerfile",
    ".dockerignore",
    "docker-compose.staging.yml",
    "requirements-cloud.txt",
    "requirements-postgres.txt",
    "requirements-dev.txt",
    "deploy/production/docker-compose.prod.yml",
    "deploy/production/nginx-tls.conf.example",
    "deploy/production/s3-private-policy.json.template",
    "docs/PRODUCTION_DEPLOYMENT.md",
    "docs/PRODUCTION_ENVIRONMENT.md",
    "docs/PRODUCTION_READINESS.md",
    "docs/PENTEST_HANDOFF.md",
    "docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md",
    "docs/OPERATIONAL_RUNBOOKS.md",
    "docs/TARGET_3_PUBLIC_COMMERCIAL_LAUNCH.md",
    ".github/workflows/tests.yml",
    ".github/workflows/cloud_staging.yml",
    ".github/workflows/cloud_production.yml",
    "ai_earn/storage/postgres_schema.py",
    "ai_earn/migrations/v34.py",
    "ai_earn/migrations/v35.py",
    "ai_earn/migrations/v36.py",
    "ai_earn/migrations/v37.py",
    "ai_earn/migrations/v38.py",
    "ai_earn/migrations/v39.py",
    "ai_earn/migrations/v40.py",
    "ai_earn/generation/provider_events.py",
    "ai_earn/generation/live_acceptance.py",
    "ai_earn/generation/acceptance/digital_services_website.json",
    "ai_earn/generation_cli.py",
    "tools/browser_qa/bundled_fonts.mjs",
    "tools/browser_qa/generation_acceptance_chromium.mjs",
    "tests/test_generation_live_acceptance.py",
    "ai_earn/generation/ai_repair.py",
    "ai_earn/generation/worker.py",
    "tests/test_generation_provider_events.py",
    "tests/test_generation_worker_dispatch.py",
    "tests/test_state_migration_v40.py",
    "ai_earn/deployment_engine.py",
    "ai_earn/marketplace_engine.py",
    "ai_earn/state_recovery_comparison.py",
    "tests/test_deployment_engine.py",
    "ai_earn/state_storage.py",
    "ai_earn/storage/sqlite_backend.py",
    "tests/test_pr104_storage_abstraction.py",
    "ai_earn/backup.py",
    "ai_earn/doctor_cli.py",
    "tests/test_doctor_cli.py",
    "tests/test_state_storage.py",
    "tests/test_recovery_drill.py",
    "tests/test_state_recovery_comparison.py",
    "tests/test_state_crash_recovery.py",
    "tests/test_pr121_e2e_journeys_and_schema_parity.py",
    "ai_earn/ai_assistant.py",
    "ai_earn/connectors/safe_http.py",
    "ai_earn/connectors/auth.py",
    "ai_earn/connectors/sources.py",
    "ai_earn/observability.py",
    "ai_earn/agent/local_agent.py",
    "ai_earn/agent_orchestrator.py",
    "tests/test_safe_http.py",
    "tools/staging_http.py",
    "tools/audit_e2e_demo.py",
    "tests/test_staging_http_clients.py",
    "tests/test_ai_provider_live.py",
    "tests/test_pr108_local_agent.py",
    "ai_earn/ai_api.py",
    "ai_earn/service_workspace.py",
    "tests/test_workspace_http_e2e.py",
    "tests/test_frontend_spa.py",
    "ai_earn/development_engine/engine.py",
    "ai_earn/development_engine/tools.py",
    "ai_earn/development_engine/store.py",
    "ai_earn/development_engine/worker.py",
    "ai_earn/development_engine/runtime.py",
    "ai_earn/development_engine/sandbox.py",
    "tests/test_ai_tool_execution.py",
    "ai_earn/product_specification_model.py",
    "ai_earn/product_specifications.py",
    "ai_earn/product_factory.py",
    "ai_earn/product_fit.py",
    "ai_earn/generation/__init__.py",
    "ai_earn/generation/accept.py",
    "ai_earn/generation/ai_generator.py",
    "ai_earn/generation/artifacts.py",
    "ai_earn/generation/attempts.py",
    "ai_earn/generation/build.py",
    "ai_earn/generation/errors.py",
    "ai_earn/generation/inspection.py",
    "ai_earn/generation/jobs.py",
    "ai_earn/generation/plan.py",
    "ai_earn/generation/preview.py",
    "ai_earn/generation/provider_factory.py",
    "ai_earn/generation/providers.py",
    "ai_earn/generation/repair.py",
    "ai_earn/generation/routes.py",
    "ai_earn/generation/validation.py",
    "ai_earn/generation/validators.py",
    "tests/test_state_migration_v37.py",
    "tests/test_state_migration_v38.py",
    "tests/test_state_migration_v39.py",
    "tests/test_generation_acceptance.py",
    "tests/test_generation_ai_source.py",
    "tests/test_generation_artifacts.py",
    "tests/test_generation_attempt_cap.py",
    "tests/test_generation_build.py",
    "tests/test_generation_cancellation.py",
    "tests/test_generation_durability.py",
    "tests/test_generation_plan_and_provider.py",
    "tests/test_generation_preview.py",
    "tests/test_generation_provider_wiring.py",
    "tests/test_generation_repair.py",
    "tests/test_generation_routes.py",
    "tests/test_generation_validation.py",
    "tests/test_generation_validation_template.py",
    "tests/test_product_fit.py",
    "tests/test_product_fit_acknowledgment.py",
    "tests/test_product_fit_gate.py",
    "tests/test_scenario_d_repair_ai_output.py",
    "ai_earn/workspace_api.py",
    "ai_earn/local_server.py",
    "ai_earn/account_deletion.py",
    "ai_earn/data_export.py",
    "docs/API.md",
    "docs/AI_ASSISTANT.md",
    "docs/AI_DEVELOPMENT_ENGINE.md",
    "docs/STATE_MIGRATIONS.md",
    "docs/BACKUP_AND_RECOVERY.md",
    "docs/CURRENT_RELEASE_CHECKPOINT.md",
    "docs/COMPLETION_LEDGER.md",
    "docs/AI_PRODUCT_FACTORY_MASTER_AUDIT.md",
    "docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md",
    "docs/DATABASE.md",
    "docs/DEPLOYMENT.md",
    "docs/ARCHITECTURE.md",
    "docs/FEATURE_MATRIX.md",
    "docs/REQUIREMENTS.md",
    "docs/SECURITY_REVIEW.md",
    "docs/TESTING.md",
    "docs/USER_GUIDE.md",
    "README.md",
    "dashboard/app.html",
    "dashboard/app.css",
    "dashboard/app.js",
    "dashboard/product-specifications.js",
    "ai_earn/production_config.py",
    "ai_earn/production_readiness.py",
    "ai_earn/cloud_api/app.py",
    "ai_earn/worker/cloud_worker.py",
    "ai_earn/worker/backup.py",
    "ai_earn/worker/__init__.py",
    "tools/sqlite_worker_backup.py",
    "tests/test_sqlite_worker_backup.py",
    "tools/release_bundle.py",
    "tools/phase5_release_gate.py",
    "tools/launch_readiness.py",
    "tools/production_deploy_gate.py",
    "tools/security_verification.py",
    "tools/security_check.py",
    "tests/test_pr110_phase5_closure.py",
    "tests/test_pr111_production_deployment.py",
    "tests/test_pr113_security_pentest_readiness.py",
    "tests/test_pr114_launch_readiness.py",
    "tests/test_pr115_release_bundle.py",
    "tests/test_production_readiness.py",
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _git_metadata(base: Path) -> dict[str, Any]:
    commit = "unknown"
    branch = "unknown"
    clean: bool | None = None
    try:
        c = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=base,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
        if c:
            commit = c
        b = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=base,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
        if b:
            branch = b
        st = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=normal"],
            cwd=base,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
        clean = st == ""
    except (OSError, subprocess.SubprocessError):
        pass
    return {"commit": commit, "branch": branch, "clean": clean}


def _compute_bundle_digest(payload: Mapping[str, Any]) -> str:
    canonical_material = {
        "schema_version": payload.get("schema_version"),
        "git_commit": (payload.get("git") or {}).get("commit"),
        "live_blocked": payload.get("live_blocked"),
        "ready_for_controlled_staging_soak": payload.get("ready_for_controlled_staging_soak"),
        "ready_for_public_launch": payload.get("ready_for_public_launch"),
        "artifact_digests": payload.get("artifact_digests"),
        "postgres_parity": payload.get("postgres_parity"),
        "human_and_external_gates": payload.get("human_and_external_gates"),
    }
    encoded = json.dumps(canonical_material, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_release_manifest(
    *,
    root: Path | None = None,
    environ: Mapping[str, str] | None = None,
    check_env: bool = False,
    skip_load_benchmark: bool = True,
    verify_ci_sha: str | None = None,
    repo: str = "ay23-byte/Ai-earn",
) -> dict[str, Any]:
    """Generate a secret-free release evidence manifest for the candidate checkout."""
    base = root if root is not None else _ROOT
    env = os.environ if environ is None else environ

    readiness = evaluate_launch_readiness(
        root=base,
        environ=env,
        check_env=check_env,
        with_load_benchmark=not skip_load_benchmark,
        verify_ci_sha=verify_ci_sha,
        repo=repo,
    )
    pg_schema = build_postgres_schema()

    artifact_digests: dict[str, str] = {}
    missing_artifacts: list[str] = []
    for rel in CRITICAL_RELEASE_ARTIFACTS:
        target = base / rel
        if target.is_file():
            artifact_digests[rel] = _sha256_file(target)
        else:
            missing_artifacts.append(rel)

    git_info = _git_metadata(base)
    manifest: dict[str, Any] = {
        "manifest_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git": git_info,
        "schema_version": LATEST_SCHEMA_VERSION,
        "postgres_parity": {
            "auth_tables": len(pg_schema.auth_tables),
            "state_tables": len(pg_schema.all_state_tables),
            "rls_tables": len(pg_schema.tenant_tables),
        },
        "ok": bool(readiness["ok"]) and not missing_artifacts,
        "live_blocked": bool(readiness["live_blocked"]),
        "ready_for_controlled_staging_soak": bool(readiness["ready_for_controlled_staging_soak"]),
        "ready_for_public_launch": bool(readiness["ready_for_public_launch"]),
        "public_launch_blockers": list(readiness["public_launch_blockers"]),
        "human_and_external_gates": dict(readiness["human_and_external_gates"]),
        "missing_artifacts": missing_artifacts,
        "artifact_digests": artifact_digests,
        "launch_readiness": readiness,
    }
    manifest["bundle_digest_sha256"] = _compute_bundle_digest(manifest)
    return manifest


def verify_release_manifest(
    manifest: Mapping[str, Any],
    *,
    root: Path | None = None,
    expected_sha: str | None = None,
) -> dict[str, Any]:
    """Verify artifact digests, bundle integrity digest, schema, and fail-closed posture."""
    base = root if root is not None else _ROOT
    recorded_digests = manifest.get("artifact_digests")
    if not isinstance(recorded_digests, Mapping):
        recorded_digests = {}

    missing: list[str] = []
    mismatched: list[str] = []
    for rel in CRITICAL_RELEASE_ARTIFACTS:
        target = base / rel
        if not target.is_file():
            missing.append(rel)
            continue
        expected_hash = recorded_digests.get(rel)
        actual_hash = _sha256_file(target)
        if not isinstance(expected_hash, str) or actual_hash != expected_hash:
            mismatched.append(rel)

    expected_bundle_digest = _compute_bundle_digest(manifest)
    recorded_bundle_digest = manifest.get("bundle_digest_sha256")
    digest_match = isinstance(recorded_bundle_digest, str) and recorded_bundle_digest == expected_bundle_digest

    git_commit = str((manifest.get("git") or {}).get("commit") or "")
    sha_match = True if expected_sha is None else git_commit == expected_sha
    schema_ok = manifest.get("schema_version") == LATEST_SCHEMA_VERSION
    live_blocked_ok = manifest.get("live_blocked") is True
    manifest_ok = manifest.get("ok") is True

    ok = (
        manifest_ok
        and live_blocked_ok
        and schema_ok
        and digest_match
        and sha_match
        and not missing
        and not mismatched
    )
    return {
        "ok": ok,
        "manifest_ok": manifest_ok,
        "live_blocked_ok": live_blocked_ok,
        "schema_ok": schema_ok,
        "digest_match": digest_match,
        "sha_match": sha_match,
        "git_commit": git_commit,
        "missing_artifacts": missing,
        "mismatched_artifacts": mismatched,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or verify a tamper-evident Ai-earn release bundle.")
    parser.add_argument("--verify", default=None, help="Path to an existing release manifest JSON to verify.")
    parser.add_argument("--expected-sha", default=None, help="Expected git commit SHA when verifying a manifest.")
    parser.add_argument("--output", default=None, help="Write generated JSON manifest to this file path.")
    parser.add_argument("--check-env", action="store_true", help="Require live production env vars.")
    parser.add_argument("--skip-load-benchmark", action="store_true", help="Skip load benchmark when generating.")
    parser.add_argument("--verify-ci-sha", default=None, help="Verify GitHub Actions checks for commit SHA.")
    parser.add_argument("--repo", default="ay23-byte/Ai-earn", help="GitHub owner/repo for --verify-ci-sha.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    args = parser.parse_args(argv)

    try:
        if args.verify is not None:
            loaded = json.loads(Path(args.verify).read_text(encoding="utf-8"))
            result = verify_release_manifest(loaded, expected_sha=args.expected_sha)
            if args.json:
                print(json.dumps(result, indent=2, sort_keys=True))
            else:
                print(f"ok={result['ok']} digest_match={result['digest_match']} sha_match={result['sha_match']}")
            return 0 if result["ok"] else 1

        manifest = build_release_manifest(
            check_env=bool(args.check_env),
            skip_load_benchmark=bool(args.skip_load_benchmark),
            verify_ci_sha=args.verify_ci_sha,
            repo=args.repo,
        )
        if args.output is not None:
            out_path = Path(args.output)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        if args.json:
            print(json.dumps(manifest, indent=2, sort_keys=True))
        else:
            print(
                f"ok={manifest['ok']} commit={manifest['git']['commit']} "
                f"digest={manifest['bundle_digest_sha256'][:16]} live_blocked={manifest['live_blocked']}"
            )
        return 0 if manifest["ok"] else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__, "detail": str(exc)[:200]}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
