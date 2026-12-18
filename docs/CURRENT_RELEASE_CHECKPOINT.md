# Current Release Checkpoint

> **Historical checkpoint warning:** The “current main” claims below describe the PR #122-era snapshot (`9872a620…`) and are not current. At the latest recorded Feature 006 verification, fetched `origin/main=72802fe3faeb8b6bdc53132f1c9ad841a94ee070` (schema v38); PR #145 is open/unmerged at remote head `8774495c47c9d22ad53db94b6091958f4fa20797`. The active local checkout remains dirty at `7d1dd9893af782807f38ec9e86204f96a21e2419`; its mixed worktree includes local v39/worker-backup changes that are not in PR #145. See [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md), [`TESTING.md`](TESTING.md), and [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md). CI, local test results, and this historical checkpoint do not prove deployment or external acceptance.

**Historical `main` baseline in this checkpoint:** PR #122 merge commit `9872a620d9498a261b797c1b2d732b0796fcb73b` (PR #122 head `f319300b42b9d2ce601cb46840aded6ece322d80`; PR #121 merged at `59679c7226862ec38494af7b43b9bb165c1e2ac0`).
**Historical state schema:** v33 (`LATEST_SCHEMA_VERSION = 33`, 32 pre-migration SQLite backups `before-v2..before-v33`, 82-table SQLite/PostgreSQL parity)
**Release posture in this historical checkpoint:** PR #122 was merged and exact-SHA GitHub CI passed. The then-local launch-readiness gate reported `ready_for_controlled_staging_soak: true`, but CI Compose smoke/failover is not evidence of a remote staging deployment or sustained soak. **Public launch remained false and live-money payments remained blocked (`live_blocked: true`)**: production infrastructure was unprovisioned; independent pentest, physical Windows/NVDA and human accessibility walkthrough, real-user pilot, and M11 sign-off remained incomplete. This checkpoint is not current release status, deployment, or payment authorization.

---

## 1. Product Boundary

Ai-earn is a local-first and optional hybrid-cloud workflow and small-business management application. It organizes opportunities, services, proposals, customer CRM, customer-linked projects and tasks, orders, invoices, finance records, product factory packages, marketplace listings, AI-assisted drafts, and local/cloud reporting.

- Local-first desktop mode (`python -m ai_earn serve`, `127.0.0.1` loopback-only) and optional outbound-only workstation agent (`python -m ai_earn agent`) remain **Python 3.11+ standard-library only**.
- Cloud mode (`AI_EARN_STORAGE_BACKEND=postgres`, `AI_EARN_ARTIFACT_BACKEND=s3`) fails closed when PostgreSQL or S3 is unreachable and never falls back to SQLite.
- Live payments remain disabled in code (`ProviderConfig(mode="live")` raises `ProviderError`); sandbox/provider events and CSV settlement matches never auto-promote payments to verified income without explicit human confirmation.

---

## 2. Delivered Increments (PRs #103–#122)

