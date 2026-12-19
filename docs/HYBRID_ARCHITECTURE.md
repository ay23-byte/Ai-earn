# Ai-earn Phase 5 — Hybrid Architecture & Codebase Audit

**Audit Date:** 2026-12-02  
**Audited Baseline:** `main` (`1ea385cd0315e9af44ebdec9f98bae3ee7d16912`, Phase 4 PRs #96–#102 merged)  
**Current Schema:** SQLite `auth.sqlite3` (v1, 4 tables) + `state.sqlite3` (`LATEST_SCHEMA_VERSION = 33`, 78 distinct business tables via `v02.py..v33.py`)  
**Scope:** Implementation audit, target hybrid cloud + optional local agent architecture, technology evaluation, and hosting recommendation. **No production config or database migration is executed in PR #103.**

> **Historical architecture snapshot:** This audit's main/schema-v33 coupling claims describe the PR #103-era baseline, not current code. The current schema is v38; see `STATE_MIGRATIONS.md`, `TESTING.md`, and `COMPLETION_LEDGER.md`. No target infrastructure or production deployment is evidenced by this historical design document.

---

## 1. Executive Summary of Codebase Audit

Inspecting the actual codebase on `main` (`1ea385c`) confirms that Ai-earn has strong domain logic, owner-scoped authorization boundaries, immutable audit/idempotency guarantees, and loopback HTTP security controls—**but it is deeply coupled to local SQLite files, local disk artifact paths, and an in-process single-node server**:

1. **Direct SQLite Coupling Across Almost All Modules:**
   - **68 Python files** under `ai_earn/` import `sqlite3` directly.
   - **80 Python files** execute SQLite-specific `PRAGMA` statements (`PRAGMA user_version`, `PRAGMA foreign_keys = ON`, `PRAGMA table_info(...)`, `PRAGMA integrity_check`).
   - **85 Python files** issue raw SQL strings directly via `conn.execute(...)` using SQLite `?` parameter placeholders, `sqlite3.Row`, and SQLite `INTEGER PRIMARY KEY` / `BLOB` / `BEGIN IMMEDIATE` semantics.
2. **PostgreSQL Adapter Gap (`ai_earn/postgres_adapter.py`):**
   - `PostgresAdapter` (116 lines) is a **transaction + Row-Level Security (RLS) proof-of-concept** (`set_config('app.owner_id', %s, true)`, `apply_rls`, `healthcheck`). **Zero domain services use it.**
   - It **cannot support the complete application today** because it has no connection pooling, no pre-owner authentication lookup path (`accounts`/`sessions`/`auth_attempts`), no PostgreSQL DDL/migration runner for the 82 distinct tables (`auth` + `v02..v33`), no SQL dialect/placeholder abstraction (`?` vs `%s`, `BLOB` vs `BYTEA`, `PRAGMA` elimination), and no row-locking/lease primitives (`SELECT ... FOR UPDATE SKIP LOCKED`).
3. **Authentication & Transaction Locking (`ai_earn/state_authorization.py`):**
   - `_authorized_transaction(auth, state, token)` enforces lock ordering across two local SQLite files (`os.path.samefile` check, `auth.storage.transaction()` before `state.transaction()`, `sqlite3.Connection`, `PRAGMA user_version`). Every service method depends on this context manager.
4. **Local Filesystem Artifacts & Local AI Coupling:**
   - `product_factory.py` (`_artifacts_root()` / `AI_EARN_ARTIFACTS_DIR` defaulting to `~/.ai_earn/artifacts`), `invoices.py`, and `marketplace_engine.py` persist deliverables, PDFs, and export packs to local filesystem paths stored in SQLite.
   - `ai_provider_config.py` and `ai_assistant.py` support loopback Ollama (`http://127.0.0.1:11434`), which assumes local process adjacency unless bridged via an optional local agent.
5. **Single-Process Server & Scheduler Constraints:**
   - `local_server.py` (`EarnOSHTTPServer`) is a stdlib `ThreadingHTTPServer` hardened to refuse any non-loopback bind (`127.0.0.1`, `localhost`, `::1` enforced in `__init__`). It must remain loopback-only for local mode, not exposed publicly.
   - `AgentScheduler` in `ai_earn/agent_orchestrator.py` runs an in-process `threading.Thread` holding a single 30-minute user session `token` (`self._token`) and an in-memory `_owner_sched_stats` dictionary. In a cloud deployment, background scheduling cannot depend on an ephemeral 30-minute browser token or a single process's memory.

---

## 2. Detailed Repository Audit Matrix

### 2.1 SQLite Dependency & Abstraction Trace

| Module | Current Responsibility | Direct SQLite / Local Coupling | Cloud Hybrid Readiness |
|---|---|---|---|
| `ai_earn/local_server.py` | Loopback HTTP + static SPA server (`ThreadingHTTPServer`, `MAX_BODY=16KB`, `MAX_IMPORT_BODY=1MB`) | Enforces loopback-only bind in `EarnOSHTTPServer.__init__`; serves `dashboard/` from disk; uses `AuthService` + `WorkspaceAPI` synchronously | **Local-only preserved.** Cloud API needs ASGI/FastAPI wrapper + separate static/CDN serving |
| `ai_earn/auth.py` | PBKDF2-HMAC-SHA256 (600k), sessions (30m), single-use recovery codes, DB-backed rate limits | Imports `sqlite3` type hints; `auth_attempts` rate-limit deletes/counts + `sessions` run inside `AuthStorage.transaction()` | **Logic reusable; storage coupled.** Rate-limit & session queries must migrate behind Auth Repository |
| `ai_earn/auth_storage.py` | `accounts`, `sessions`, `auth_attempts`, `auth_audit` (v1) | File-path validation (`lstat`, POSIX `0600`/`0700`, Windows `icacls`), `sqlite3.connect("...?mode=rw", uri=True)`, `PRAGMA user_version`, `BEGIN IMMEDIATE` | **SQLite-only.** Cloud mode needs Postgres tables + non-RLS auth lookup boundary |
| `ai_earn/state_storage.py` | Core SQLite storage (`2,248` LOC), schema v1..v33 validation, `backup_to`, migrations | `_PrivateFiles`, `sqlite3.Connection.backup()`, `PRAGMA integrity_check`, `PRAGMA user_version`, imperative `migrate_to_v2..v33` | **SQLite-only.** Must split into `StorageBackend` protocol (`SqliteStateBackend` + `PostgresStateBackend`) |
| `ai_earn/postgres_adapter.py` | Optional `psycopg` PoC (`PostgresAdapter`, `rls_ddl_for`, `set_owner_sql`) | Used only by tests (`test_postgres_integration.py`, `test_completion_hardening.py`); no pool, no auth path, no migrations | **Partial foundation only.** Cannot run app as-is; extend into pooled `PostgresStateBackend` |
| `ai_earn/config.py` & `production_config.py` | Validates `AI_EARN_ENV`, `AI_EARN_LOG_LEVEL`, `AI_EARN_AUTH_DB`, `AI_EARN_STATE_DB` | Assumes both DBs are local absolute file paths sharing one private directory; checks `AI_EARN_BIND != 0.0.0.0` | **Needs mode flag (`sqlite` vs `postgres`).** Add `AI_EARN_STORAGE_BACKEND` + cloud config validator |
| `ai_earn/workspace_api.py` | HTTP router/facade over 20+ domain services | Calls domain services directly; passes caller `token`; uses `PRAGMA`-free logic except direct version/DB assumptions inside services | **High reuse.** Domain facade maps cleanly onto FastAPI routers once services accept abstracted UoW |
| `ai_earn/agent_orchestrator.py` | 10-role + alias orchestrator, TTL approvals, failure classification, `AgentScheduler` | Uses `_authorized_transaction`, `PRAGMA user_version`, `?` SQL; `AgentScheduler` holds in-memory `self._token` (30m) + `_owner_sched_stats` | **Needs cloud worker refactor.** Move schedules & job leases to durable DB worker loop without user session tokens |
| `ai_earn/task_queue.py` & `task_runner.py` | Lease-fenced queue (`task_queue`, `queue_leases`, `managed_task_pairs`) & thread-pool `ManagedTaskRunner` | Direct `?` SQL, `PRAGMA user_version`, `BEGIN IMMEDIATE` serialization; `ManagedTaskRunner` requires `token_provider()` | **Concept reusable; SQL SQLite-bound.** Cloud workers need `FOR UPDATE SKIP LOCKED` + lease heartbeats |
| `ai_earn/marketplace_engine.py` | Shopify/Etsy/Gumroad/LemonSqueezy/Manual publishing, sales sync, marketing studio | Uses `_authorized_transaction`, `PRAGMA`, `?` SQL, `urllib.request`, and local disk export packs | **Cloud-ready logic** once DB + artifact storage are abstracted; outbound HTTP stays in Cloud Worker/API |
| `ai_earn/product_factory.py` | Generates 5 deliverable formats + QA (`MANIFEST.json`, ZIP checksums) | Pure Python stdlib generators (no external binaries), writes ZIPs to `_artifacts_root()` (`~/.ai_earn/artifacts` or `AI_EARN_ARTIFACTS_DIR`) | **Strong cloud worker candidate.** Swap local disk `_artifacts_root()` for `ArtifactStore` (S3-compatible) |
| `ai_earn/backup.py` | Online SQLite backup, `before-v*` chain, stdlib HMAC/keystream encryption stub | Uses `sqlite3.Connection.backup()`, local file paths; explicitly marks encryption as **STUB (not production-grade)** | **Local-only.** Cloud mode uses managed Postgres PITR/WAL + encrypted snapshots + S3 versioning |
| `ai_earn/migrations/v02.py..v33.py` | 32 imperative Python migration modules creating 78 business tables | All 32 modules import `sqlite3`, run `PRAGMA user_version` / `table_info`, use SQLite types (`BLOB`, `INTEGER PRIMARY KEY`, `CREATE TABLE` DDL) | **SQLite-only.** Must create canonical PostgreSQL schema DDL + versioned Postgres migration table (`schema_migrations`) |

### 2.2 Tests, Deployment Docs & CI Workflows Audit

- **Tests:** 76+ test files (~1,130 tests on Linux; Windows gate runs focused + full discovery). Optional `tests/test_postgres_integration.py` already demonstrates real PostgreSQL RLS verification when `AI_EARN_POSTGRES_DSN` and `AI_EARN_POSTGRES_APP_DSN` are provided.
- **Deployment Docs:** `docs/DEPLOYMENT.md`, `docs/POSTGRES_RLS.md`, `docs/PRODUCTION_READINESS.md`, and `docs/BACKUP_AND_RECOVERY.md` strictly enforce local loopback operation and the M11 live-payment block (`ProviderConfig(mode="live")` raises).
- **CI Workflows (`.github/workflows/`):**
  - `tests.yml` runs a 4-leg matrix (`ubuntu-latest` & `windows-latest` × Python `3.11` & `3.13`) executing `ruff`, `mypy` (+ `--strict` on 5 modules), `compileall`, `tools.security_check`, `tools.security_check --audit`, `axe-core` WCAG audit, `node --check dashboard/app.js`, `unittest`, and `windows_phase3_gate.py`.
  - **Note on workflow redundancy:** `.github/workflows/` currently contains both `live_marketplace_smoke.yml` and `marketplace_live_harness.yml` (both `workflow_dispatch`-only wrappers around `tools.marketplace_live_harness`). PR #107 should consolidate these into a single dispatch/staging workflow.

---

## 3. Target Hybrid Architecture

The recommended architecture keeps the core domain engine intact as a **modular monolith** while cleanly splitting **local-first SQLite mode** from **cloud-hosted multi-tenant mode** plus an **optional outbound-only Local Agent**.

### 3.1 System Architecture Diagram

```text
+-----------------------------------------------------------------------------------+
|                               USER DEVICES                                        |
|  +---------------------------+        +----------------------------------------+  |
|  | Browser (Dashboard SPA)   |        | Optional Local Agent (ai_earn agent)   |  |
|  |  - HTTPS + __Host-Session |        |  - Outbound HTTPS/WSS only (no ports)  |  |
|  |  - CSRF + Strict CSP      |        |  - Local Ollama (127.0.0.1:11434)      |  |
|  +-------------+-------------+        |  - Approved local files / local tools  |  |
|                |                      +-------------------+--------------------+  |
+----------------|------------------------------------------|-----------------------+
                 | HTTPS (TLS 1.3)                          | Outbound TLS + Scoped Agent Token
                 v                                          v
+-----------------------------------------------------------------------------------+
|                        EDGE / REVERSE PROXY (TLS Termination)                     |
|  - Strict Host / Origin enforcement, rate-limiting, request size caps             |
+----------------------------------------+------------------------------------------+
                                         |
                                         v
+-----------------------------------------------------------------------------------+
|                     CLOUD CONTROL PLANE (Modular Monolith)                        |
|                                                                                   |
|  +----------------------------------+    +-------------------------------------+  |
|  | Cloud API Service (FastAPI)      |    | Cloud Worker Service                |  |
|  |  - Auth / Session / CSRF         |    |  - Durable scheduler loop           |  |
|  |  - Workspace REST Routers        |    |  - Opportunity source syncs         |  |
|  |  - Approval & Audit Enforcement  |    |  - Product Factory builds & QA      |  |
|  |  - Agent Lease & Heartbeat API   |    |  - Marketplace publish & sales sync |  |
|  |  - Presigned Download Broker     |    |  - CSV settlement & reconciliation  |  |
|  +----------------+-----------------+    +------------------+------------------+  |
|                   |                                         |                     |
|                   +--------------------+--------------------+                     |
|                                        |                                          |
|           +----------------------------+----------------------------+             |
|           v                                                         v             |
|  +--------------------------------------+    +---------------------------------+  |
|  | Managed PostgreSQL (Primary + PITR)  |    | Private S3-Compatible Storage   |  |
|  |  - Auth schema (non-RLS auth role)   |    |  - Product ZIPs & MANIFESTs     |  |
|  |  - Business schema (v33 parity)      |    |  - Invoice PDFs & Export packs  |  |
|  |  - FORCE ROW LEVEL SECURITY (owner)  |    |  - Server-side encryption (SSE) |  |
|  |  - Durable job queue & leases        |    |  - Zero public bucket access    |  |
|  |  - Immutable state_audit & ops       |    |  - Short-lived presigned GETs   |  |
|  +--------------------------------------+    +---------------------------------+  |
+-----------------------------------------------------------------------------------+

[Preserved Independent Mode]: Local-first `ai_earn serve` (127.0.0.1) + SQLite v33 remains
fully functional offline for single-operator desktop use without any cloud dependency.
```

### 3.2 End-to-End Data-Flow Diagrams

#### A. Cloud API Request & Tenant Isolation Flow
```text
Browser ──(Cookie: __Host-ai_earn_session + X-CSRF-Token + Origin)──▶ Edge TLS
  ──▶ FastAPI Auth Middleware (lookup session digest in auth.sessions; check expiry/revocation)
  ──▶ Derive immutable actor_id (owner_id)
  ──▶ Acquire Postgres pool connection -> BEGIN TRANSACTION
        ├── SET LOCAL app.owner_id = '<32-hex actor_id>'
        ├── Execute domain service via StorageBackend (RLS enforces owner_id = app.owner_id)
        ├── Record state_operations (idempotency_key) + state_audit (append-only)
        └── COMMIT
  ──▶ JSON Response (never leaks raw DB errors or paths)
```

#### B. Cloud Autonomous Worker + Consequential Approval Flow
```text
Cloud Worker polls `agent_schedules` / `agent_runs` (`FOR UPDATE SKIP LOCKED`)
  ├── Read / Draft task -> executes independently of user laptop -> stores result + state_audit
  └── Consequential task (product_creation, marketplace_publishing, sales_sync)
        ├── Creates `agent_runs` row (`status = 'approval_required'`, hashed TTL approval_token)
        ├── Stops before external side effect
        └── User signs into Cloud Dashboard -> Reviews diff/plan -> Clicks Approve
              └── Cloud API validates TTL + token -> Enqueues approved execution lease
              └── Cloud Worker claims lease -> Executes -> Heartbeats -> Uploads artifact to S3
```

#### C. Optional Local Agent Paired Execution Flow (Laptop Online/Offline Safe)
```text
User Laptop (Optional)                        Cloud Control Plane
----------------------                        -------------------
1. Operator runs `ai_earn agent pair` ──────▶ Issues short-lived pairing code in Dashboard
   Exchanges code for hashed Agent Token ◀─── Registers `local_agents` row (owner-scoped)
2. `ai_earn agent run` polls outbound ──────▶ Checks `local_agent_jobs` (`status='queued'`)
   (If laptop is offline: cloud jobs run normally; local-only jobs wait in queue until TTL)
3. Claims local job with lease_id + TTL ◀──── Marks job `leased` with `lease_until`
4. Executes ONLY allowlisted local task:
   - Local Ollama draft (`127.0.0.1:11434`) OR scoped private file read
   - Sends periodic lease heartbeats ───────▶ Extends `lease_until`
   - Uploads bounded result/draft ──────────▶ Validates schema + writes `state_audit`
```

---

## 4. Core Component Design

### 4.1 Cloud Control Plane, API & Dashboard
- **Cloud API:** FastAPI modular monolith mounting thin routers over `WorkspaceAPI` / `AIWorkspaceAPI` / `AuthService` equivalents. Enforces per-route request size limits (16 KB JSON default; 1 MB for `/settlement/reconcile` & `/customers/import`), idempotency keys, and OpenAPI schema generation derived from the same field allowlists as `WorkspaceAPI`.
- **Cloud Dashboard:** The existing vanilla SPA (`dashboard/app.html`, `dashboard/app.js`, `dashboard/app.css`) continues to use relative `/api/v1/*` paths, zero external runtime JS dependencies, and strict CSP (`script-src 'self'`). In cloud mode, static assets are served by the edge/reverse proxy or FastAPI static mount with immutable cache headers on versioned assets and `no-store` on `/api/*`.

### 4.2 Authentication, Sessions & Tenant Isolation
- **Auth Store:** `accounts`, `sessions`, `auth_attempts`, `auth_audit` reside in a dedicated `auth` schema (or separate logical boundary) queried by a minimal auth database role. Passwords continue to use PBKDF2-HMAC-SHA256 (`600,000` iterations) with equal-cost dummy verification on missing usernames.
- **Sessions & Cookies:** Browser sessions remain opaque 256-bit random tokens stored only as SHA-256 digests (`token_hash`), transmitted in `__Host-ai_earn_session` (`HttpOnly; Secure; SameSite=Strict; Path=/`) over HTTPS, paired with double-submit CSRF (`X-CSRF-Token`) and `Origin`/`Host` verification.
- **Tenant Isolation:** Every business table carries `owner_id TEXT NOT NULL` and PostgreSQL `ENABLE ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY` (`owner_id = current_setting('app.owner_id')`). The application connects as a **non-superuser role without `BYPASSRLS`**, ensuring Postgres enforces isolation even if an application query omits a `WHERE owner_id = ?` predicate.

### 4.3 PostgreSQL Persistence & Storage Abstraction
- Introduce a clean `DatabaseBackend` / `UnitOfWork` interface in `ai_earn/storage/`:
  - `SqliteBackend` preserves the exact current SQLite `v33` behavior, `_PrivateFiles` ACL checks, `before-v*` chain, and `backup_to`.
  - `PostgresBackend` uses `psycopg` (`3.2.x` from `requirements-postgres.txt`) + `psycopg_pool`, translates placeholders/types cleanly, sets `SET LOCAL app.owner_id`, and executes forward-only SQL migrations tracked in `schema_migrations`.
- **Fail-Closed Rule:** Selecting `AI_EARN_STORAGE_BACKEND=postgres` without `AI_EARN_POSTGRES_DSN` or `psycopg` raises a fatal startup error. **The application must never silently fall back from PostgreSQL to SQLite.**

### 4.4 Private Artifact / Object Storage
- Introduce an `ArtifactStore` protocol replacing direct `~/.ai_earn/artifacts` writes in `product_factory.py`, `invoices.py`, and `marketplace_engine.py`:
  - `LocalArtifactStore` (local-first mode): retains `0700`/Windows ACL private directories and `.resolve().relative_to()` traversal protection.
  - `S3ArtifactStore` (cloud mode): stores private blobs under deterministic server-generated keys (`tenants/{owner_id}/artifacts/{kind}/{artifact_id}`), never user-supplied paths. Buckets have **all public access blocked**, server-side encryption enabled, and downloads served exclusively via authenticated authorization checks issuing short-lived presigned URLs (e.g., 60–300 seconds) or API-streamed downloads with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`.

### 4.5 Background Job Execution, Cloud Workers & Leases
- **Cloud Independence from Laptop:** All non-local scheduled tasks (opportunity source polling, AI analysis/drafting via cloud/configured provider, product factory builds & QA, marketplace publish/sales sync, reconciliation) run in **Cloud Worker** processes polling PostgreSQL.
- **Durable Leases & Heartbeats:** Replace `AgentScheduler`'s in-memory `self._token` with durable `worker_jobs` / `agent_schedules` tables:
  - Claiming uses `SELECT ... FOR UPDATE SKIP LOCKED` within a short transaction, writing a unique `lease_id` and `lease_until = now + lease_ttl_seconds`.
  - Long-running jobs (e.g., multi-source sync or product factory build) emit periodic heartbeats updating `lease_until` only if `lease_id` matches.
  - Stale leases (`now >= lease_until`) are recovered deterministically by any healthy worker and classified using `classify_failure()` (`transient` with exponential backoff up to `_MAX_RUN_RETRIES = 3`, vs `permanent` failing immediately without retry).
  - Cancellation (`status = 'cancelling'` -> checked between steps / before commit) fences late commits using `WHERE id = %s AND lease_id = %s AND status = 'running'`.

### 4.6 Optional Local Agent Responsibilities & Local Privacy Boundaries
- **Strictly Optional:** If the user never pairs a local agent—or shuts their laptop—all cloud workflows continue running normally.
- **Local-Only Scope:** The Local Agent handles only tasks explicitly tagged `execution_target = 'local'`:
  1. Calling local loopback AI models (`Ollama` on `127.0.0.1:11434`).
  2. Reading/packaging explicitly allowlisted local folders (validated against symlink/reparse traversal).
  3. Executing operator-approved local scripts/deliverable checks.
- **Privacy Guarantee:** Private local files stay on the user's machine unless an operator-approved task explicitly uploads a bounded deliverable/summary artifact. Local SQLite files (`auth.sqlite3`, `state.sqlite3`) are never uploaded or served by the local agent.

### 4.7 Approval Gates & Immutable Audit Requirements
- Consequential external actions (`product_creation`, `marketplace_publishing`, `sales_sync`, manual CSV settlement confirmation, live-payment gate) retain server-side `approval_required` state with TTL-bound tokens (`_APPROVAL_TTL_SECONDS = 3600`).
- Both Cloud Workers and Local Agents **must** verify `approval_status == 'approved'` on the server inside the commit transaction before recording completion.
- `state_audit` and `state_operations` remain append-only and transactionally coupled with every state mutation (no `UPDATE` or `DELETE` grants on `state_audit` for the runtime DB role).

### 4.8 Backup, Restore, Disaster Recovery & Environment Separation
- **Cloud PostgreSQL:** Automated daily snapshots + continuous Write-Ahead Log (WAL) Point-In-Time Recovery (PITR) managed by the Postgres provider, encrypted at rest, with periodic automated restore drills into an ephemeral staging DB running `_check_integrity`-equivalent checks.
- **Cloud Object Storage:** Bucket versioning + cross-region replication or immutable lifecycle backups for `product_files` / `invoices`.
- **Environment Separation & Secrets:** Separate `local`, `staging`, and `production` environments with distinct Postgres instances, distinct S3 buckets, and distinct secret scopes injected via platform secret stores (never `.env` files in production, never committed to Git). Live payments remain disabled (`ProviderConfig(mode="live")` blocked) across all environments until M11 manual sign-off.

---

## 5. Technology Evaluation & Hosting Recommendation

### 5.1 Stack Evaluation Against Current Codebase

| Technology | Fit with Existing `ai_earn` Codebase | Concrete Notes |
|---|---|---|
| **FastAPI (ASGI)** | **High.** Mirrors `WorkspaceAPI` / `AIWorkspaceAPI` route structure while replacing single-threaded stdlib `BaseHTTPRequestHandler` parsing, adding Pydantic request validation, OpenAPI docs, and async/threadpool concurrency under Uvicorn/Gunicorn. | Keep domain services synchronous or wrapped cleanly via `anyio.to_thread` initially so existing business logic needs minimal rewrite. |
| **PostgreSQL (`psycopg` + `psycopg_pool`)** | **High.** Matches `ai_earn/postgres_adapter.py` (`psycopg[binary]==3.2.3` already pinned in `requirements-postgres.txt`) and provides native RLS (`FORCE ROW LEVEL SECURITY`), `SKIP LOCKED` job queues, ACID transactions, and PITR backups. | Requires building full v33 schema DDL + query abstraction (cannot reuse raw `?` SQLite strings directly). |
| **S3-Compatible Storage (AWS S3 / Cloudflare R2 / MinIO in CI)** | **High.** Clean replacement for local `_artifacts_root()` in `product_factory.py` and `invoices.py`, eliminating ephemeral container disk loss and supporting private presigned downloads. | Minimal `boto3` or lightweight signed-HTTP S3 client; use local filesystem `ArtifactStore` or MinIO in staging/CI tests. |
| **Docker** | **High.** Packages Cloud API and Cloud Worker from a single multi-stage non-root container image (`python:3.13-slim`), running distinct entrypoints (`api` vs `worker`). | Keep runtime image minimal; local-first Windows/macOS/Linux users continue using native Python without Docker. |
| **GitHub Actions** | **High.** Builds directly on existing `.github/workflows/tests.yml` (4-leg matrix) + `live_marketplace_smoke.yml`. | Add ephemeral Postgres service container in CI for real-Postgres test coverage + staging image build/deploy workflow. |

### 5.2 Credible Initial Hosting Approaches (Modular Monolith)

We intentionally reject Kubernetes, Kafka, and microservices for initial launch because a single modular monolith codebase (API service + Worker service + Managed Postgres + S3) handles early commercial scale with minimal operational risk.

| Dimension | Option A (Recommended Initial): Managed Container PaaS (e.g., Render / Fly.io / Railway) + Managed Postgres + S3/R2 | Option B: Single-Region Cloud IaaS PaaS (e.g., AWS ECS Fargate + RDS PostgreSQL + S3 + ALB) |
|---|---|---|
| **Architecture** | 1 API container + 1 Worker container + Managed Postgres (with PITR) + S3/R2 private bucket + platform TLS edge | ALB + ECS Fargate (API & Worker tasks) + RDS PostgreSQL (Multi-AZ optional) + S3 + Secrets Manager + CloudWatch |
| **Operational Complexity** | **Low.** Managed TLS, rolling container deploys, built-in env/secret injection, minimal IAM/VPC boilerplate. | **Medium.** Requires VPC/subnet/security-group IaC, IAM task roles, ALB target groups, RDS parameter groups, and log shipping setup. |
| **Cost Categories** (no fabricated prices) | 1. Small API & Worker compute instances<br>2. Managed Postgres tier (storage + PITR)<br>3. Object storage + egress<br>4. Optional log retention | 1. Fargate vCPU/memory per task<br>2. RDS instance + storage + backup snapshots<br>3. ALB hourly + LCU + NAT/egress<br>4. S3 + Secrets Manager + CloudWatch |
| **Migration Path** | Identical Dockerfiles and env contract (`AI_EARN_POSTGRES_DSN`, `AI_EARN_S3_*`) move cleanly to Option B later if compliance/VPC peering demands it. | N/A (already on full cloud IAM/VPC). |

**Recommendation:** Start with **Option A** (two containers from one modular monolith repository: `ai-earn-api` + `ai-earn-worker`, backed by Managed PostgreSQL with RLS & PITR and private S3-compatible object storage), using standard Dockerfiles so migrating to **Option B** requires zero application code changes.
