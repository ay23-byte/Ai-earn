# Known Limitations — Ai-earn (2026-11-30, Schema v33)

This document lists verified functional, security, and operational boundaries of the current Ai-earn codebase (`arena/9f34c88e-ai-earn` from `main` `d2d4e89`).

1. **Live Payments Disabled (`live_blocked: true`):**
   - `ProviderConfig(mode="live")` raises `ProviderError` in `ai_earn/payment_providers.py`.
   - Sandbox provider webhooks and CSV settlement matches never auto-promote payments to verified income (`verified=1` requires explicit operator confirmation on settled records).
   - Enablement requires M11 sign-off per `docs/PRODUCTION_READINESS.md`.
2. **Independent External Pentest & Production Infrastructure Pending:**
   - `external_pentest_completed: false` and `infra_provisioned: false` (`tools.launch_readiness --json`).
   - Managed PostgreSQL (`>= 30d` PITR), KMS-encrypted private S3 buckets, TLS termination, and platform secrets (`PRODUCTION_DEPLOY_WEBHOOK`, `PRODUCTION_POSTGRES_ADMIN_DSN`) are not provisioned in-repo.
3. **Human Browser Accessibility & Windows Operator Acceptance:**
   - `tools/accessibility_audit.mjs` (`axe-core` + `jsdom`) checks DOM accessibility (`0` WCAG 2.0/2.1 A/AA violations), while `color-contrast` under live browser rendering and keyboard/NVDA walkthroughs require human verification per `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md`.
4. **Sandbox Environment Constraints (No Local Docker/PostgreSQL Daemon):**
   - In this sandbox, PostgreSQL wire/RLS/PITR tests were verified via `tests/test_pr105_postgres_persistence.py` (schema/RLS DDL + adapter), `tests/test_pr121_e2e_journeys_and_schema_parity.py` (simulated PostgreSQL `Decimal`-returning cursor + v33 82-table/76-RLS parity), and `tests/test_postgres_integration.py` (skipped `22` optional tests when no live PostgreSQL/provider credentials exist locally). Real PostgreSQL 16 + MinIO Docker Compose smoke/PITR drills execute in `.github/workflows/cloud_staging.yml` (`tests.yml` + `cloud_staging.yml`).
5. **Local Rate Limiter & Auth/State Two-Store Model:**
   - In-process `SlidingWindowRateLimiter` protects individual API workers rather than acting as a distributed WAF/edge rate limiter.
   - Local SQLite mode uses separate `auth` and `state` databases; `ai_earn/backup.py` provides `detect_stale_auth_backup` / `handle_stale_restore` / `revoke_all_sessions` to mitigate stale-backup session revival.
6. **Local Backup Encryption Stub:**
   - `ai_earn/backup.py` uses a stdlib PBKDF2 + HMAC-SHA256 keystream wrapper so local stdlib-only mode stays dependency-free; production hosted deployments must rely on managed PostgreSQL/S3 KMS encryption or `age`/OS KMS.
7. **Estimated Cost Telemetry Only:**
   - `ObservabilityCollector` cost metrics (`cost_basis: "local_telemetry"`, `estimated_only: true`) track local runtime units and `ai_token_usage`; reconcile actual spend against cloud/AI provider billing dashboards.

## Subsequent candidate update — 2026-12-07

The historical baseline above is `arena/9f34c88e-ai-earn` / `d2d4e89`; do not mistake it for the current PR candidate. Follow-up PR [#122](https://github.com/ay23-byte/Ai-earn/pull/122) is open at tested head `64a97f81593a77ba8c783dca6e24f36946702c15` (code fixes in `f6c48e5703607dec1a9c5374668bb738358b1553`) and contains two regression-tested corrections: average project value now rounds exact integer-paise aggregates half-up, and browser revenue CSV fields are quoted/escaped with formula-like text neutralized. All configured CI including Windows 3.11/3.13 passed; human review is not recorded. Current `production_deploy_gate`/Cloud API preflight confirm infrastructure is still unprovisioned; external pentest, physical Windows/NVDA walkthrough, real-user pilot and M11 remain pending/blocked. No live payments are enabled. See [`FINAL_CODE_AUDIT.md`](FINAL_CODE_AUDIT.md) and the other `FINAL_*_REPORT.md` files for candidate-specific evidence.