| PR | Scope | Merge Commit / Status |
|---|---|---|
| **PR #103** | Hybrid target architecture, trust boundaries, and migration roadmap (`HYBRID_ARCHITECTURE.md`, `CLOUD_SECURITY_MODEL.md`, `HYBRID_MIGRATION_PLAN.md`) | `07dd769` (merged) |
| **PR #104** | Backend-neutral `DatabaseBackend`, `UnitOfWork`, and `ArtifactStore` (`ai_earn/storage/*`); SQLite `v33` 100% preserved | `589b92f` (merged) |
| **PR #105** | PostgreSQL `v33` DDL, `auth` schema isolation, `FORCE ROW LEVEL SECURITY` (`ai_earn_app` `NOBYPASSRLS`), `SKIP LOCKED`, SQLite→Postgres migration CLI | `20e0741` (merged) |
| **PR #106** | FastAPI Cloud API (`__Host-ai_earn_session`, CSRF/Origin/Host/CSP/body caps), `S3ArtifactStore` (private bucket, presigned GET `<= 300s`, GDPR purge), and `CloudWorker` | `509ef45` (merged) |
| **PR #107** | Multi-stage non-root `Dockerfile`, `docker-compose.staging.yml` (Postgres 16 + Chainguard MinIO + API + Worker), `/healthz`/`/readyz` probes, `SECURITY DEFINER` worker functions, staging CI/CD, and `tools/postgres_backup_drill.py` | `561334ec` (merged) |
| **PR #108** | Optional outbound-only Local Agent (`ai_earn agent {pair\|run\|status}`), 5-min single-use pairing -> hashed revocable Bearer tokens, canonical path/reparse/SQLite sandboxing, loopback Ollama, and `AI_EARN_LOCAL_AGENTS_ENABLED` kill switch | `762bf717` (merged) |
| **PR #109** | Worker crash/expired-lease recovery (`requeue_expired_leases` + `ai_earn_claim_next_worker_job`), PostgreSQL `bool`→`BIGINT` & `GROUP BY` fixes, `tools/phase5_rehearsal.py`, MinIO S3 versioning recovery, full `pg_dump`/restore parity (`--require-archive-mode`), and `docs/PHASE_5_ACCEPTANCE_REPORT.md` | `59af3001285d3e8d18ee9b321d0ad71f033d8996` (merged) |
| **PR #110** | Phase 5 Closure & Release Gate (`tools/phase5_release_gate.py`, `tests/test_pr110_phase5_closure.py`), updated Windows focus gate, and recorded CI/rehearsal evidence | `a6abaf58` (merged) |
| **PR #111** | Production Deployment Foundation (`validate_cloud_production`, `deploy/production/*`, `cloud_production.yml`, `tools/production_deploy_gate.py`, S3 KMS/policy, PG app-role verifier, `AI_EARN_TRUST_PROXY_TLS`) | `02735b4c` (merged) |
| **PR #112** | Observability & Operations (`ai_earn/observability.py`, redacted HTTP/worker logs, `/api/v1/ops/*`, `tools/ops_status.py`, Runbook 12) | `1e2a0e82` (merged) |
| **PR #113** | Security Audit, Pentest Readiness & Pre-Launch Verification (`tools/security_verification.py`, Trust Zone 0–4 regression & pentest suite, updated `docs/PENTEST_HANDOFF.md`) | `dd54ad0e` (merged) |
| **PR #114** | Performance, Load Resilience & Unified Launch Readiness Gate (`tools/launch_readiness.py`, `run_load_benchmark`, `docs/LAUNCH_READINESS.md`) | `fe8a2a79` (merged) |
| **PR #115** | Release Evidence Manifest & Production Promotion Hardening (`tools/release_bundle.py`, hardened `cloud_production.yml` gates & artifact upload) | `80010e64` (merged) |
| **PR #116** | Cloud Runtime Resilience, Shared Observability & Graceful Shutdown (`runtime.py` lifespan/shared collector, `worker/__main__.py` metrics & alert dispatch, `docker-compose.prod.yml` env forwarding) | `07a44ee8` (merged) |
| **PR #117** | Production Secrets & Alert Webhook SSRF Hardening (`validate_alert_webhook_url` SSRF + no-redirect protection, `AI_EARN_OPS_TOKEN`/`AI_EARN_ALERT_WEBHOOK_URL` production validation, Windows gate optional-FastAPI skip parity) | `e3a6f940` (merged) |
| **PR #118** | Cloud API Rate-Limiting, Unhandled-Error Security Headers & Ops/Preflight Isolation (`SlidingWindowRateLimiter`, HTTP `429` + `Retry-After` on auth & pairing, exclusive `AI_EARN_OPS_TOKEN` enforcement, JSON `500` with `SECURITY_HEADERS`, Compose `preflight` env forwarding & graceful shutdown) | `f0375a1d` (merged) |
| **PR #119** | Phase 7 Controlled Pilot Guardrails & Product Validation Telemetry (`PilotAccessConfig` invite-only/closed/user-cap registration enforcement, `GET /api/v1/pilot/policy`, `ai_earn/pilot_telemetry.py` RLS-safe anonymized cohort funnel, `GET /api/v1/ops/pilot`, `tools/pilot_status.py`, `docs/PHASE_7_PILOT_PLAYBOOK.md`) | `07d3260` (merged) |
| **PR #120** | Cloud PostgreSQL `Decimal`/JSON Serialization Safety, Origin/Default-Port Normalization, Dashboard UX Hardening & Phases 5–16 E2E/DR/Docs Verification | `082d3438` (merged) |
| **PR #121** | Phases A–E: Complete Business Integration Tests, FastAPI/OTel Pin & Commercial Readiness Docs | `59679c72` (merged) |
| **PR #122** | Analytics rounding and browser CSV export field/formula hardening | `9872a620d9498a261b797c1b2d732b0796fcb73b` (merged) |

