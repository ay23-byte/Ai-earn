# Ai-earn Phase 5 — Hybrid Migration Plan (PRs #104–#109)

**Baseline:** `main` (`1ea385cd0315e9af44ebdec9f98bae3ee7d16912`, PR #102 merged, PR #103 audit complete)  
**Target:** Cloud modular monolith + Managed PostgreSQL + Private S3-compatible storage + Optional Local Agent, while preserving 100% local-first SQLite compatibility.  
**Scope Guardrail:** PR #103 creates this roadmap only; **PRs #104–#109 are NOT started or opened in this PR**, and **no production config or database migration runs here**.

---

## 1. Sequencing Overview & Dependencies

```text
PR #103 (This Audit & Design)
   │
   ▼
PR #104: Storage Abstraction (DB Protocol, UoW, ArtifactStore) ──▶ [SQLite preserved 100%]
   │
   ▼
PR #105: PostgreSQL Persistence (DDL v1-v33, RLS, SKIP LOCKED, Pool, Real-PG CI)
   │
   ├──▶ PR #106: Secure Cloud API, Auth & Cloud Worker (FastAPI, S3, Durable Scheduler)
   │       │
   │       ├──▶ PR #107: Cloud Deployment & Staging CI/CD (Docker, Probes, Backup Drills)
   │       │
   │       └──▶ PR #108: Optional Local Agent (`ai_earn agent`, Outbound TLS, Ollama/Files)
   │               │
   └───────────────┴──▶ PR #109: Production Operations & Phase 5 Acceptance
```

---

## 2. Detailed PR Breakdown (#104–#109)

### PR #104 — Storage Abstraction (`DatabaseBackend`, `UnitOfWork`, `ArtifactStore`)
- **Dependencies:** PR #103 (approved architecture & ADRs).
- **Scope & Files:**
  - Introduce `ai_earn/storage/` (`backend.py`, `sqlite_backend.py`, `artifact_store.py`) defining a backend-neutral connection/cursor wrapper (normalizing `?` placeholders, row access, `PRAGMA` isolation, and transaction boundaries).
  - Refactor `ai_earn/state_authorization.py` (`_authorized_transaction`) and `ai_earn/auth_storage.py` / `ai_earn/state_storage.py` so services depend on `UnitOfWork` instead of direct `sqlite3` imports and `PRAGMA user_version` calls.
  - Extract `_artifacts_root()` file writes in `ai_earn/product_factory.py`, `ai_earn/invoices.py`, and `ai_earn/marketplace_engine.py` behind `ArtifactStore` (`LocalArtifactStore` default).
  - Add `AI_EARN_STORAGE_BACKEND` (`sqlite` default) in `ai_earn/config.py` with fail-closed validation.
- **Risks & Mitigations:**
  - *Risk:* Subtle behavioral drift across 85 SQL-issuing modules breaks existing tests.
  - *Mitigation:* Keep `SqliteBackend` wrapping the exact existing `sqlite3` connection lifecycle and run the full `1,130+` test matrix on Linux + Windows before merging.
- **Acceptance Criteria:**
  - Zero domain service modules call `sqlite3` or `PRAGMA` directly outside `ai_earn/storage/` and `ai_earn/migrations/`.
  - All existing `unittest` suites, `windows_phase3_gate.py`, `ruff`, and `mypy` pass unchanged with `sqlite` default.
  - Setting `AI_EARN_STORAGE_BACKEND=postgres` without DSN/driver fails fast instead of falling back to SQLite.
- **Rollback Strategy:** Pure internal refactor; revert PR #104 or switch services back to direct `StateStorage`/`AuthStorage` calls—zero schema changes on SQLite `v33`.

---

### PR #105 — PostgreSQL Persistence (v33 Parity, RLS & Durable Leases)
- **Dependencies:** PR #104 merged.
- **Scope & Files:**
  - Upgrade `ai_earn/postgres_adapter.py` + add `ai_earn/storage/postgres_backend.py` with `psycopg_pool` connection pooling, `auth` schema (`accounts`, `sessions`, `auth_attempts`, `auth_audit`), and full PostgreSQL DDL matching all 78 SQLite `v33` business tables (`BYTEA`, `BIGINT`, `BOOLEAN`/`SMALLINT` parity).
  - Implement PostgreSQL migration runner (`schema_migrations`) and `apply_rls()` with `ENABLE` + `FORCE ROW LEVEL SECURITY` across every owner-scoped table under non-superuser role `ai_earn_app` (`NOBYPASSRLS`).
  - Add PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` lease claiming for `task_queue` / `queue_leases` / `agent_runs`, plus a one-way **local-SQLite-to-Postgres export/import verification CLI** (optional migration helper).
  - Extend `.github/workflows/tests.yml` with a real PostgreSQL service container leg running `tests/test_postgres_integration.py` + cross-tenant isolation tests.
- **Risks & Mitigations:**
  - *Risk:* RLS bypass via role privileges or missing policy on one of the 78 tables; SQLite vs Postgres type/ordering discrepancies in `state_audit`.
  - *Mitigation:* Automated schema audit test asserting **100% of owner-scoped tables** have `FORCE ROW LEVEL SECURITY` enabled and cross-owner reads return zero rows without `WHERE owner_id` filters.
- **Acceptance Criteria:**
  - Full service test suite passes against real ephemeral PostgreSQL in CI (`AI_EARN_STORAGE_BACKEND=postgres`).
  - Cross-tenant read/write probes under `ai_earn_app` return 0 rows / raise policy errors when `app.owner_id` differs or is unset.
  - SQLite local-first tests remain 100% green.
- **Rollback Strategy:** Postgres mode is opt-in via `AI_EARN_STORAGE_BACKEND=postgres`. Rollback simply keeps `sqlite` default or drops disposable staging Postgres schemas; SQLite data is untouched.

---

### PR #106 — Secure Cloud API, Authentication & Cloud Worker
- **Dependencies:** PR #105 merged.
- **Scope & Files:**
  - Add `ai_earn/cloud_api/` (FastAPI modular monolith wrapping `AuthService`, `WorkspaceAPI`, and `AIWorkspaceAPI`) with `__Host-ai_earn_session` (`HttpOnly; Secure; SameSite=Strict`), `X-CSRF-Token`, strict `Origin`/`Host` allowlists, CSP headers, and per-route `16 KB` / `1 MB` body limits.
  - Add `S3ArtifactStore` in `ai_earn/storage/s3_store.py` (private bucket keys `tenants/{owner_id}/...`, presigned time-limited download endpoints, `account_deletion.py` object purge).
  - Add `ai_earn/worker/` (`CloudWorker`) running durable scheduled cycles (`agent_schedules`, `worker_jobs`) using lease IDs, heartbeats, `classify_failure()` retries, and approval verification—completely independent of `AgentScheduler._token` and user laptops.
  - Preserve `ai_earn/local_server.py` (`EarnOSHTTPServer`) strictly loopback-only (`127.0.0.1`).
- **Risks & Mitigations:**
  - *Risk:* FastAPI endpoints inadvertently relax CSRF/Origin checks, leak stack traces, or execute unapproved consequential actions in worker loops.
  - *Mitigation:* Port every security test from `test_local_server.py` and `test_auth_adversarial.py` to run against FastAPI `TestClient`, plus explicit worker approval-gate tests.
- **Acceptance Criteria:**
  - Cloud API passes CSRF, Origin, Host, CSP, SSRF, size-limit, and cross-tenant authorization tests.
  - Cloud Worker executes autonomous opportunity syncs, product builds -> S3, and reconciliation while `local_server` stays offline; consequential actions pause at `approval_required`.
  - `live_blocked: true` remains enforced (`ProviderConfig(mode="live")` raises).
- **Rollback Strategy:** Cloud API and Worker are additive entrypoints; local `python -m ai_earn serve` remains completely unaffected and deployable independently.

---

### PR #107 — Cloud Deployment, Docker & Staging CI/CD
- **Dependencies:** PR #106 merged.
- **Scope & Files:**
  - Add multi-stage non-root `Dockerfile` (shared image for `api` and `worker` entrypoints), `.dockerignore`, and `docker-compose.staging.yml` (API + Worker + Postgres + S3-compatible MinIO for local staging smoke tests).
  - Add `/healthz` (process liveness) and `/readyz` (Postgres + S3 connectivity + schema version check, fail-closed `503`) endpoints to Cloud API.
  - Add GitHub Actions staging build/security/integration workflow (container build, Trivy/pip-audit scan, real Postgres + MinIO smoke test, staging deploy hook gated on `main`).
  - Consolidate duplicate `workflow_dispatch` marketplace harness workflows (`live_marketplace_smoke.yml` / `marketplace_live_harness.yml`) noted in PR #103 audit.
  - Document Postgres PITR backup + restore verification script and staging runbook.
- **Risks & Mitigations:**
  - *Risk:* Secrets baked into Docker layers or `.env` accidentally copied into container image.
  - *Mitigation:* `.dockerignore` excludes `.env*`, `*.sqlite3*`, private keys; `tools/security_check.py` runs in image build CI; non-root UID enforced.
- **Acceptance Criteria:**
  - `docker compose -f docker-compose.staging.yml up` brings up healthy `api` + `worker` + `postgres` + `minio` and passes end-to-end staging smoke suite.
  - `/readyz` returns `503` when Postgres is unreachable (never falls back to SQLite).
- **Rollback Strategy:** Revert deployment workflow / container tag to previous digest; rollback DB only via verified PITR snapshot (forward-only migrations).

---

### PR #108 — Optional Local Agent (`ai_earn agent`)
- **Dependencies:** PR #106 merged (can run parallel with or immediately after PR #107).
- **Scope & Files:**
  - Add `ai_earn/agent/` (`local_agent.py`, `agent_cli.py`) plus Cloud API pairing/job-lease endpoints (`local_agents`, `local_agent_jobs` schema migration).
  - Implement browser-initiated pairing (5-min single-use code -> hashed revocable Agent Token), outbound-only HTTPS/WSS polling, lease heartbeats, cancellation checks, and bounded result upload.
  - Support scoped local capabilities only: loopback Ollama (`127.0.0.1:11434`), user-allowlisted local directory reads (symlink/reparse checks), and operator-approved local actions (`approval_token` verified server-side).
- **Risks & Mitigations:**
  - *Risk:* Path traversal on local workstation, rogue agent token reuse, or cloud workflows stalling when laptop is offline.
  - *Mitigation:* Enforce canonical `Path.resolve()` containment; short-lived revocable tokens; tests proving cloud jobs complete with zero connected local agents and local jobs expire cleanly at TTL.
- **Acceptance Criteria:**
  - Agent runs with zero open listening ports (`ss`/`netstat` check), rejects path traversal outside allowlisted dirs, and never touches local SQLite DB files.
  - Revoking agent token in Cloud Dashboard immediately blocks subsequent heartbeats/uploads (`401`).
- **Rollback Strategy:** Disable `local_agents` feature flag in Cloud API and stop local `ai_earn agent` process; all cloud features continue operating normally.

---

### PR #109 — Production Operations, Rehearsal & Phase 5 Acceptance
- **Dependencies:** PRs #104–#108 merged and verified in staging.
- **Scope & Files:**
  - Run staging load/concurrency tests (concurrent API users + multi-worker `SKIP LOCKED` contention), worker crash/lease-recovery tests, and full PostgreSQL PITR + S3 restore rehearsal.
  - Update `docs/OPERATIONAL_RUNBOOKS.md`, `docs/BACKUP_AND_RECOVERY.md`, `docs/PRODUCTION_READINESS.md`, and `docs/PHASE_5_ACCEPTANCE_REPORT.md` with verified staging evidence and external pentest checklist.
  - Keep `live_blocked: true` enforced until independent security review + M11 human sign-off.
- **Risks & Mitigations:**
  - *Risk:* Operational gaps in alerting, connection pool exhaustion, or unverified restore procedures under load.
  - *Mitigation:* Gate acceptance on timed staging PITR restore drill, zero cross-tenant failures, and clean static/security audits.
- **Acceptance Criteria:**
  - Staging soak + recovery + backup restore drills documented with reproducible verification commands and passing CI.
  - Zero open P0/P1 security findings; explicit M11 sign-off gate preserved for live payments.
- **Rollback Strategy:** Keep production traffic disabled or pointed to prior verified release; local-first desktop mode remains independently supported.

---

## 3. Repository Owner Decisions & Explicit Assumptions

Before starting PR #104, the following decisions are assumed (and can be adjusted by the repository owner without invalidating the sequence):

1. **Hosting Selection (PR #107):** Defaults to **Option A** (Managed Container PaaS such as Fly.io / Render / Railway + Managed PostgreSQL + S3-compatible bucket) to minimize initial ops burden while keeping portable Dockerfiles for future AWS ECS/RDS migration.
2. **Database Engine Policy (PR #105+):** Local-first `sqlite` remains permanently supported for desktop/CLI users; cloud mode requires explicit `AI_EARN_STORAGE_BACKEND=postgres` and **fails closed** without silent fallback.
3. **Single-Tenant vs Multi-Tenant Auth (PR #105–#106):** Cloud mode supports multi-user tenant isolation via `owner_id` + PostgreSQL RLS (`NOBYPASSRLS`); organization/team RBAC (multiple users sharing one `owner_id`) is out of scope for PRs #104–#109 unless requested later.
4. **Live Payments Gate (All PRs):** `ProviderConfig(mode="live")` and `live_blocked: true` remain enforced throughout Phase 5 until separate M11 compliance, legal, and security sign-off.
5. **No Hosting Accounts Provisioned:** No cloud hosting accounts, DNS zones, buckets, or production secrets exist yet or are claimed in PR #103.
