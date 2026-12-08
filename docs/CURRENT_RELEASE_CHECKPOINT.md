# Current Release Checkpoint

**Checkpoint date:** 2026-12-04
**Audited code baseline:** `main` at PR #120 merge commit `082d34381aece63ca85497070c4eebfb25a37759` plus Phases A–E Commercial & Acceptance Hardening (`arena/ae75ae92-ai-earn`)
**State schema:** v33 (`LATEST_SCHEMA_VERSION = 33`, 32 pre-migration SQLite backups `before-v2..before-v33`, 82-table SQLite/PostgreSQL parity)
**Release candidate:** Offline local-first mode, complete Phase A HTTP/Cloud E2E suites, and Cloud Staging soak are technically verified; **public hosted production cutover and live-money payments remain blocked (`live_blocked: true`)** pending independent external pentest (`docs/PENTEST_HANDOFF.md`), production infrastructure provisioning, ASUS Windows physical walkthrough (`docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md`), and M11 human sign-off (`docs/PRODUCTION_READINESS.md`, `docs/COMMERCIAL_READINESS_AND_SIGNOFF.md`).

---

## 1. Product Boundary

Ai-earn is a local-first and optional hybrid-cloud workflow and small-business management application. It organizes opportunities, services, proposals, customer CRM, customer-linked projects and tasks, orders, invoices, finance records, product factory packages, marketplace listings, AI-assisted drafts, and local/cloud reporting.

- Local-first desktop mode (`python -m ai_earn serve`, `127.0.0.1` loopback-only) and optional outbound-only workstation agent (`python -m ai_earn agent`) remain **Python 3.11+ standard-library only**.
- Cloud mode (`AI_EARN_STORAGE_BACKEND=postgres`, `AI_EARN_ARTIFACT_BACKEND=s3`) fails closed when PostgreSQL or S3 is unreachable and never falls back to SQLite.
- Live payments remain disabled in code (`ProviderConfig(mode="live")` raises `ProviderError`); sandbox/provider events and CSV settlement matches never auto-promote payments to verified income without explicit human confirmation.

---

## 2. Phase 5 & Phase 6 Delivered Increments (PRs #103–#114)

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
| **Phase A–E** | Complete Business Integration Suite (`tests/test_phase_a_complete_integration.py`), `requirements-cloud.txt` `opentelemetry-api==1.45.3` compatibility pin, updated Windows Gate & CI matrix, refreshed Pentest/ASUS-Windows/User guides, and `docs/COMMERCIAL_READINESS_AND_SIGNOFF.md` | Current branch |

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
| **Phase 5/6 automated security, staging & ops gates** | Verified via automated CI + `tools/phase5_release_gate.py`, `tools/production_deploy_gate.py`, `tools/security_verification.py`, `tools/ops_status.py` | Confirm green CI on candidate SHA before cutover |
| **Live payments / verified settlement** | **Blocked (`live_blocked: true`)** | Keep disabled until M11 manual review & `docs/PRODUCTION_READINESS.md` sign-off |
| **Independent security review / pentest** | Pending external engagement (`external_pentest_completed: false`) | Run scoped external pentest per `docs/PENTEST_HANDOFF.md` & `docs/CLOUD_SECURITY_MODEL.md` |
| **Manual browser contrast & AT check** | Pending human walkthrough | Confirm theme contrast and keyboard/screen-reader flow per `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md` |
| **Production hosting & secrets** | Not yet provisioned (`infra_provisioned: false`) | Provision managed PG (PITR >= 30d), KMS-encrypted private S3, TLS, and secrets injection per `docs/PRODUCTION_DEPLOYMENT.md` |

This checkpoint is an evidence log, not a security certification, deployment authorization, payment authorization, or income guarantee.

---

## Subsequent candidate update — 2026-12-07

The Phase A–E candidate baseline `59679c7226862ec38494af7b43b9bb165c1e2ac0` remains the `main` base. Follow-up PR [#122](https://github.com/ay23-byte/Ai-earn/pull/122) is open from `arena/b4db1f98-ai-earn`, with verified PR candidate `64a97f81593a77ba8c783dca6e24f36946702c15` and code-fix commit `f6c48e5703607dec1a9c5374668bb738358b1553`; it contains the exact average-paise rounding and dashboard CSV formula/field-escaping fixes described in [`FINAL_CODE_AUDIT.md`](FINAL_CODE_AUDIT.md). Its local full suite reported 1,253 tests with 22 environment-dependent skips; strict dependency audit reported no known vulnerabilities. On exact candidate `64a97f8`, GitHub CI passed Ubuntu and Windows Python 3.11/3.13, PostgreSQL 16, Cloud API/S3/Worker, Docker audit, and Compose staging smoke/failover. PR review is absent; GitHub reports merge state `CLEAN` after checks passed. This is not production or launch approval.

Current local production gates remain intentionally fail-closed: `production_deploy_gate --check-env` reports `infra_provisioned=false`, `env_ready=false`, and `live_blocked=true`; Cloud API preflight reports development mode and no PostgreSQL DSN or production storage backends. Independent pentest, physical Windows/NVDA acceptance, production backup/restore, real-user pilot and M11 sign-off are still pending or blocked. This update does not change the historical Phase A–E evidence above and is not a release approval.
