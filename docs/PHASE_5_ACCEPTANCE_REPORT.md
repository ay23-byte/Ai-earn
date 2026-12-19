# Phase 5 Acceptance Report — Hybrid Cloud & Optional Local Agent

**Date:** 2026-12-03  
**Baseline:** `main` post-PR #109 (`59af3001285d3e8d18ee9b321d0ad71f033d8996`, PR #109 head `13bb3835cdd94ca8d1d3f1adc4789cb092a992f2`) + PR #110 Phase 5 Closure & Release Gate (`tools/phase5_release_gate.py`)
**Schema Version:** v33 (`LATEST_SCHEMA_VERSION = 33`, 82-table SQLite/PostgreSQL parity, 32 pre-migration backups)  
**Local Runtime Dependency Profile:** Python 3.11+ standard library only (`ai_earn` core & `ai_earn agent`)  
**Cloud Runtime Profile:** FastAPI + Uvicorn + Boto3 (`requirements-cloud.txt`) + Psycopg 3 / Pool (`requirements-postgres.txt`), non-root container (`UID/GID 10001`)  

> **Historical acceptance snapshot:** This report's PR #109/#110 and schema-v33 measurements are not current. Current schema-v38 migration, local test, release-gate, and limitation evidence is in `STATE_MIGRATIONS.md`, `TESTING.md`, and `COMPLETION_LEDGER.md`. A CI/staging workflow result is not proof of a remote deployment or sustained soak.

---

## 1. Phase 5 Delivery Summary (PRs #103–#109)

| PR | Scope | Key Modules & Verification |
|---|---|---|
| **PR #103** | Hybrid target architecture, security trust-boundary design, and migration roadmap | `docs/HYBRID_ARCHITECTURE.md`, `docs/CLOUD_SECURITY_MODEL.md`, `docs/HYBRID_MIGRATION_PLAN.md`, `tests/test_pr103_hybrid_architecture_docs.py` |
| **PR #104** | Backend-neutral `DatabaseBackend`, `UnitOfWork`, and `ArtifactStore` abstraction; zero direct domain `sqlite3`/`PRAGMA` calls | `ai_earn/storage/{backend,sqlite_backend,artifact_store}.py`, `ai_earn/config.py`, `tests/test_pr104_storage_abstraction.py` |
| **PR #105** | PostgreSQL `v33` persistence, `auth` schema isolation, `FORCE ROW LEVEL SECURITY` across all owner-scoped tables (`ai_earn_app` `NOBYPASSRLS`), `SKIP LOCKED` task claiming, and `PostgresDatabaseBackend` / `PostgresStateStorage` adapters | `ai_earn/storage/{postgres_schema,postgres_backend}.py`, `ai_earn/postgres_adapter.py`, `tests/test_pr105_postgres_persistence.py`, `tests/test_postgres_integration.py` |
| **PR #106** | FastAPI Cloud API monolith (`__Host-` cookie, CSRF, Origin, Host, CSP, body limits), `S3ArtifactStore` (private bucket + presigned GET `<= 300s` + GDPR purge), and durable lease-fenced `CloudWorker` | `ai_earn/cloud_api/{app,security}.py`, `ai_earn/storage/s3_store.py`, `ai_earn/worker/cloud_worker.py`, `tests/test_pr106_cloud_api_s3_worker.py` |
| **PR #107** | Multi-stage non-root `Dockerfile`, `docker-compose.staging.yml` (Postgres 16 + Chainguard MinIO + API + Worker), `/healthz`/`/readyz` fail-closed probes, `SECURITY DEFINER` worker functions, staging CI/CD workflow, and PITR backup drill | `Dockerfile`, `.dockerignore`, `docker-compose.staging.yml`, `.github/workflows/cloud_staging.yml`, `tools/postgres_backup_drill.py`, `tools/staging_smoke.py`, `tests/test_pr107_deployment_staging.py` |
| **PR #108** | Optional outbound-only Local Agent (`ai_earn agent {pair\|run\|status}`), 5-min single-use pairing -> hashed revocable Bearer tokens, canonical path/reparse/SQLite sandboxing, loopback Ollama enforcement, and `AI_EARN_LOCAL_AGENTS_ENABLED` kill switch | `ai_earn/agent/{agent_hub,local_agent,agent_cli}.py`, `ai_earn/ai_assistant.py`, `tests/test_pr108_local_agent.py` |
| **PR #109** | Worker expired-lease crash recovery (`requeue_expired_leases` + `ai_earn_claim_next_worker_job`), full `pg_dump`/restore parity + `archive_mode=on` staging verification, S3 versioned artifact recovery (`verify_s3_artifact_recovery`), end-to-end multi-tenant rehearsal & concurrency suite, security/WCAG verification, and Phase 5 acceptance docs | `ai_earn/worker/cloud_worker.py`, `tools/phase5_rehearsal.py`, `tools/postgres_backup_drill.py`, `tests/test_pr109_production_rehearsal.py`, `docs/PHASE_5_ACCEPTANCE_REPORT.md` |

