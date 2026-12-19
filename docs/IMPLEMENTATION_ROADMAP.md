# Implementation Roadmap — Ai-earn (2026-11-30 Remediation & Readiness)

**Date:** 2026-11-30
**Branch:** `arena/9f34c88e-ai-earn` (from `main` `d2d4e89`, PR #119)
**Audit:** `docs/COMPREHENSIVE_PROJECT_AUDIT.md`
**Principles:** Verify against code; preserve hybrid local-first + Cloud PG/S3 architecture; strict tenant isolation (`owner_id` + PG RLS); strict financial verification boundaries (`live_blocked: true`); non-destructive changes; every phase backed by automated regression tests, `ruff`, and `mypy`.

> **Historical roadmap snapshot:** This document preserves its 2026-11-30 branch/baseline and point-in-time phase claims. It is not a current implementation tracker. The current schema is v38; current local validation and remaining acceptance gaps are documented in [`TESTING.md`](TESTING.md) and [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md). A local gate or test result is not deployment, production, or external-acceptance evidence.

---

## Historical Remediation & Hardening Phases (Phases 1–16)

### Phase 1 & 2 — Backend Serialization, Exact `Decimal`/PostgreSQL Coercion & Staging Endpoints (`[COMPLETED]`)
- **Defects addressed:**
  - `GET /api/v1/ai/status` returning HTTP 500 (`Decimal` not JSON serializable).
  - `GET /api/v1/dashboard/metrics` returning HTTP 503 (`Decimal` in `net_cash_paise` + `JSONResponse`).
  - Uncoerced SQL `SUM()`/`AVG()` `Decimal` values across `ai_provider_config.py`, `dashboard_metrics.py`, `revenue_analytics.py`, `analytics.py`, `finance.py`, `reporting_reconciliation.py`, `observability.py`.
- **Implemented:**
  1. Created `ai_earn/json_utils.py` (`exact_int`, `to_json_safe`, `safe_json_default`, `safe_json_dumps`) handling `decimal.Decimal`, `datetime`/`date`, `UUID`, `bytes`/`memoryview`, `set`/`frozenset`, and DB row objects.
  2. Routed all FastAPI JSON responses in `ai_earn/cloud_api/app.py` through `_json_response` (`to_json_safe`) and `ai_earn/local_server.py` `_json_bytes` through `safe_json_dumps`.
  3. Coerced SQL `SUM`/`AVG` outputs via `exact_int` in `ai_provider_config.py`, `dashboard_metrics.py`, `revenue_analytics.py` (plus `export_report` -> `safe_json_dumps`), `analytics.py`, `finance.py`, and `reporting_reconciliation.py`.
  4. Added redacted `get_metrics` exception logging in `ai_earn/cloud_api/app.py` and extended `tools/staging_smoke.py` to exercise `/api/v1/pilot/policy`, `/api/v1/ai/chat`, `/api/v1/ai/status`, `/api/v1/dashboard/metrics`, `/api/v1/workspace/analytics`, `/api/v1/workspace/earnings-intel`, `/api/v1/workspace/reconciliation`, and `/api/v1/workspace/finance/eleven-concepts`.
- **Verified:** `tests/test_pr120_cloud_decimal_origin_ux.py` (simulated PostgreSQL `Decimal`-returning cursor tests + live Cloud API E2E).

### Phase 3 — Auth, Session, CSRF, Origin/Host (`origin_rejected`) & Tenant Isolation (`[COMPLETED]`)
- **Defects addressed:**
  - `origin_rejected` in `CloudSecurityConfig` on dev `:8000` ports and explicit default `:80`/`:443` ports.
  - Case-sensitive `Origin` check in `local_server.py`.
  - Missing structured diagnostic logs (redacted) on `host_rejected`/`tls_required`/`origin_rejected`/`csrf_rejected`.
- **Implemented:**
  1. Added `_canonical_origin` in `ai_earn/cloud_api/security.py` stripping default `:80`/`:443` ports and normalizing scheme/host case in `_normalize_origin` and `origin_allowed`.
  2. Added `:8000` loopback dev origins (`http(s)://127.0.0.1:8000`, `http(s)://localhost:8000`) in development defaults while keeping production fail-closed (`https://` explicit allowlist).
  3. Normalized scheme/host/default-port `:80` in `ai_earn/local_server.py:_origin_is_same`.
  4. Added redacted `auth_failure` warning logs in `ai_earn/cloud_api/app.py:_check_api_guards` for `host_rejected`, `tls_required`, `origin_rejected`, and `csrf_rejected`.
- **Verified:** `tests/test_pr120_cloud_decimal_origin_ux.py` + `tests/test_pr118_cloud_rate_limit_and_ops_hardening.py` + `tests/test_pr106_cloud_api_s3_worker.py`.

### Phase 4 — Frontend Connectivity, Error Semantics, Pilot Invite UX & Cloud Mode Copy (`[COMPLETED]`)
- **Defects addressed:**
  - `"Live backend disconnected. Existing offline snapshot remains available."` shown on HTTP 500/503 API errors.
  - Missing `/api/v1/pilot/policy` + `invite_code` field in `dashboard/app.html` / `dashboard/app.js`.
  - No automatic CSRF retry when `csrf_rejected` occurs after server restart.
- **Implemented:**
  1. Updated `apiJson` and `refreshLiveDashboard` in `dashboard/app.js` to track `isNetworkError`, distinguish network disconnection from HTTP `500`/`503` backend errors, and auto-refresh `/api/v1/csrf` once on `403 csrf_rejected`.
  2. Added `applyPilotPolicy()` in `dashboard/app.js` and `#regInviteWrap`/`#regInviteCode`/`#pilotPolicyNotice` in `dashboard/app.html` to dynamically show/require `invite_code` when `invite_required === true`, disable/hide registration when `registration_open === false`, and neutralize local-only SQLite copy for hybrid Cloud/local usage.
- **Verified:** `node --check dashboard/app.js`, `tests/test_pr120_cloud_decimal_origin_ux.py`, `tests/test_pr7_dashboard_e2e.py`, and live Cloud API HTTP verification (`LIVE_E2E_OK`).

### Phases 5–8 — Business Workflows, Financial Integrity, AI Approvals & Worker/Storage Audit (`[COMPLETED]`)
- **Audited & Verified:**
  1. Audited SQL aggregate coercion across `ai_earn/agent_orchestrator.py` (`get_earnings_intelligence`), `ai_earn/reporting_reconciliation.py`, and `ai_earn/observability.py` (`ai_token_usage`) — confirmed all `SUM`/`COUNT`/`AVG` rows are coerced with `int(...)`/`exact_int(...)`.
  2. Verified WCAG 2.0/2.1 A/AA accessibility via `AXE_HOME=/tmp/axe-audit node tools/accessibility_audit.mjs dashboard/index.html dashboard/app.html dashboard/connected.html` (`0` violations across all 3 pages) and `jsdom` frontend DOM tests (`FRONTEND_DOM_TESTS_CLEAN_OK`: `invite_required` & `registration_open=false` DOM states, HTTP 503 vs true network disconnect status banner, 1-time automatic CSRF retry).
  3. Implemented and passed `tests/test_pr121_e2e_journeys_and_schema_parity.py::Phases5To8CloudE2EJourneysTests` against FastAPI Cloud API + simulated PostgreSQL `Decimal`-returning cursor + `S3ArtifactStore` + `CloudWorker` + `LocalAgentHub` + `ObservabilityCollector`:
     - Pilot invite policy rejection (`403`) and cohort registration (`201`).
     - Full business pipeline: opportunities -> customers -> services/publish -> proposals/approve/send/accept -> orders -> invoices/issue/PDF -> payments (initiated -> received -> settled, `live_blocked` `ProviderConfig(mode="live")` -> `ProviderError`) -> fees/expenses/refunds -> `/api/v1/workspace/finance/eleven-concepts`, `/api/v1/dashboard/metrics`, `/api/v1/workspace/analytics`, `/api/v1/workspace/earnings-intel`, `/api/v1/workspace/reconciliation` (all JSON-safe with zero `Decimal` leaks).
     - Product factory job -> `CloudWorker` build -> `S3ArtifactStore` presigned + binary download -> marketplace export listing.
     - AI proposals/approvals + `/api/v1/ai/emergency/stop` & `/api/v1/ai/emergency/clear`.
     - `CloudWorker` expired-lease recovery (`claim_next_job` -> clock advance -> `requeue_expired_leases` -> completion).
     - `LocalAgentHub` pairing code -> bearer exchange -> `approved_folder_read` job poll/complete -> agent revoke -> `401`.
     - Cross-tenant `404` isolation across Account B vs Account A and `/api/v1/ops/{metrics,metrics.prom,alerts,pilot}` Bearer ops telemetry.

### Phase 9 — Schema/Migration Parity & Backup/DR Verification (`[COMPLETED]`)
- **Audited & Verified:**
  1. Verified v33 SQLite/PostgreSQL schema parity (`tests/test_pr121_e2e_journeys_and_schema_parity.py::Phase9SchemaParityAndBackupDRTests.test_v33_sqlite_postgres_schema_and_rls_parity`): `78` state tables + `4` auth tables (`82` total tables), `76` tenant tables with `ENABLE/FORCE ROW LEVEL SECURITY`, `state_version == 33`, `auth_version == 1`.
  2. Verified `create_backup` (`verified=True`) -> `verify_backup` -> `encrypt_backup` -> `decrypt_backup` -> `verify_backup` round-trip and `redact_dsn` credential stripping (`test_encrypted_backup_verify_roundtrip_and_dsn_redaction`).
  3. Updated `docs/STATE_MIGRATIONS.md` (v1–v33) and `docs/BACKUP_AND_RECOVERY.md` (v33 / 32 chain backups) to match current code.

### Phases 10–16 — Security Review, Observability, CI/CD, Benchmarks & Final Docs (`[COMPLETED]`)
- **Verified & Authored:**
  1. Updated `docs/SECURITY_REVIEW.md` (2026-11-30 Hybrid Cloud & Remediation Addendum covering v33 RLS, Cloud API headers/Origin/rate-limiter/redacted logging, and `Decimal` safety) and `docs/OPERATIONAL_RUNBOOKS.md` (updated to v33 / 32 chain backups + Runbook 13 for pilot/launch/release tools).
  2. Created `docs/KNOWN_LIMITATIONS.md` and `docs/END_TO_END_ACCEPTANCE_REPORT.md` documenting verified workflows, sandbox boundaries, and remaining external/M11 gates.
  3. Ran `tools.launch_readiness --with-load-benchmark --json` (`3` tenants / `9` jobs `http_p95_ms: 107.724`, `exactly_once_ok: true`, `critical_alerts: 0`), `run_load_benchmark(tenants=4, jobs_per_tenant=4)` (`16/16` jobs `exactly_once_ok: true`, `http_p95_ms: 215.751`), `tools.release_bundle` digest generation & verification (`ok: true`, `digest_match: true`), and all `106` `tests/test_*.py` files (`1,249` ran, `22` optional skips; fixed `dashboard/app.js` inline `fetch(path, Object.assign({ credentials:"same-origin", cache:"no-store" }, ...))` regression surfaced by `tests/test_frontend_spa.py`).

---

## Archive: Historical Pre-Cloud Roadmap (2026-11-16 / 2026-11-17)

- **P0-1 through P0-5, P1-1 through P1-4, P2-1 through P2-4, P3-1 through P3-2, P4, P5-1 through P5-4:** Completed up through schema v29 and documented in `docs/CURRENT_RELEASE_CHECKPOINT.md` (PRs #103–#119 extended the project through schema v33, Cloud API, PostgreSQL 16 RLS, S3/MinIO, CloudWorker, LocalAgent, Observability, and Pilot Guardrails).