---

## 3. Verified CI, Staging & Rehearsal Evidence

- **PR #108 (`762bf717` / head `4093fdd`):** All 8 CI jobs passed — `Python 3.11 on ubuntu-latest`, `Python 3.13 on ubuntu-latest` (including `axe-core` WCAG audit), `Python 3.11 on windows-latest` (`32m26s`), `Python 3.13 on windows-latest` (`Strict Windows Phase 3 acceptance gate`, `1h1m47s`), `PostgreSQL 16 integration & RLS gate`, `Cloud API, S3 & Worker gate`, `Docker build, non-root & dependency audit`, and `Docker Compose staging smoke & failover probe`.
- **PR #109 (`59af3001285d3e8d18ee9b321d0ad71f033d8996` / head `13bb3835cdd94ca8d1d3f1adc4789cb092a992f2`):**
  - Local full suite (`python -m unittest discover -s tests`): **1,188 tests ran, OK** (`22` skipped for optional live/disposable PG/provider credentials).
  - Static & Security gates: `ruff check ai_earn tests tools`, `mypy` (`170` files), `mypy --strict` (`54` + `21` files), `compileall`, `tools.security_check`, `tools.security_check --audit`, and `pip-audit -r requirements-cloud.txt -r requirements-postgres.txt --strict` (`No known vulnerabilities found`).
  - Accessibility (`tools/accessibility_audit.mjs` with `axe-core` + `jsdom`, WCAG 2.0/2.1 A/AA): **0 violations** across `dashboard/index.html` (7 passes), `dashboard/app.html` (24 passes), and `dashboard/connected.html` (18 passes).
  - GitHub Actions on `main` (`59af3001285d3e8d18ee9b321d0ad71f033d8996`):
    - `Cloud Staging Build, Security & Smoke` ([run #47088916281](https://github.com/ay23-byte/Ai-earn/actions/runs/47088916281)): **all 3 jobs passed** (`Docker build, non-root & dependency audit`, `Docker Compose staging smoke & failover probe` running `tools.staging_smoke` + `tools.phase5_rehearsal` + `verify_s3_artifact_recovery` + `tools.postgres_backup_drill --full-restore-drill --require-archive-mode` + `/readyz` `503` failover, and `Staging deploy hook (main only)`).
    - `Python tests` ([run #47088916119](https://github.com/ay23-byte/Ai-earn/actions/runs/47088916119)): `PostgreSQL 16 integration & RLS gate`, `Cloud API, S3 & Worker gate`, `Python 3.11 on ubuntu-latest`, and `Python 3.13 on ubuntu-latest` passed; Windows CI legs (`3.11` & `3.13`) must also be verified green on the PR #110 release gate via `python -m tools.phase5_release_gate --verify-ci-sha <sha> --json`.

- **Historical post-merge main snapshot (`9872a620d9498a261b797c1b2d732b0796fcb73b`, PR #122):** [Python tests run #47979928133](https://github.com/ay23-byte/Ai-earn/actions/runs/47979928133) passed all six jobs (Ubuntu/Windows Python 3.11/3.13, PostgreSQL 16, and Cloud API/S3/Worker). [Cloud Staging run #47979928135](https://github.com/ay23-byte/Ai-earn/actions/runs/47979928135) passed all three jobs, including Docker audit and Compose smoke/failover. The main-only deploy-hook job also reports success, but its workflow deliberately exits successfully when `STAGING_DEPLOY_WEBHOOK` is unset; its logs were unavailable during this audit. Therefore no remote staging deployment or sustained soak is claimed.
- **Local post-merge audit worktree:** `python -m unittest discover -v` passed **1,255 tests** with **22 skips** in 530.270s. This run included working-tree customer CSV formula neutralization, atomic CSV batch import, and same-payload retry-key handling; these changes are not in the main merge SHA or its exact-SHA GitHub runs. Optional live-environment/Windows-only cases remain covered only by applicable CI legs or remain skipped locally.

---

## 4. Reproducible Release Gate & Remaining Human Gates

Run on any candidate checkout:

```sh
python -m tools.phase5_release_gate --json
python -m tools.production_deploy_gate --json
python -m tools.security_verification --json
python -m tools.launch_readiness --json
python -m tools.release_bundle --skip-load-benchmark --output /tmp/release-evidence.json --json
python -m tools.release_bundle --verify /tmp/release-evidence.json --json
python -m tools.ops_status --json
# With GitHub CLI authenticated to verify all 8 CI jobs for a commit SHA:
python -m tools.phase5_release_gate --verify-ci-sha <commit_sha> --json
```

| Gate | Status | Required Action Before Production / Live Payments |
|---|---|---|
| **Exact-SHA software CI** | PR #122 merge SHA `9872a620d9498a261b797c1b2d732b0796fcb73b` passed all six Python workflow jobs and all three Cloud Staging workflow jobs | Re-run required checks on any later release SHA |
| **Controlled staging readiness** | `ready_for_controlled_staging_soak: true`; isolated Compose smoke/failover passed. A remote staging deployment and sustained soak are **not verified** | Provision/confirm a real staging target, invoke the configured deploy hook, and record an observed soak before calling staging deployed |
| **Public launch** | **Not ready** (`ready_for_public_launch: false`) | Complete infrastructure, external security, human acceptance, pilot, and M11 gates |
| **Live payments / verified settlement** | **Blocked (`live_blocked: true`)** | Keep disabled until all prerequisites and M11 manual sign-off in `docs/PRODUCTION_READINESS.md` |
| **Independent security review / pentest** | **Not performed** (`external_pentest_completed: false`) | Run scoped external pentest per `docs/PENTEST_HANDOFF.md` & `docs/CLOUD_SECURITY_MODEL.md` |
| **Human accessibility / physical Windows walkthrough** | **Pending**; axe automation is not a human browser/NVDA acceptance drill | Complete the keyboard, contrast, screen-reader/NVDA, Windows workflow, and recovery walkthrough in `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md` |
| **Production hosting & secrets** | **Not provisioned** (`infra_provisioned: false`, `env_ready: false`) | Provision managed PG (PITR >= 30d), KMS-encrypted private S3, TLS, and secrets injection per `docs/PRODUCTION_DEPLOYMENT.md` |
| **Real-user pilot** | **Incomplete**; guardrails and telemetry do not prove pilot completion | Execute and document the pilot per `docs/PHASE_7_PILOT_PLAYBOOK.md` |
| **M11 human sign-off** | **Not signed** (`m11_live_payments_signed_off: false`) | Obtain required human approvals; retain `live_blocked: true` until explicitly approved |

This checkpoint is an evidence log, not a security certification, deployment authorization, payment authorization, or income guarantee.

---

## Historical pre-merge candidate snapshot — 2026-12-07 (preserved; superseded by the historical post-merge snapshot below)

The Phase A–E candidate baseline `59679c7226862ec38494af7b43b9bb165c1e2ac0` remains the `main` base. Follow-up PR [#122](https://github.com/ay23-byte/Ai-earn/pull/122) is open from `arena/b4db1f98-ai-earn`, with verified PR candidate `64a97f81593a77ba8c783dca6e24f36946702c15` and code-fix commit `f6c48e5703607dec1a9c5374668bb738358b1553`; it contains the exact average-paise rounding and dashboard CSV formula/field-escaping fixes described in [`FINAL_CODE_AUDIT.md`](FINAL_CODE_AUDIT.md). Its local full suite reported 1,253 tests with 22 environment-dependent skips; strict dependency audit reported no known vulnerabilities. On exact candidate `64a97f8`, GitHub CI passed Ubuntu and Windows Python 3.11/3.13, PostgreSQL 16, Cloud API/S3/Worker, Docker audit, and Compose staging smoke/failover. PR review is absent; GitHub reports merge state `CLEAN` after checks passed. This is not production or launch approval.

Current local production gates remain intentionally fail-closed: `production_deploy_gate --check-env` reports `infra_provisioned=false`, `env_ready=false`, and `live_blocked=true`; Cloud API preflight reports development mode and no PostgreSQL DSN or production storage backends. Independent pentest, physical Windows/NVDA acceptance, production backup/restore, real-user pilot and M11 sign-off are still pending or blocked. This historical update does not change the Phase A–E evidence above and is not a release approval.

## Historical post-merge status after PR #122 (superseded)

PR [#122](https://github.com/ay23-byte/Ai-earn/pull/122) is **merged**: its head was `f319300b42b9d2ce601cb46840aded6ece322d80`, and its merge commit was `main` SHA `9872a620d9498a261b797c1b2d732b0796fcb73b` at that checkpoint. GitHub records no submitted PR reviews; merge status is not a substitute for the external, operator, or launch gates below.

- Exact-SHA GitHub CI passed: [Python tests #47979928133](https://github.com/ay23-byte/Ai-earn/actions/runs/47979928133), six of six jobs; [Cloud Staging Build, Security & Smoke #47979928135](https://github.com/ay23-byte/Ai-earn/actions/runs/47979928135), three of three jobs. The Compose smoke/failover is a CI environment check. The deploy-hook job's success is inconclusive: the workflow exits successfully when `STAGING_DEPLOY_WEBHOOK` is unset, and its log was unavailable during this audit. **No remote staging deployment or sustained staging soak is verified.**
- Local `python -m unittest discover -v` on the audit worktree passed **1,255 tests with 22 skips** in 530.270s. This worktree is based on `9872a620` and includes additional customer CSV formula-neutralization, all-or-nothing import, and same-payload retry-key changes; these are not in the merge SHA or exact-SHA GitHub runs above.
- `security_verification` passed 12/12 checks. The launch-readiness gate reports `ready_for_controlled_staging_soak: true` and `ready_for_public_launch: false`; the load benchmark was skipped. The production deploy gate still reports `infra_provisioned: false` and `env_ready: false`.
- External pentest: **not performed**. Physical Windows/NVDA and human browser accessibility walkthrough: **not completed** (automated axe results are not human acceptance). Production hosting/recovery evidence: **not provisioned/verified**. Real-user pilot: **incomplete**. M11 human sign-off: **not signed**. Keep `live_blocked: true`.

Older `FINAL_*` candidate reports and dated Feature Matrix/Architecture snapshots are intentionally preserved as historical evidence. This PR #122 post-merge snapshot is also historical and must not be used for present release posture; use the current checkout notes in `TESTING.md` and `COMPLETION_LEDGER.md` instead. Neither document is production certification, deployment authorization, payment authorization, or an income guarantee.
