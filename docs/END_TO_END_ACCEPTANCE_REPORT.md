# End-to-End Acceptance & Remediation Report — Ai-earn (2026-11-30, Schema v33)

**Branch:** `arena/9f34c88e-ai-earn` (from `main` `d2d4e893e0269216df82b725de6f0c659731abb6`)  
**Schema Version:** v33 (`LATEST_SCHEMA_VERSION = 33`, `78` state tables + `4` auth tables = `82` tables, `76` PostgreSQL `FORCE ROW LEVEL SECURITY` tenant tables)  
**Status at the historical schema-v33 snapshot:** Controlled staging & local-first workflows **PASS** (`ready_for_controlled_staging_soak: true`); public production launch and live payments remain gated (`ready_for_public_launch: false`, `live_blocked: true`).

> **Historical evidence warning:** This report's branch, schema, and readiness results are not current. The fetched `origin/main` is schema v38; the local worktree is dirty. See `TESTING.md` and `COMPLETION_LEDGER.md` for current local validation and limitations. A readiness result is not a live deployment or external acceptance.

---

## 1. Remediated Defects (Phases 1–4)

| Area | Root Cause Fixed | Verification |
|---|---|---|
| **PostgreSQL `Decimal` / JSON Serialization** | SQL `SUM`/`AVG`/`COUNT` returning `decimal.Decimal` broke `net_cash_paise`, `JSONResponse`, `ai_provider_config`, `dashboard_metrics`, `revenue_analytics`, `analytics`, `finance`, and `reporting_reconciliation`. | `ai_earn/json_utils.py` (`exact_int`, `to_json_safe`, `safe_json_dumps`), FastAPI `_json_response`, and `tests/test_pr120_cloud_decimal_origin_ux.py` (9/9 PASS). |
| **Origin / Default-Port Normalization** | `CloudSecurityConfig.origin_allowed` rejected dev `:8000` origins and explicit `:80`/`:443` default ports; `EarnOSHandler._origin_is_same` was case/port-sensitive; guard rejections lacked diagnostic logs. | `_canonical_origin` in `ai_earn/cloud_api/security.py`, `local_server.py` normalization, redacted `auth_failure` logs in `cloud_api/app.py`, and live `uvicorn` HTTP E2E. |
| **Dashboard Connectivity, CSRF & Pilot UX** | HTTP 500/503 responses triggered misleading `"Live backend disconnected"` copy; missing `/api/v1/pilot/policy` `invite_code` UI; no auto-retry on `csrf_rejected`. | `dashboard/app.html` + `dashboard/app.js` (`isNetworkError`, `applyPilotPolicy`, 1-time CSRF retry), `tests/test_frontend_spa.py` (24/24 PASS), `tests/test_pr7_dashboard_e2e.py` (6/6 PASS), and `jsdom` DOM checks (`FRONTEND_DOM_TESTS_CLEAN_OK`). |

---

## 2. End-to-End Acceptance Verification (Phases 5–16)

1. **Multi-Journey Cloud API E2E (`tests/test_pr121_e2e_journeys_and_schema_parity.py`):**
   - Pilot invite rejection (`403`) & cohort registration (`201`).
   - Full revenue pipeline: opportunities → customers → services/publish → proposals/approve/send/accept → orders → invoices/issue/PDF → payments (`initiated` → `received` → `settled`, `ProviderConfig(mode="live")` blocked with `ProviderError`) → fees/expenses/refunds → `/api/v1/workspace/finance/eleven-concepts`, `/api/v1/dashboard/metrics`, `/api/v1/workspace/analytics`, `/api/v1/workspace/earnings-intel`, `/api/v1/workspace/reconciliation` under simulated PostgreSQL `Decimal` rows.
   - Product factory → `CloudWorker` build → `S3ArtifactStore` presigned/binary download → marketplace listing.
   - AI proposals/approvals + `/api/v1/ai/emergency/stop` & `/api/v1/ai/emergency/clear`.
   - `CloudWorker` expired-lease recovery (`claim_next_job` → `requeue_expired_leases` → completion).
   - `LocalAgentHub` pairing → bearer exchange → `approved_folder_read` poll/complete → revoke → `401`.
   - Cross-tenant `404` isolation across 9 endpoints and `/api/v1/ops/{metrics,metrics.prom,alerts,pilot}` Bearer ops telemetry.
2. **Schema Parity & Backup/DR (`tests/test_pr121_e2e_journeys_and_schema_parity.py`, `docs/BACKUP_AND_RECOVERY.md`, `docs/STATE_MIGRATIONS.md`):**
   - Verified v33 SQLite/PostgreSQL parity (`78` state + `4` auth = `82` tables, `76` RLS tables with `ENABLE/FORCE ROW LEVEL SECURITY`).
   - Verified `create_backup` → `verify_backup` → `encrypt_backup` → `decrypt_backup` → `verify_backup` and `redact_dsn` credential stripping.
3. **Concurrency & Load Benchmarks (`tools/launch_readiness.py`):**
   - 3-tenant / 9-job benchmark (`tools.launch_readiness --with-load-benchmark --json`): `ok: true`, `exactly_once_ok: true`, `critical_alerts: 0`, `http_p50_ms: 23.759`, `http_p95_ms: 107.724` (the historical benchmark used a `< 2000ms` limit; this measured result is also below the current `< 1500ms` pilot target), `worker_cycle_p95_ms: 390.597`.
   - 4-tenant / 16-job benchmark (`run_load_benchmark(tenants=4, jobs_per_tenant=4)`): `ok: true`, `exactly_once_ok: true`, `jobs_completed: 16/16`, `critical_alerts: 0`, `http_p50_ms: 35.336`, `http_p95_ms: 215.751`, `worker_cycle_p95_ms: 333.635`.
4. **Static Analysis, Accessibility, Security & Release Gates:**
   - `ruff check ai_earn tests tools` (`exit 0`), `mypy` (`173` files, `exit 0`), `mypy --strict` (`55` + `28` files, `exit 0`), `compileall` (`exit 0`), `node --check dashboard/app.js` (`exit 0`).
   - `tools/accessibility_audit.mjs` (`axe-core` + `jsdom`): `0` WCAG 2.0/2.1 A/AA violations across `dashboard/{index,app,connected}.html`.
   - `tools.security_check`, `tools.security_verification --json` (`12/12`), `tools.phase5_release_gate --json` (`ok: true`), `tools.production_deploy_gate --json` (`ok: true`), and `tools.release_bundle` digest generation + verification (`ok: true`).
   - Full `unittest` sweep across all `106` test files (`1,249` tests ran, `22` optional live/PG skips; `tests/test_frontend_spa.py` fixed and re-verified `24/24` PASS alongside `test_pr7_dashboard_e2e.py`, `test_pr120_cloud_decimal_origin_ux.py`, and `test_pr121_e2e_journeys_and_schema_parity.py`).
