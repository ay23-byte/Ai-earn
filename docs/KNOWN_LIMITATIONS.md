# Known Limitations — Ai-earn (historical schema-v33 snapshot)

> **Current checkout reconciliation:** The numbered limitations and PR #122 status below are historical. The fetched `origin/main` is `17163c5a737122764967e16ffc7684bde0467fa7` (schema v38); this local checkout is dirty on `arena/47701250-ai-earn` at `7d1dd9893af782807f38ec9e86204f96a21e2419`. Current local test evidence and remaining gaps are in [`TESTING.md`](TESTING.md) and [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md). Neither establishes deployment, external acceptance, or live revenue.

The numbered limitations were originally recorded against historical baseline `arena/9f34c88e-ai-earn` / `main` `d2d4e89`. The post-merge PR #122 status and audit findings below are preserved as history; consult the current-checkout reconciliation above for bounded local evidence.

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

## Historical pre-merge candidate snapshot — 2026-12-07 (preserved; superseded below)

The historical baseline above is `arena/9f34c88e-ai-earn` / `d2d4e89`; do not mistake it for the current PR candidate. Follow-up PR [#122](https://github.com/ay23-byte/Ai-earn/pull/122) is open at tested head `64a97f81593a77ba8c783dca6e24f36946702c15` (code fixes in `f6c48e5703607dec1a9c5374668bb738358b1553`) and contains two regression-tested corrections: average project value now rounds exact integer-paise aggregates half-up, and browser revenue CSV fields are quoted/escaped with formula-like text neutralized. All configured CI including Windows 3.11/3.13 passed; human review is not recorded. Current `production_deploy_gate`/Cloud API preflight confirm infrastructure is still unprovisioned; external pentest, physical Windows/NVDA walkthrough, real-user pilot and M11 remain pending/blocked. No live payments are enabled. See [`FINAL_CODE_AUDIT.md`](FINAL_CODE_AUDIT.md) and the other `FINAL_*_REPORT.md` files for candidate-specific evidence.

## Historical post-PR #122 status and additional audit findings (superseded)

PR #122 was merged at the time of that snapshot; `main` then was `9872a620d9498a261b797c1b2d732b0796fcb73b`. Exact-SHA Python CI passed six jobs and Cloud Staging CI passed three. The isolated Compose smoke/failover passed, but the successful deploy-hook job does not prove a remote deployment because its workflow can cleanly skip when `STAGING_DEPLOY_WEBHOOK` is unset; the log was unavailable. No remote staging deployment or sustained soak is verified. Production infrastructure remains unprovisioned, external pentest not performed, physical Windows/NVDA and human accessibility walkthrough incomplete, real-user pilot incomplete, and M11 unsigned. `ready_for_controlled_staging_soak` is true; `ready_for_public_launch` is false; keep `live_blocked: true`. See [`CURRENT_RELEASE_CHECKPOINT.md`](CURRENT_RELEASE_CHECKPOINT.md).

**Customer CSV import idempotency is key-scoped, not content deduplication.** `Customers.import_csv` derives per-row operation keys from the caller's prefix, row index, and normalized-row digest. Repeating the same rows in the same order with the same prefix returns the same customer IDs and does not add duplicate records (covered by `tests.test_followups.FollowupTests.test_csv_import_export`). A different prefix, changed row, or changed row position may produce new records; there is no natural-key deduplication, and the response's `created` list includes IDs returned by an idempotent replay. The current audit branch now validates the full CSV before writing and commits all rows in one state transaction, so validation or storage failure rolls back the batch. The HTTP route derives the prefix from `Idempotency-Key`; this branch's dashboard reuses its key for an unchanged payload while a request is pending or failed, then clears it after success. These atomicity and UI retry improvements are local audit changes, not part of the main SHA above. A browser reload before the outcome is confirmed loses this in-memory key, so cross-reload retries are not guaranteed idempotent. This remains a scoped, request-key guarantee—not exactly-once or cross-import deduplication.
