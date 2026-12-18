# Phase 4 Acceptance Report

**Date:** 2026-12-02  
**Baseline:** `main` post-PR #101 (`fa84f90a7b3b31cfa40462d2dddb4b8915bcaf5f`) + PR 8 hardening  
**Schema Version:** v33 (`LATEST_SCHEMA_VERSION = 33`, migrations `v02.py..v33.py`, 32 pre-migration backups)  
**Runtime Dependency Profile:** Python 3.11+ standard library only  

> **Historical acceptance snapshot:** This report's schema-v33 and Phase 4 evidence are dated and do not describe the current v38 candidate. Current local validation and open gates are in `TESTING.md` and `COMPLETION_LEDGER.md`; they do not establish deployment or external acceptance.

---

## 1. Phase 4 Delivery Summary (PRs 1–8)

| PR | Scope | Key Modules & Verification |
|---|---|---|
| **PR 1** (PR #96) | Repository engineering audit + integration boundaries (`PATCH /proposals/{id}`, `OpportunityAgent` audit trail + `opportunity_id` filter, `SettlementReconciliation` duplicate/mismatch diagnostics, `/refunds` & `/fees` HTTP routes, `MAX_IMPORT_BODY = 1_048_576`) | `docs/PHASE_4_ENGINEERING_AUDIT.md`, `tests/test_pr1_integration_boundaries.py` |
| **PR 2** (PR #97) | Schema `v32`: Opportunity-to-Proposal pre-send approval state, duplicate opportunity cross-source linking, and frontend proposal edit/tracking controls | `ai_earn/migrations/v32.py`, `tests/test_pr2_opportunity_proposal.py` |
| **PR 3** (PR #98) | Product Factory & Product Research hardening: corrupt archive/missing-file/duplicate-file/manifest-mismatch/retry failure suite and stale-evidence/malformed-response HTTP tests | `ai_earn/product_factory.py`, `ai_earn/product_research.py`, `tests/test_pr3_product_factory.py` |
| **PR 4** (PR #99) | Marketplace completion: mandatory `GET` read-back field comparison, cross-provider duplicate-listing prevention, archive/verify lifecycle routes, Windows ACL-safe live test-store harness | `ai_earn/marketplace_engine.py`, `tools/marketplace_live_harness.py`, `tests/test_pr4_marketplace.py` |
| **PR 5** (PR #100) | Schema `v33`: Partial/full refunds, `ChargebackRecords`, `FxDifferences`, tolerance-aware (`tolerance_paise`/`tolerance_bps`/FX-adjusted) CSV settlement matching, and `detailed_reconciliation` | `ai_earn/migrations/v33.py`, `ai_earn/finance.py`, `ai_earn/settlement_reconciliation.py`, `ai_earn/reporting_reconciliation.py`, `tests/test_pr5_finance_reconciliation.py` |
| **PR 6** (PR #101) | Multi-agent retry classification (`permanent` vs `transient`), exponential backoff, permanent failure retry blocking, durable owner-scoped scheduler state, `cycle_timeout_seconds`, HTTP `/agents/scheduler*` & classification routes, 10-thread concurrency stress tests | `ai_earn/agent_orchestrator.py`, `ai_earn/workspace_api.py`, `tests/test_pr6_agents_scheduler.py` |
| **PR 7** (PR #101) | Dashboard UI parity (`refunds`, `fees`, `chargebacks`, `fx-differences` CRUD + verification, CSV statement upload & tolerance reconciliation, detailed financial discrepancy report, scheduler pause/resume/start/stop & run failure classification) + E2E API-to-UI consistency tests | `dashboard/app.html`, `dashboard/app.js`, `tests/test_pr7_dashboard_e2e.py` |
| **PR 8** (current) | Loopback bind enforcement inside `EarnOSHTTPServer.__init__`, HTTP/CSRF/Origin/Host/SSRF/body-cap security hardening tests (`tests/test_pr8_security_hardening.py`), `tools/security_check.py` HTML coverage, `tools/windows_phase3_gate.py` Phase 4 focus coverage, `workflow_dispatch` `live_marketplace_smoke` CI job, and documentation alignment | `ai_earn/local_server.py`, `.github/workflows/tests.yml`, `tools/security_check.py`, `tools/windows_phase3_gate.py`, `tests/test_pr8_security_hardening.py` |

---

## 2. Automated Verification Gate

All automated gates must pass on the candidate commit before considering any release tag:

1. **Static & Type Gates:**
   - `python -m ruff check ai_earn tests tools`
   - `python -m mypy` and `python -m mypy --strict ai_earn/financial_math.py ai_earn/migrations ai_earn/postgres_adapter.py ai_earn/structured_logging.py ai_earn/connectors`
   - `python -m compileall -q ai_earn tests tools`
   - `node --check dashboard/app.js`
2. **Security & Accessibility Gates:**
   - `python -m tools.security_check` and `python -m tools.security_check --audit` (`stdlib only` — clean)
   - `AXE_HOME=... node --experimental-vm-modules tools/accessibility_audit.mjs dashboard/index.html dashboard/app.html dashboard/connected.html` (`0` violations)
   - `python -m unittest tests.test_pr8_security_hardening -v`
3. **Cross-Platform Test Matrix (`.github/workflows/tests.yml`):**
   - `ubuntu-latest` (`Python 3.11`, `Python 3.13`) and `windows-latest` (`Python 3.11`, `Python 3.13`, including `python -m tools.windows_phase3_gate`)
   - Capture the exact test count, skips, and exit status from the candidate commit's CI run.

---

## 3. Truthful Boundaries & Remaining Human/Operator Gates

Phase 4 completion does **not** override or replace the following explicit operator gates:

- **Live Payments Remain Blocked (`M11`):** `ProviderConfig(mode="live")` fails closed; sandbox/provider events and CSV settlement matches never auto-mark payments as verified income without explicit human confirmation. See `docs/PRODUCTION_READINESS.md`.
- **Independent External Penetration Test:** Pending external engagement using `docs/PENTEST_HANDOFF.md`.
- **Operator Windows Hardware & Accessibility Drill:** Browser contrast/keyboard/NVDA verification and local NTFS backup/restore verification on the operator's Windows machine remain manual per `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md`.
- **Live Marketplace Store Verification:** Automated unit/E2E suites use deterministic stubs/local HTTP fixtures; live merchant credentials are exercised only on explicit `workflow_dispatch` runs of `.github/workflows/live_marketplace_smoke.yml` via `tools/marketplace_live_harness.py`.