---

## 2. Production Operations & Rehearsal Evidence

### 2.1 Cross-Platform & Windows CI Verification
- **Reproducible Release Gate (`tools/phase5_release_gate.py`)**:
  - `python -m tools.phase5_release_gate --json` checks schema parity (`v33`, `4` auth tables, `78` state tables), secret scan, `live_blocked: true` + `11/11` offline readiness, all required Phase 5 modules/tools/docs, and CI/staging workflow invariants.
  - `python -m tools.phase5_release_gate --verify-ci-sha <sha> --json` verifies all 8 required GitHub Actions jobs for a release SHA (`ubuntu-latest` 3.11/3.13, `windows-latest` 3.11/3.13, `PostgreSQL 16 integration & RLS gate`, `Cloud API, S3 & Worker gate`, `Docker build, non-root & dependency audit`, `Docker Compose staging smoke & failover probe`).
- **GitHub Actions CI Matrix (`.github/workflows/tests.yml`)**:
  - `ubuntu-latest` (`Python 3.11` and `Python 3.13`): full `unittest` suite (`1,188` tests ran, `OK`, `22` optional skips on PR #109), `ruff check ai_earn tests tools`, `mypy` (`170` files), strict `mypy` (`54` + `21` files), `compileall`, `tools.security_check`, and `git diff --check`.
  - `windows-latest` (`Python 3.11` and `Python 3.13`): verified both Windows CI legs pass on PR #108 (`762bf717`, `32m26s` and `1h1m47s`), including `Strict Windows Phase 3 acceptance gate` (`python -m tools.windows_phase3_gate`) verifying private NTFS ACL enforcement (`create_private_directory`, `create_private_file`, `verify_private_path`) and clean non-skipped execution across all focused suites (`tests.test_pr103_hybrid_architecture_docs`, `tests.test_pr104_storage_abstraction`, `tests.test_pr110_phase5_closure`).
  - `postgres-integration`: real PostgreSQL 16 service container (`run #47088916119` on `59af3001`) running `tests.test_postgres_integration`, `tests.test_pr105_postgres_persistence`, and `tests.test_pr109_production_rehearsal` under non-superuser `ai_earn_app` (`NOBYPASSRLS`).
  - `cloud-api-integration`: FastAPI, Uvicorn, S3, CloudWorker, Local Agent, and Phase 5 closure/rehearsal suite (`tests.test_pr106_cloud_api_s3_worker`, `tests.test_pr107_deployment_staging`, `tests.test_pr108_local_agent`, `tests.test_pr109_production_rehearsal`, `tests.test_pr110_phase5_closure`, `tests.test_pr104_storage_abstraction`, `tests.test_local_server`).
  - `Cloud Staging Build, Security & Smoke` (`run #47088916281` on `59af3001`, `run #47087382136` on `13bb3835`): passed all jobs (`Docker build, non-root & dependency audit`, `Docker Compose staging smoke & failover probe`, and `Staging deploy hook (main only)`).

### 2.2 End-to-End Business Workflows, Concurrency & Worker Recovery
- **End-to-End Business Workflows (`tools/phase5_rehearsal.py`, `tools/staging_smoke.py`, `tests/test_pr109_production_rehearsal.py`)**:
  - Verified full multi-tenant lifecycle over HTTP + Cloud API + Cloud Worker + PostgreSQL + S3/MinIO: registration/login (`__Host-ai_earn_session`, CSRF, Origin, Host) -> customer -> service -> proposal (`approve`/`send`/`accept`) -> order -> invoice (`issue`) -> payment (`received`/`settled`) -> CSV settlement reconciliation -> fee & refund logging -> detailed financial reconciliation -> product + factory `pdf_ebook` + AI `publish_service` human approval -> CloudWorker execution -> `S3ArtifactStore` presigned GET download (`PK` ZIP) -> marketplace listing -> Local Agent pairing, poll/heartbeat/complete, and immediate token revocation (`401`).
- **Concurrency & Worker Crash Recovery**:
  - Concurrent multi-tenant API load (`ThreadPoolExecutor`) across isolated tenants verified zero lock failures and zero cross-tenant leakage (`404`).
  - Multi-worker `SKIP LOCKED` / lease contention across parallel `CloudWorker` threads verified every queued job is claimed and completed **exactly once**.
  - Simulated worker crash (`lease_until <= now`) verified stale `lease_id` completion/heartbeat fails closed (`False`), healthy workers automatically recover and re-claim expired leases (`requeue_expired_leases` / `ai_earn_claim_next_worker_job`), and repeated crash exhaustion (`attempts >= max_attempts`) fails closed cleanly.

### 2.3 PostgreSQL PITR & S3 Artifact Recovery Drills
- **PostgreSQL PITR & Full Disposable Restore (`tools/postgres_backup_drill.py` + `.github/workflows/cloud_staging.yml`)**:
  - Staging Postgres 16 runs with `wal_level=replica`, `max_wal_senders=4`, and `archive_mode=on`.
  - `python -m tools.postgres_backup_drill --full-restore-drill --require-archive-mode --json` executes live `pg_dump --no-owner --no-privileges` -> `CREATE DATABASE` -> `psql -v ON_ERROR_STOP=1` restore -> verifies `LATEST_SCHEMA_VERSION == 33`, `FORCE ROW LEVEL SECURITY` across all tenant, worker, and local-agent tables, and exact row-count parity across `accounts`, `sessions`, `products`, `factory_jobs`, `worker_jobs`, `state_audit`, `state_operations`, `local_agents`, and `local_agent_jobs` -> cleans up disposable DB.
- **S3 Versioned Artifact Recovery (`tools/phase5_rehearsal.py:verify_s3_artifact_recovery`)**:
  - `docker-compose.staging.yml` enables bucket versioning (`Status: Enabled`) on MinIO/S3.
  - Rehearsal uploads a ZIP artifact, overwrites and deletes it (creating a `DeleteMarker`), verifies unversioned `head_object` fails closed, retrieves the prior `VersionId` via `list_object_versions` + `get_object(VersionId=...)`, restores the head object, and validates byte-for-byte SHA-256 and ZIP `PK` parity.

### 2.4 Security & Accessibility Reviews
- **Security Checks**:
  - `python -m tools.security_check` (no forbidden secret patterns, no `.env`, no `0.0.0.0` DB exposure) and `python -m tools.security_check --audit` (`stdlib only` local runtime — clean).
  - `pip-audit --strict` against `requirements-postgres.txt` and `requirements-cloud.txt` + non-root container (`UID 10001`) + leak scan in `.github/workflows/cloud_staging.yml`.
  - Cloud API security headers (`CSP`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`), CSRF/Origin/Host validation, body-size limits (`16 KB` / `1 MB` / `80 KB` agent), SSRF guard (`validate_public_fetch_url`), prompt-injection isolation, and fail-closed `/readyz` (`503` when Postgres or S3 is unreachable).
- **Accessibility Checks (WCAG 2.0/2.1 A/AA)**:
  - `node --check dashboard/app.js` and `node --check dashboard/snapshot.js`: clean.
  - `tests/test_completion_hardening.py` (`DashboardAccessibilityTests`): passed.
  - `axe-core` + `jsdom` automated WCAG 2.0/2.1 A/AA audit (`tools/accessibility_audit.mjs`):
    - `dashboard/index.html`: **0 violations** (7 passes)
    - `dashboard/app.html`: **0 violations** (24 passes)
    - `dashboard/connected.html`: **0 violations** (18 passes)

---

## 3. Truthful Boundaries & Remaining Human/Operator Gates

Phase 5 acceptance does **not** bypass or replace the following mandatory operator sign-offs:

1. **Live Payments Gate (`M11`):** `ProviderConfig(mode="live")` and `live_blocked: true` remain enforced in code (`ai_earn/payment_providers.py`, `ai_earn/production_readiness.py`) until independent security, payments, ops, and M11 human sign-off are completed per `docs/PRODUCTION_READINESS.md`.
2. **External Penetration Test:** Pending independent external engagement using `docs/PENTEST_HANDOFF.md` and `docs/CLOUD_SECURITY_MODEL.md`.
3. **Production Cloud Infrastructure & Secrets:** Managed PostgreSQL PITR retention (`>= 30 days`), KMS-encrypted private S3 bucket policies, TLS certificates, platform secret injection, and `STAGING_DEPLOY_WEBHOOK` / production deployment secrets must be provisioned in the target cloud hosting environment before production cutover.
4. **Manual Browser Contrast & Assistive-Tech Walkthrough:** `axe-core` under `jsdom` leaves `color-contrast` and keyboard/screen-reader flow for human verification in real browsers per `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md` and `docs/PENTEST_HANDOFF.md`.
