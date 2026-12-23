#!/usr/bin/env python3
"""Phase 5 PR #110 Closure & Release Gate verifier.

Verifies that all Phase 5 hybrid cloud, storage, security, staging, backup/recovery,
Windows acceptance, and documentation deliverables are present and passing, while
keeping live payments blocked until M11 human sign-off.

Usage:
  python -m tools.phase5_release_gate --json
  python -m tools.phase5_release_gate --verify-ci-sha <sha> --repo owner/name --json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

from ai_earn.payment_providers import ProviderConfig, ProviderError
from ai_earn.production_readiness import evaluate as evaluate_production_readiness
from ai_earn.state_storage import LATEST_SCHEMA_VERSION
from ai_earn.storage.postgres_schema import build_postgres_schema
from tools.security_check import scan_secrets

_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_PHASE5_PATHS: tuple[str, ...] = (
    "ai_earn/storage/backend.py",
    "ai_earn/storage/sqlite_backend.py",
    "ai_earn/storage/postgres_schema.py",
    "ai_earn/connectors/safe_http.py",
    "tests/test_safe_http.py",
    "tools/staging_http.py",
    "tests/test_staging_http_clients.py",
    "tools/audit_e2e_demo.py",
    "ai_earn/migrations/v34.py",
    "ai_earn/migrations/v35.py",
    "ai_earn/migrations/v36.py",
    "ai_earn/migrations/v37.py",
    "ai_earn/migrations/v38.py",
    "ai_earn/deployment_engine.py",
    "ai_earn/marketplace_engine.py",
    "ai_earn/state_recovery_comparison.py",
    "tests/test_deployment_engine.py",
    "ai_earn/state_storage.py",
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
    "ai_earn/workspace_api.py",
    "ai_earn/local_server.py",
    "ai_earn/account_deletion.py",
    "ai_earn/data_export.py",
    "docs/API.md",
    "docs/AI_ASSISTANT.md",
    "docs/AI_DEVELOPMENT_ENGINE.md",
    "docs/STATE_MIGRATIONS.md",
    "docs/TESTING.md",
    "docs/USER_GUIDE.md",
    "README.md",
    "dashboard/app.html",
    "dashboard/app.css",
    "dashboard/app.js",
    "dashboard/product-specifications.js",
    "ai_earn/production_readiness.py",
    "ai_earn/storage/postgres_backend.py",
    "ai_earn/storage/artifact_store.py",
    "ai_earn/storage/s3_store.py",
    "ai_earn/postgres_adapter.py",
    "ai_earn/cloud_api/app.py",
    "ai_earn/cloud_api/security.py",
    "ai_earn/cloud_api/runtime.py",
    "ai_earn/cloud_api/asgi.py",
    "ai_earn/cloud_api/__main__.py",
    "ai_earn/worker/cloud_worker.py",
    "ai_earn/worker/backup.py",
    "ai_earn/worker/__main__.py",
    "tools/sqlite_worker_backup.py",
    "tests/test_sqlite_worker_backup.py",
    "ai_earn/agent/agent_hub.py",
    "ai_earn/agent/local_agent.py",
    "ai_earn/agent/agent_cli.py",
    "ai_earn/agent/__main__.py",
    "Dockerfile",
    ".dockerignore",
    "docker-compose.staging.yml",
    ".github/workflows/tests.yml",
    ".github/workflows/cloud_staging.yml",
    "tools/postgres_backup_drill.py",
    "tools/staging_smoke.py",
    "tools/phase5_rehearsal.py",
    "tools/phase5_release_gate.py",
    "tools/windows_phase3_gate.py",
    "tools/security_check.py",
    "tools/release_bundle.py",
    "tools/launch_readiness.py",
    "tools/production_deploy_gate.py",
    "tools/security_verification.py",
    "tests/test_pr110_phase5_closure.py",
    "tests/test_pr111_production_deployment.py",
    "tests/test_pr113_security_pentest_readiness.py",
    "tests/test_pr114_launch_readiness.py",
    "tests/test_pr115_release_bundle.py",
    "tests/test_production_readiness.py",
    "docs/HYBRID_ARCHITECTURE.md",
    "docs/CLOUD_SECURITY_MODEL.md",
    "docs/HYBRID_MIGRATION_PLAN.md",
    "docs/OPERATIONAL_RUNBOOKS.md",
    "docs/BACKUP_AND_RECOVERY.md",
    "docs/COMPLETION_LEDGER.md",
    "docs/AI_PRODUCT_FACTORY_MASTER_AUDIT.md",
    "docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md",
    "docs/DATABASE.md",
    "docs/DEPLOYMENT.md",
    "docs/REQUIREMENTS.md",
    "docs/SECURITY_REVIEW.md",
    "docs/PRODUCTION_DEPLOYMENT.md",
    "docs/PRODUCTION_READINESS.md",
    "docs/CURRENT_RELEASE_CHECKPOINT.md",
    "docs/PHASE_5_ACCEPTANCE_REPORT.md",
    'ai_earn/lifecycle_states.py',
    'ai_earn/migrations/v39.py',
    'ai_earn/migrations/v40.py',
    'ai_earn/migrations/v41.py',
    'ai_earn/generation/provider_consent.py',
    'ai_earn/generation/provider_events.py',
    'ai_earn/generation/live_acceptance.py',
    'ai_earn/generation/acceptance/digital_services_website.json',
    'ai_earn/generation_cli.py',
    'tools/browser_qa/bundled_fonts.mjs',
    'tools/browser_qa/generation_acceptance_chromium.mjs',
    'tests/test_generation_live_acceptance.py',
    'ai_earn/generation/providers.py',
    'ai_earn/generation/ai_repair.py',
    'ai_earn/generation/repair.py',
    'ai_earn/generation/routes.py',
    'ai_earn/generation/worker.py',
    'tests/test_generation_provider_consent.py',
    'tests/test_generation_provider_events.py',
    'tests/test_generation_routes.py',
    'tests/test_generation_worker_dispatch.py',
    'tests/test_state_migration_v40.py',
    'tests/test_state_migration_v41.py',
    'tests/test_product_specifications.py',
    'ai_earn/worker/__init__.py',
    'tests/test_migration_modules.py',
    'tests/test_pr105_postgres_persistence.py',
    'tests/test_state_migration_v38.py',
    'tests/test_state_migration_v39.py',
    "tests/test_state_migration_v37.py",
)

REQUIRED_CI_JOBS: tuple[str, ...] = (
    "Python 3.11 on ubuntu-latest",
    "Python 3.13 on ubuntu-latest",
    "Python 3.11 on windows-latest",
    "Python 3.13 on windows-latest",
    "PostgreSQL 16 integration & RLS gate",
    "Cloud API, S3 & Worker gate",
    "Docker build, non-root & dependency audit",
    "Docker Compose staging smoke & failover probe",
)


def verify_ci_jobs_for_sha(sha: str, repo: str = "ay23-byte/Ai-earn") -> dict[str, Any]:
    """Query GitHub Actions workflow runs for *sha* and verify all required jobs passed."""
    resp = subprocess.run(
        ["gh", "api", f"/repos/{repo}/actions/runs?head_sha={sha}&per_page=30"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    runs = json.loads(resp.stdout).get("workflow_runs") or []
    job_results: dict[str, str] = {}
    for run in runs:
        run_id = run.get("id")
        if not run_id:
            continue
        jobs_resp = subprocess.run(
            ["gh", "api", f"/repos/{repo}/actions/runs/{run_id}/jobs?per_page=50"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        for job in json.loads(jobs_resp.stdout).get("jobs") or []:
            name = str(job.get("name") or "")
            status = str(job.get("status") or "")
            conclusion = str(job.get("conclusion") or "")
            state = conclusion if status == "completed" else status
            if name in REQUIRED_CI_JOBS:
                # Prefer success if multiple runs exist for the same SHA (e.g. push + PR)
                if job_results.get(name) != "success":
                    job_results[name] = state

    missing = [name for name in REQUIRED_CI_JOBS if name not in job_results]
    non_success = {name: job_results[name] for name in REQUIRED_CI_JOBS if name in job_results and job_results[name] != "success"}
    return {
        "ok": not missing and not non_success,
        "sha": sha,
        "jobs": job_results,
        "missing": missing,
        "non_success": non_success,
    }


def evaluate_phase5_closure(
    *,
    root: Path | None = None,
    verify_ci_sha: str | None = None,
    repo: str = "ay23-byte/Ai-earn",
) -> dict[str, Any]:
    base = root if root is not None else _ROOT
    checks: dict[str, dict[str, Any]] = {}

    # 1. Schema parity
    pg_schema = build_postgres_schema()
    schema_ok = (
        LATEST_SCHEMA_VERSION == 41
        and len(pg_schema.auth_tables) == 4
        and len(pg_schema.tenant_tables) == 90
        and len(pg_schema.all_state_tables) == 92
    )
    checks["schema_parity"] = {
        "ok": schema_ok,
        "schema_version": LATEST_SCHEMA_VERSION,
        "auth_tables": len(pg_schema.auth_tables),
        "state_tables": len(pg_schema.all_state_tables),
        "rls_tables": len(pg_schema.tenant_tables),
    }

    # 2. Security scan (only run against default repo root or verify file list)
    offenders = scan_secrets() if base.resolve() == _ROOT.resolve() else []
    checks["security_scan"] = {"ok": len(offenders) == 0, "offenders": offenders}

    # 3. Live payments remain blocked
    live_blocked = False
    try:
        ProviderConfig(provider="razorpay", mode="live", webhook_secret=b"x" * 32)
    except ProviderError:
        live_blocked = True
    readiness = evaluate_production_readiness({})
    checks["live_payments_gate"] = {
        "ok": (
            live_blocked
            and bool(readiness["production_ready"])
            and bool(readiness["live_blocked"])
            and not bool(readiness["live_ready"])
            and int(readiness["passed"]) == 11
        ),
        "offline_passed": readiness["passed"],
        "live_blocked": readiness["live_blocked"],
        "live_ready": readiness["live_ready"],
    }

    # 4. Required Phase 5 deliverables present and non-empty
    missing_paths = [
        rel for rel in REQUIRED_PHASE5_PATHS
        if not (base / rel).is_file() or (base / rel).stat().st_size == 0
    ]
    checks["phase5_artifacts"] = {
        "ok": len(missing_paths) == 0,
        "total_required": len(REQUIRED_PHASE5_PATHS),
        "missing": missing_paths,
    }

    # 5. CI & Staging workflow invariants
    tests_wf = (base / ".github/workflows/tests.yml").read_text(encoding="utf-8") if (base / ".github/workflows/tests.yml").is_file() else ""
    staging_wf = (base / ".github/workflows/cloud_staging.yml").read_text(encoding="utf-8") if (base / ".github/workflows/cloud_staging.yml").is_file() else ""
    workflows_ok = all(
        needle in tests_wf
        for needle in (
            "ubuntu-latest",
            "windows-latest",
            '"3.11"',
            '"3.13"',
            "postgres-integration:",
            "cloud-api-integration:",
            "tools/accessibility_audit.mjs",
            "tools.windows_phase3_gate",
        )
    ) and all(
        needle in staging_wf
        for needle in (
            "container-build-and-scan:",
            "staging-compose-smoke:",
            "tools.staging_smoke",
            "tools.phase5_rehearsal",
            "tools.postgres_backup_drill --full-restore-drill --require-archive-mode",
            'test "$code" = "503"',
        )
    )
    checks["workflow_gates"] = {"ok": workflows_ok}

    if verify_ci_sha:
        checks["ci_sha_verification"] = verify_ci_jobs_for_sha(verify_ci_sha, repo=repo)

    overall_ok = all(bool(item["ok"]) for item in checks.values())
    return {"ok": overall_ok, "checks": checks}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify Phase 5 closure & release gate invariants.")
    parser.add_argument("--verify-ci-sha", default=None, help="Verify GitHub Actions jobs for a specific commit SHA.")
    parser.add_argument("--repo", default="ay23-byte/Ai-earn", help="GitHub owner/repo for --verify-ci-sha.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    args = parser.parse_args(argv)

    try:
        report = evaluate_phase5_closure(verify_ci_sha=args.verify_ci_sha, repo=args.repo)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__, "detail": str(exc)[:200]}), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"ok={report['ok']} checks={len(report['checks'])}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
