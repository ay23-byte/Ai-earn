# Ai-earn Phase 5 — Architecture Decision Records (ADRs)

**Baseline:** `main` (`1ea385cd0315e9af44ebdec9f98bae3ee7d16912`, Phase 4 complete, schema `v33`)  
**Status:** Proposed / Adopted for Phase 5 implementation PRs (#104–#109)

---

## ADR-001: Modular Monolith Over Microservices, Kubernetes, and Kafka

- **Context:** The `ai_earn` codebase has 20+ tightly coordinated domain modules (`opportunities`, `proposals`, `product_factory`, `marketplace_engine`, `finance`, `ledger`, `settlement_reconciliation`, `agent_orchestrator`, `task_queue`) that rely on cross-domain ACID transactions and shared `state_audit` / `state_operations` invariants.
- **Decision:** Deploy the cloud control plane as a **modular monolith** consisting of two stateless container processes built from one codebase (`api` + `worker`), sharing one Managed PostgreSQL database and one S3-compatible object store. Explicitly reject Kubernetes, Kafka/RabbitMQ, and separate per-domain microservices.
- **Consequences:**
  - *Positive:* Preserves single-transaction atomicity across domain tables and `state_audit`; eliminates distributed transaction / saga bugs; keeps CI/CD and staging simple.
  - *Negative:* Compute scales at process granularity (`api` replicas and `worker` replicas) rather than per-module, which is acceptable and easily modularized later if specific workloads justify extraction.

---

## ADR-002: Storage Abstraction Layer Preserving SQLite Local-First Mode

- **Context:** Repository audit found `68` modules importing `sqlite3`, `80` using `PRAGMA`, and `85` executing raw `?`-parameterized SQL strings directly against `sqlite3.Connection`. Meanwhile, `local_server.py`, Windows ACL tooling (`windows_security.py`), and the 1,130+ existing tests rely on local SQLite `v33`.
- **Decision:** Introduce a lightweight repository/database connection abstraction (`DatabaseBackend` + `UnitOfWork` + `ArtifactStore`) rather than rewriting all domain logic in an ORM (such as SQLAlchemy). Keep `SqliteBackend` as a first-class supported engine alongside `PostgresBackend`.
- **Consequences:**
  - *Positive:* Zero regression to offline desktop/CLI workflows; incremental PR-by-PR migration (#104 -> #105); deterministic SQL remains auditable and fast.
  - *Negative:* Dual-dialect SQL compatibility rules must be enforced by tests (no unguarded `PRAGMA`, `?` vs `%s` normalized via backend wrapper, canonical types).

---

## ADR-003: PostgreSQL Row-Level Security + Dedicated Pre-Auth Boundary

- **Context:** `_authorized_transaction(auth, state, token)` currently opens two local SQLite files (`auth.sqlite3` and `state.sqlite3`) per request. `ai_earn/postgres_adapter.py` enforces `owner_id = current_setting('app.owner_id')`, which assumes `owner_id` is already known before running SQL. Login, registration, session lookup, and rate limiting run *before* `owner_id` is resolved.
- **Decision:** Split database execution into two explicit contexts in PostgreSQL:
  1. **Pre-Auth Context:** Queries `auth.accounts`, `auth.sessions`, `auth.auth_attempts`, and `auth.auth_audit` using a tightly scoped auth role/connection without requiring `app.owner_id`.
  2. **Tenant-Bound Business Context:** Once `AuthService` validates the session token and resolves `owner_id`, all business queries run inside a transaction executing `SET LOCAL app.owner_id = %s` under a **non-superuser role (`NOBYPASSRLS`)** against tables with `ENABLE` + `FORCE ROW LEVEL SECURITY`.
- **Consequences:**
  - *Positive:* Eliminates dual-file locking bottlenecks in the cloud while preserving defense-in-depth tenant isolation at both application (`WHERE owner_id = ...`) and database (RLS) layers.
  - *Negative:* Requires strict discipline so business tables can never be queried on the pre-auth DB role.

---

## ADR-004: Durable DB-Backed Worker Queue Replacing In-Memory `AgentScheduler`

- **Context:** `AgentScheduler` (`ai_earn/agent_orchestrator.py`) currently runs a daemon `threading.Thread` inside the server process holding a 30-minute user session `token` (`self._token`) and in-memory `_owner_sched_stats`. If the server restarts or the 30-minute token expires, background scheduling stops.
- **Decision:** Move scheduled execution and async tasks to PostgreSQL-backed durable queues (`agent_schedules`, `worker_jobs`, `task_queue`, `queue_leases`) claimed by `Cloud Worker` processes using `SELECT ... FOR UPDATE SKIP LOCKED`, unique `lease_id` fencing, periodic heartbeats, and `classify_failure()` retry policies—without relying on a user's browser session token.
- **Consequences:**
  - *Positive:* Background jobs run reliably even when the user's laptop is closed or logged out; multi-worker safety via lease fencing; no silent lost work on deploy restarts.
  - *Negative:* Requires explicit schedule ownership and approval token verification inside worker commits so autonomy never bypasses human approvals.

---

## ADR-005: Private S3-Compatible Object Storage for Cloud Artifacts

- **Context:** `product_factory.py` (`_artifacts_root()`), `invoices.py`, and `marketplace_engine.py` store generated ZIP bundles, PDFs, and export packs on local disk (`~/.ai_earn/artifacts`). Cloud containers have ephemeral filesystems.
- **Decision:** Abstract artifact persistence behind an `ArtifactStore` protocol: `LocalArtifactStore` for local-first mode and `S3ArtifactStore` for cloud mode. Cloud buckets block all public access, encrypt at rest, store objects under server-derived tenant prefixes (`tenants/{owner_id}/...`), and serve downloads only after server authorization via short-lived presigned URLs or authorized streaming.
- **Consequences:**
  - *Positive:* Stateless API/worker containers can scale and restart without losing generated products or invoice PDFs.
  - *Negative:* Requires local S3 mock/MinIO or fake store in CI tests and lifecycle/deletion hooks for `account_deletion.py`.

---

## ADR-006: Outbound-Only Optional Local Agent Protocol

- **Context:** Users may optionally want local AI inference (Ollama on `127.0.0.1:11434`) or bounded local file workflows while keeping cloud automation independent of their laptop.
- **Decision:** Implement an optional `ai_earn agent` client that connects **outbound-only** over HTTPS/WSS to the Cloud Control Plane using a per-agent revocable token paired in the dashboard. It never opens a listening port, never exposes local SQLite files, and processes only jobs explicitly targeted to `local` execution.
- **Consequences:**
  - *Positive:* Zero NAT/firewall port-forwarding required; works behind home/corporate NAT; cloud workflows are unaffected when the laptop is offline.
  - *Negative:* Local-targeted jobs sit queued until an authorized local agent checks in or expire cleanly at TTL.

---

## ADR-007: Fail-Closed Storage Engine Selection (No Silent Fallback)

- **Context:** `ai_earn/postgres_adapter.py` already enforces explicit opt-in via `AI_EARN_POSTGRES_DSN` and `psycopg`. Silently falling back to SQLite if Postgres is misconfigured in production would split tenant data across ephemeral container disks and risk data loss or cross-environment confusion.
- **Decision:** Require explicit `AI_EARN_STORAGE_BACKEND` (`sqlite` default for local mode, `postgres` for cloud mode). When `postgres` is selected, any missing `AI_EARN_POSTGRES_DSN`, missing `psycopg`, failed connection, or schema mismatch **must fail startup immediately** and never fall back to SQLite.
- **Consequences:**
  - *Positive:* Eliminates split-brain storage failures in staging/production while keeping local-first `sqlite` mode effortless.
  - *Negative:* Cloud deployments fail health/readiness checks immediately if Postgres is unreachable (desired fail-closed behavior).

---

## ADR-008: Preservation of M11 Live-Payment Block and Existing Security Gates

- **Context:** Phase 4 established strict offline-vs-live gates (`live_blocked: true`, `ProviderConfig(mode="live")` blocked), human approvals (`approval_required`), verified-settlement finance rules (`verified=0` until human CSV/bank confirmation), CSRF/Origin/Host/CSP checks, and SSRF protection (`validate_public_fetch_url`).
- **Decision:** Cloud migration must **not** weaken or bypass any of these controls. `EarnOSHTTPServer` (`local_server.py`) remains loopback-only (`127.0.0.1`/`localhost`/`::1`); FastAPI cloud endpoints re-implement equivalent or stronger CSRF/Origin/Host/CSP/body-size protections; and `live_blocked: true` stays enforced across staging and initial production until explicit M11 sign-off.
- **Consequences:**
  - *Positive:* Cloud rollout introduces zero regression in payment safety, financial audit integrity, or web security posture.
  - *Negative:* Live payment providers remain gated until separate compliance/M11 approval after Phase 5 acceptance.
