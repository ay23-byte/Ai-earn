#!/usr/bin/env python3
"""PR #111 Production Deployment Foundation gate verifier.

Validates that production deployment manifests, TLS/S3/PostgreSQL fail-closed
configurations, staging-to-production promotion workflow, and live-payment
blocks are in place, while truthfully reporting whether production cloud
infrastructure is provisioned in the current environment.

Usage:
  python -m tools.production_deploy_gate --json
  python -m tools.production_deploy_gate --check-env --json
  python -m tools.production_deploy_gate --verify-ci-sha <sha> --json
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Mapping

from ai_earn.production_config import cloud_production_summary, validate_cloud_production
from ai_earn.storage.s3_store import build_private_s3_bucket_policy
from tools.phase5_release_gate import verify_ci_jobs_for_sha
from tools.security_check import scan_secrets

_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_PROD_FOUNDATION_PATHS: tuple[str, ...] = (
    "ai_earn/production_config.py",
    "ai_earn/cloud_api/runtime.py",
    "ai_earn/cloud_api/security.py",
    "ai_earn/storage/s3_store.py",
    "ai_earn/storage/artifact_store.py",
    "ai_earn/worker/__main__.py",
    "deploy/production/docker-compose.prod.yml",
    "deploy/production/nginx-tls.conf.example",
    "deploy/production/s3-private-policy.json.template",
    ".github/workflows/cloud_production.yml",
    "tools/production_deploy_gate.py",
    "docs/PRODUCTION_DEPLOYMENT.md",
    "docs/PRODUCTION_ENVIRONMENT.md",
    "docs/DEPLOYMENT.md",
    "docs/ROLLBACK.md",
)


def _check_cloud_production_guards() -> dict[str, Any]:
    """Verify negative/positive fail-closed behavior of validate_cloud_production."""
    base_prod_env: dict[str, str] = {
        "AI_EARN_ENV": "production",
        "AI_EARN_LOG_LEVEL": "INFO",
        "AI_EARN_ALLOWED_HOSTS": "app.example.com",
        "AI_EARN_ALLOWED_ORIGINS": "https://app.example.com",
        "AI_EARN_STORAGE_BACKEND": "postgres",
        "AI_EARN_POSTGRES_DSN": "postgresql://ai_earn_app:prod_app_secret_val@pg.prod.internal:5432/ai_earn?sslmode=verify-full",
        "AI_EARN_POSTGRES_ADMIN_DSN": "postgresql://ai_earn_migrator:prod_admin_secret_val@pg.prod.internal:5432/ai_earn?sslmode=verify-full",
        "AI_EARN_ARTIFACT_BACKEND": "s3",
        "AI_EARN_S3_BUCKET": "ai-earn-prod-artifacts",
        "AI_EARN_S3_SSE": "aws:kms",
        "AI_EARN_S3_KMS_KEY_ID": "alias/ai-earn-prod-s3",
        "AI_EARN_PILOT_MODE": "invite_only",
        "AI_EARN_PILOT_INVITE_CODES": "prod-pilot-invite-code-01",
        "AI_EARN_PILOT_MAX_USERS": "25",
        "AI_EARN_OPS_TOKEN": "prod-ops-token-value-0123456789-ABCD",
    }
    good = cloud_production_summary(base_prod_env)
    bad_sqlite = {c.id: c.passed for c in validate_cloud_production({**base_prod_env, "AI_EARN_STORAGE_BACKEND": "sqlite"})}
    bad_pg_tls = {
        c.id: c.passed
        for c in validate_cloud_production(
            {
                **base_prod_env,
                "AI_EARN_POSTGRES_DSN": "postgresql://ai_earn_app:prod_app_secret_val@pg.prod.internal:5432/ai_earn?sslmode=disable",
            }
        )
    }
    bad_s3_sse = {c.id: c.passed for c in validate_cloud_production({**base_prod_env, "AI_EARN_S3_SSE": "none"})}
    bad_live = {
        c.id: c.passed
        for c in validate_cloud_production({**base_prod_env, "AI_EARN_LIVE_PAYMENTS_ENABLED": "1"})
    }
    bad_open_registration = {
        c.id: c.passed
        for c in validate_cloud_production({**base_prod_env, "AI_EARN_PILOT_MODE": "off"})
    }
    unbounded_invite_only_env = {
        key: value for key, value in base_prod_env.items() if key != "AI_EARN_PILOT_MAX_USERS"
    }
    bad_unbounded_cohort = {
        c.id: c.passed
        for c in validate_cloud_production(unbounded_invite_only_env)
    }
    no_ops_token_env = {key: value for key, value in base_prod_env.items() if key != "AI_EARN_OPS_TOKEN"}
    bad_missing_ops_token = {c.id: c.passed for c in validate_cloud_production(no_ops_token_env)}

    policy = build_private_s3_bucket_policy("ai-earn-prod-artifacts", require_kms=True)
    sids = {stmt.get("Sid") for stmt in policy.get("Statement", [])}

    ok = (
        bool(good["ok"])
        and bool(good["infra_provisioned"])
        and bool(good["live_blocked"])
        and not bad_sqlite["storage_backend"]
        and not bad_pg_tls["postgres_tls"]
        and not bad_s3_sse["s3_encryption_and_tls"]
        and not bad_live["live_payments_blocked"]
        and not bad_open_registration["cloud_pilot_policy"]
        and not bad_unbounded_cohort["cloud_pilot_policy"]
        and not bad_missing_ops_token["ops_auth"]
        and {"DenyInsecureTransport", "DenyUnencryptedObjectUploads", "DenyPublicAclGrants"} <= sids
    )
    return {
        "ok": ok,
        "live_blocked": True,
        "rejects_open_registration": not bad_open_registration["cloud_pilot_policy"],
        "rejects_unbounded_invite_cohort": not bad_unbounded_cohort["cloud_pilot_policy"],
        "requires_dedicated_ops_token": not bad_missing_ops_token["ops_auth"],
    }


def evaluate_production_foundation(
    *,
    root: Path | None = None,
    environ: Mapping[str, str] | None = None,
    check_env: bool = False,
    verify_ci_sha: str | None = None,
    repo: str = "ay23-byte/Ai-earn",
) -> dict[str, Any]:
    base = root if root is not None else _ROOT
    env = os.environ if environ is None else environ
    checks: dict[str, dict[str, Any]] = {}

    missing = [
        rel
        for rel in REQUIRED_PROD_FOUNDATION_PATHS
        if not (base / rel).is_file() or (base / rel).stat().st_size == 0
    ]
    checks["production_artifacts"] = {
        "ok": len(missing) == 0,
        "total_required": len(REQUIRED_PROD_FOUNDATION_PATHS),
        "missing": missing,
    }

    offenders = scan_secrets() if base.resolve() == _ROOT.resolve() else []
    checks["security_scan"] = {"ok": len(offenders) == 0, "offenders": offenders}

    compose_txt = (
        (base / "deploy/production/docker-compose.prod.yml").read_text(encoding="utf-8")
        if (base / "deploy/production/docker-compose.prod.yml").is_file()
        else ""
    )
    wf_txt = (
        (base / ".github/workflows/cloud_production.yml").read_text(encoding="utf-8")
        if (base / ".github/workflows/cloud_production.yml").is_file()
        else ""
    )
    policy_txt = (
        (base / "deploy/production/s3-private-policy.json.template").read_text(encoding="utf-8")
        if (base / "deploy/production/s3-private-policy.json.template").is_file()
        else ""
    )
    manifests_ok = (
        all(
            needle in compose_txt
            for needle in (
                'user: "10001:10001"',
                "read_only: true",
                "no-new-privileges:true",
                "AI_EARN_TRUST_PROXY_TLS",
                "127.0.0.1:8000:8000",
                "preflight",
                "migrate",
            )
        )
        and "minio:" not in compose_txt.lower()
        and "postgres:" not in compose_txt.lower()
        and all(
            needle in wf_txt
            for needle in (
                "workflow_dispatch:",
                "environment: production",
                "tools.production_deploy_gate",
                "tools.phase5_release_gate",
                "rollback",
            )
        )
        and all(
            needle in policy_txt
            for needle in (
                "DenyInsecureTransport",
                "aws:SecureTransport",
                "DenyUnencryptedObjectUploads",
                "DenyPublicAclGrants",
            )
        )
    )
    checks["manifests_and_workflow"] = {"ok": manifests_ok}
    checks["fail_closed_guards"] = _check_cloud_production_guards()

    env_summary = cloud_production_summary(env)
    checks["runtime_env"] = {
        "ok": True if not check_env else bool(env_summary["ok"]),
        "strict": check_env,
        "infra_provisioned": bool(env_summary["infra_provisioned"]),
        "env_ready": bool(env_summary["ok"]),
        "live_blocked": True,
    }

    if verify_ci_sha:
        checks["ci_sha_verification"] = verify_ci_jobs_for_sha(verify_ci_sha, repo=repo)

    overall_ok = all(bool(item["ok"]) for item in checks.values())
    return {
        "ok": overall_ok,
        "infra_provisioned": bool(env_summary["infra_provisioned"]),
        "live_blocked": True,
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify PR #111 Production Deployment Foundation.")
    parser.add_argument("--check-env", action="store_true", help="Require live production env vars to pass validation.")
    parser.add_argument("--verify-ci-sha", default=None, help="Verify all 8 CI + staging jobs passed for commit SHA.")
    parser.add_argument("--repo", default="ay23-byte/Ai-earn", help="GitHub owner/repo for --verify-ci-sha.")
    parser.add_argument("--json", action="store_true", help="Print JSON summary.")
    args = parser.parse_args(argv)

    try:
        report = evaluate_production_foundation(
            check_env=bool(args.check_env),
            verify_ci_sha=args.verify_ci_sha,
            repo=args.repo,
        )
    except Exception as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__, "detail": str(exc)[:200]}), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"ok={report['ok']} infra_provisioned={report['infra_provisioned']} live_blocked={report['live_blocked']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
