# Comprehensive Project Audit — Ai-earn

**Audit date:** 2026-11-30  
**Repository:** `ay23-byte/Ai-earn`  
**Active branch:** `arena/9f34c88e-ai-earn` (branched from `main` at `d2d4e893e0269216df82b725de6f0c659731abb6`, PR #119 merge commit)  
**Audit methodology:** Direct inspection of source files, CI workflows, Docker/Compose manifests, automated verification tools, static analysis (`ruff`, `mypy`), full unit-test execution, and targeted runtime defect reproduction. Prior docs were treated as claims to verify against code.

---

## 1. Executive Summary & Classifications

Ai-earn is a ~47,427-LOC Python 3.11+ modular monolith with a vanilla SPA frontend (`dashboard/`), supporting both a **stdlib-only local-first loopback mode** (`python -m ai_earn serve`, SQLite v33) and an **optional hybrid Cloud mode** (FastAPI + PostgreSQL 16 with `FORCE ROW LEVEL SECURITY` + S3/MinIO + lease-fenced `CloudWorker` + outbound-only `LocalAgent`).

While all 106 existing unit test files pass against SQLite/fakes and static checks (`ruff`, `mypy`, `security_check`, `phase5_release_gate`, `production_deploy_gate`, `security_verification`) pass, **live Cloud/PostgreSQL staging has critical runtime defects** that were not caught because `tools/staging_smoke.py` never exercised the affected read/aggregation endpoints against PostgreSQL.

| Status | Meaning |
|---|---|
| **COMPLETE** | Verified in code and tests; meets security, persistence, and contract invariants. |
| **PARTIAL** | Implemented and functional in primary paths, with specific gaps or missing edge-case coverage. |
| **BROKEN** | Verified defect causing HTTP 500/503, sign-in failure, or misleading UX in current code. |
| **MISSING** | Required capability/UX/coverage not yet implemented. |
| **BLOCKED** | Requires external infrastructure, credentials, Docker daemon, live Postgres, or human authorization unavailable in this environment. |
| **UNVERIFIED** | Exists in code/manifests; not executed live in this sandbox (e.g., live Docker Compose / live Postgres 16 / real browser visual contrast). |

---

## 2. Verified Baseline Checks (2026-11-30)

| Check | Command | Result | Notes |
|---|---|---|---|
| Git state | `git status`, `git log -n 5`, `gh pr list`, `gh issue list` | **PASS** | Clean working tree on `arena/9f34c88e-ai-earn` at `d2d4e89`; 0 open PRs, 0 open issues |
| Upstream `main` CI | `gh run list --limit 10` | **PASS** | `Python tests` (`47299828796`) and `Cloud Staging Build, Security & Smoke` (`47299828785`) green on `main` |
| Syntax & JS check | `node --check dashboard/app.js` | **PASS** | Exit 0 |
| Lint | `.venv/bin/ruff check ai_earn tests tools` | **PASS** | All checks passed |
| Type checks | `.venv/bin/mypy` + strict suites | **PASS** | `172` files + `54` strict + `28` strict (`0` errors; 2 untyped-def notes in `ai_assistant.py:605-606`) |
| Unit tests | `.venv/bin/python -m unittest "$f" -q` across all 106 files | **PASS** | All 106 test files returned `rc=0` (~548s sequential); tests run on SQLite / fake adapters |
| Security & release gates | `tools.security_check`, `tools.security_verification`, `tools.phase5_release_gate`, `tools.production_deploy_gate` | **PASS** | `live_blocked: true`, `infra_provisioned: false`, 82-table v33 parity reported |
| Live Docker / PostgreSQL 16 | `which docker psql` | **BLOCKED** | Neither `docker` nor `psql` server is installed in this sandbox (`requirements-cloud.txt` and `psycopg` are installed in `.venv` for FastAPI/mocked PG testing; live PG/Docker smoke runs in GitHub Actions) |

---

## 3. Confirmed Staging & Runtime Defects (`BROKEN`)

### Defect 1 — `GET /api/v1/ai/status` returns HTTP 500 on PostgreSQL (`Decimal` not JSON serializable) — `BROKEN`
- **Observed reproduction:** `JSONResponse(content={'usage': {'prompt_tokens': Decimal('0')}})` raises `TypeError: Object of type Decimal is not JSON serializable`.
- **Root cause:**
  1. In PostgreSQL (`psycopg3`), `SUM(BIGINT)` and `COALESCE(SUM(...), 0)` return `NUMERIC`, decoded as `decimal.Decimal`.
  2. `ai_earn/ai_provider_config.py:171-177` (`AIProviderConfigs.usage_totals`) returns raw SQL `COALESCE(SUM(prompt_tokens),0)` and `COALESCE(SUM(completion_tokens),0)` without converting to `int`.
  3. `ai_earn/cloud_api/app.py:761` (`ai_dispatch`) passes `result` directly to `fastapi.responses.JSONResponse`, which calls standard `json.dumps` with no `Decimal` encoder, throwing `TypeError` -> caught by `_observability_middleware` -> HTTP `500 internal_error`.
  4. `tools/staging_smoke.py` never calls `GET /api/v1/ai/status`, so CI missed it.

### Defect 2 — `GET /api/v1/dashboard/metrics` returns HTTP 503 (`metrics_unavailable`) on PostgreSQL — `BROKEN`
- **Observed reproduction:**
  - `net_cash_paise(Decimal('0'), Decimal('0'), Decimal('0'), Decimal('0'))` raises `ValueError: Financial aggregate components must be non-negative integer paise.` (`ai_earn/financial_math.py:16-18`).
  - `JSONResponse(...)` with `Decimal` raises `TypeError: Object of type Decimal is not JSON serializable`.
- **Root cause:**
  1. `ai_earn/dashboard_metrics.py` (lines 30-45, 257-325, 387, 464) and `ai_earn/revenue_analytics.py` (lines 56, 65, 163-236) return raw `COALESCE(SUM(...), 0)` / `AVG(...)` values (`Decimal` in PostgreSQL) without coercing exact integer paise via `int(...)`.
  2. `DashboardMetrics.get()` passes those `Decimal`s into `net_cash_paise(...)` (`ai_earn/dashboard_metrics.py:296, 323`) and includes `Decimal`s in the returned dict.
  3. `ai_earn/cloud_api/app.py:410-427` (`get_metrics`) wraps both `metrics.get(token)` and `_ok(...)` (`JSONResponse`) inside `try ... except Exception: return _error(503, "metrics_unavailable", ...)`, converting both `ValueError` and `TypeError` into HTTP **503**.
  4. **Additional `SUM`/`AVG` `Decimal` exposure across backend modules:** `ai_earn/finance.py`, `ai_earn/reporting_reconciliation.py`, `ai_earn/analytics.py`, and `ai_earn/observability.py:352` also return uncoerced `SUM(...)` values, and `ai_earn/cloud_api/app.py` uses raw `JSONResponse` in 8 routes without a centralized safe JSON serializer (`Decimal`, `date`/`datetime`, `UUID`, `bytes`).

### Defect 3 — `origin_rejected` (HTTP 403) on sign-in / mutating requests in non-default origins/proxies — `BROKEN`
- **Observed reproduction:**
  - `load_cloud_security_config({'AI_EARN_ENV': 'development'}).origin_allowed('http://127.0.0.1:8000')` -> **`False`**.
  - `load_cloud_security_config({'AI_EARN_ENV': 'production', 'AI_EARN_ALLOWED_HOSTS': 'app.example.com', 'AI_EARN_ALLOWED_ORIGINS': 'https://app.example.com:443'}).origin_allowed('https://app.example.com')` -> **`False`**.
- **Root causes:**
  1. `ai_earn/cloud_api/security.py:135-146`: development defaults only include bare schemes without ports (`http://127.0.0.1`, `http://localhost`), rejecting default `uvicorn`/`staging` port `:8000` when `AI_EARN_ALLOWED_ORIGINS` is unset.
  2. `ai_earn/cloud_api/security.py:60-69, 92-95`: `_normalize_origin` and `origin_allowed` do not strip default ports (`:80` for `http`, `:443` for `https`), causing valid requests to fail when either config or `Origin` includes `:443`/`:80`.
  3. `ai_earn/cloud_api/app.py:257-261` (`_check_api_guards`): rejects mutating requests on `Origin` mismatch before checking CSRF, and fails when deployed behind a reverse proxy or preview hostname unless every external origin is duplicated in `AI_EARN_ALLOWED_ORIGINS` with exact port formatting; also lacks structured diagnostic logging (without leaking secrets) for `host_rejected`/`origin_rejected`/`csrf_rejected`.
  4. `ai_earn/local_server.py:116-119`: `_origin_is_same` compares `Origin` with `"http://" + host` case-sensitively (`HTTP://Localhost:8080` vs `http://localhost:8080`).

### Defect 4 — Frontend displays `"Live backend disconnected. Existing offline snapshot remains available."` on HTTP 503 & lacks Pilot Invite / Backend-Mode UX — `BROKEN` / `PARTIAL`
- **Root causes in `dashboard/app.js` & `dashboard/app.html`:**
  1. `dashboard/app.js:2031-2063` (`refreshLiveDashboard`): treats ANY non-401 error from `/api/v1/dashboard/metrics` (including HTTP `503` from Defect 2 or HTTP `500`) as `"Live backend disconnected. Existing offline snapshot remains available."`, conflating server/endpoint failures with network disconnection.
  2. `dashboard/app.js:1876-1905` & `dashboard/app.html:40-48` (`registerForm`): never calls `GET /api/v1/pilot/policy` (`mode`, `invite_required`, `registration_open`) and has no `invite_code` input field, breaking self-service sign-up in Cloud pilot `invite_only` mode.
  3. `dashboard/app.js:805-814` (`apiJson`): does not retry/refresh `/api/v1/csrf` on a stale CSRF cookie (`csrf_rejected`), and surfaces raw `"Local backend request failed."` even in Cloud deployments.
  4. `dashboard/app.html:16-24, 42`: hardcodes `"LOCAL BUSINESS WORKSPACE"` / `"Private local SQLite storage"` even when served by Cloud API on PostgreSQL.

---

## 4. Subsystem-by-Subsystem Audit Matrix

| Subsystem | Files | Status | Evidence & Findings |
|---|---|---|---|
| **Auth, Sessions, Recovery, Rate Limiting** | `ai_earn/auth.py`, `ai_earn/auth_storage.py`, `ai_earn/cloud_api/app.py` | **COMPLETE** (with Origin UX fix needed) | PBKDF2-HMAC-SHA256, SHA-256 hashed session tokens, `__Host-ai_earn_session` in HTTPS prod, `SlidingWindowRateLimiter`, brute-force lockout, one-time recovery codes, `auth_audit` log. Needs `origin_rejected` normalization/dev-port fix and frontend CSRF refresh/pilot policy support. |
| **Cloud API Routing & JSON Serialization** | `ai_earn/cloud_api/app.py`, `ai_earn/cloud_api/security.py`, `ai_earn/cloud_api/runtime.py` | **BROKEN** | Raw `JSONResponse` crashes with `TypeError` on PostgreSQL `Decimal` (`ai/status` 500, `dashboard/metrics` 503). Origin normalization fails on default `:80`/`:443` and dev `:8000`. |
| **PostgreSQL & SQLite Storage Parity** | `ai_earn/storage/postgres_schema.py`, `postgres_backend.py`, `sqlite_backend.py`, `migrations/v02..v33` | **PARTIAL** | 82-table v33 schema parity, 76 RLS tables (`FORCE ROW LEVEL SECURITY`, `NOBYPASSRLS`), `HybridRow`, `?`->`%s` SQL adaptation, `bool`->`BIGINT` param adaptation. **Gap:** `PostgresCursorAdapter` returns raw `psycopg` `Decimal` from `SUM`/`AVG`, and `tools/staging_smoke.py` lacks full endpoint coverage against Postgres. |
| **Dashboard Metrics & Revenue Analytics** | `ai_earn/dashboard_metrics.py`, `ai_earn/revenue_analytics.py`, `ai_earn/analytics.py`, `ai_earn/financial_math.py` | **BROKEN** (on Postgres) | Exact integer paise math and strict separation of `verified`, `unverified`, `synthetic`, `projected` work on SQLite, but `COALESCE(SUM(...), 0)` / `AVG(...)` return `Decimal` on Postgres, breaking `net_cash_paise` and JSON serialization. |
| **AI Workspace, Provider Config & Approvals** | `ai_earn/ai_api.py`, `ai_earn/ai_assistant.py`, `ai_earn/ai_provider_config.py`, `ai_earn/agent_orchestrator.py` | **BROKEN** (`/ai/status` on PG) / **COMPLETE** (safety) | Consequential tools require explicit human approval with TTL and preview; emergency stop blocks consequential runs; external content is isolated as JSON data; `ai_provider_configs` hashes API keys. `/api/v1/ai/status` crashes on PG due to `Decimal` in `usage_totals`. |
| **Frontend SPA (17 views)** | `dashboard/app.html`, `dashboard/app.js`, `dashboard/app.css`, `dashboard/connected.html`, `dashboard/snapshot.js` | **PARTIAL** | Rich 17-view vanilla SPA, 0 `axe-core` WCAG violations in CI. **Gaps:** misleading 503->`"Live backend disconnected"` banner, missing `invite_code` / `/api/v1/pilot/policy` wiring, SQLite-only copy in cloud mode, no automatic CSRF retry on stale token, no dedicated multi-endpoint smoke check in browser/DOM test. |
| **Business Workflows (CRM, Proposals, Orders, Invoices, Product Factory, Marketplace)** | `ai_earn/opportunities.py`, `service_workspace.py`, `crm.py`, `order_drafts.py`, `invoices.py`, `product_factory.py`, `marketplace_engine.py`, `workspace_api.py` | **COMPLETE** (SQLite) / **UNVERIFIED** (several endpoints on PG) | Full CRUD + state transitions + idempotency keys + deterministic PDFs/ZIPs/CSVs + SSRF-guarded opportunity sources + manual export packs. Needs full PostgreSQL/Cloud API endpoint matrix verification (including `analytics`, `reconciliation`, `earnings-intel`, `invoices`, `payments`, `finance`). |
| **Financial Integrity & Payment Sandbox** | `ai_earn/finance.py`, `payments.py`, `payment_providers.py`, `settlement_reconciliation.py`, `reporting_reconciliation.py` | **COMPLETE** (with PG `Decimal` coercion needed) | Live Razorpay/Stripe blocked (`ProviderError`); HMAC-verified sandbox webhooks; explicit human confirmation required for verified settlement; strict 11-concept separation. `finance.py` & `reporting_reconciliation.py` need `int(...)` coercion on `SUM(...)` for Postgres safety. |
| **Background Worker & Artifact Storage (Local + S3)** | `ai_earn/worker/cloud_worker.py`, `ai_earn/storage/artifact_store.py`, `ai_earn/storage/s3_store.py` | **COMPLETE** | Lease-fenced `SKIP LOCKED` claims, expired lease recovery, approval gating for consequential jobs, owner-prefixed `S3ArtifactStore` (`AES256`/`aws:kms`, <=300s presigned GET, GDPR purge). |
| **Local Workstation Agent** | `ai_earn/agent/agent_hub.py`, `ai_earn/agent/local_agent.py`, `ai_earn/agent/agent_cli.py` | **COMPLETE** | Outbound-only, 5-min single-use pairing code -> revocable Bearer token hash, canonical path/reparse/SQLite sandboxing, `AI_EARN_LOCAL_AGENTS_ENABLED` kill switch. |
| **Observability, Pilot Telemetry & Operations** | `ai_earn/observability.py`, `ai_earn/pilot_telemetry.py`, `ai_earn/structured_logging.py`, `tools/*.py` | **PARTIAL** | Redacted JSON logs, `/healthz`, `/readyz`, `/api/v1/ops/*`, Prometheus export, SSRF-safe webhook alerts, `collect_pilot_telemetry` (RLS-safe). **Gap:** `observability.py:352` queries `ai_token_usage` `SUM(...)` without `int(...)`; `observability.py` snapshot should coerce cleanly. |
| **Backup, DR, Production Config & CI/CD** | `ai_earn/backup.py`, `production_config.py`, `tools/postgres_backup_drill.py`, `deploy/production/*`, `.github/workflows/*` | **COMPLETE** (staging CI) / **BLOCKED** (live prod infra) | 32-version SQLite backup chain, encrypted backup support, `pg_dump`/restore parity drill in `cloud_staging.yml`, fail-closed `validate_cloud_production`. Live cloud provisioning and external pentest remain `BLOCKED` on external infra/human review. |

---

## 5. Key Root-Cause Summary for Immediate Remediation

1. **PostgreSQL `Decimal` & JSON Serialization:** Fix at **both** layers — (a) introduce a centralized safe JSON serializer (`ai_earn/json_utils.py` / Cloud API `SafeJSONResponse`) handling `Decimal`, `datetime`/`date`, `UUID`, `bytes`, and (b) coerce SQL `SUM`/`AVG` outputs at their source (`ai_provider_config.py`, `dashboard_metrics.py`, `revenue_analytics.py`, `analytics.py`, `finance.py`, `reporting_reconciliation.py`, `observability.py`) so `financial_math.net_cash_paise` and domain logic receive exact Python `int`s on both SQLite and PostgreSQL.
2. **Cloud Origin/Host & Local Server Normalization:** Fix `CloudSecurityConfig` default dev ports / default port normalization (`:80`/`:443`), case-insensitive `Origin` comparison in `local_server.py`, and safe diagnostic logging for rejected Host/Origin/CSRF.
3. **Frontend Connectivity, Error Semantics & Pilot UX:** Fix `dashboard/app.js` `refreshLiveDashboard` so 500/503 API errors report backend service errors rather than `"Live backend disconnected"`, wire `GET /api/v1/pilot/policy` + `invite_code` in registration, add CSRF auto-refresh on `csrf_rejected`, and adapt Cloud vs Local workspace subtitle cleanly.
4. **Staging Smoke & Simulated-PostgreSQL Test Coverage:** Extend `tools/staging_smoke.py` and unit tests to hit `GET /api/v1/ai/status`, `GET /api/v1/dashboard/metrics`, `GET /api/v1/workspace/analytics`, `GET /api/v1/workspace/earnings-intel`, `GET /api/v1/workspace/reconciliation`, and `GET /api/v1/ops/metrics` with `Decimal`-returning PostgreSQL rows so regressions are caught automatically before staging deployment.
