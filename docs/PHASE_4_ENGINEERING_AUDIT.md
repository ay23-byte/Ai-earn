# Phase 4 — Full Repository Engineering Audit

**Audit Date:** 2026-12-01  
**Audited Baseline:** `main` at `bf486e27151a04af8ac49b95c898564440af6760` (post-PR #95 merge)  
**State Schema:** v31 (`LATEST_SCHEMA_VERSION = 31`, 30 migrations `v02.py..v31.py`)  
**Runtime Dependency Profile:** Python 3.11+ standard library only (`requirements-dev.txt` for CI lint/type tools only)  
**Purpose:** Truthful, code-verified classification of every major Ai-earn subsystem, integration boundaries, broken/missing links, and dependency map prior to PRs 1–8.

> **Historical engineering audit:** This v31 / pre-PR #103 inventory is a point-in-time baseline, not a current code or security inventory. Current schema and worktree evidence are in `STATE_MIGRATIONS.md`, `TESTING.md`, and `COMPLETION_LEDGER.md`.

---

## 1. Subsystem Classification Matrix

Classification key (per Phase 4 specification):
- **Implemented and tested:** End-to-end backend + persistence + automated tests verified on `main`.
- **Implemented but insufficiently tested:** Implementation exists in codebase, but lacks full boundary, failure, or HTTP/E2E coverage.
- **Partially implemented:** Core logic exists, but missing required API/UI/lifecycle links or edge-case enforcement.
- **Mocked or simulated:** Runs against deterministic stubs or mocked HTTP handlers in tests; not proven against live external services.
- **Requires external credentials:** Live execution depends on merchant/provider/AI tokens or test accounts outside the repo.
- **Requires human/operator verification:** Cannot be satisfied by CI alone (e.g., browser/NVDA accessibility, independent pentest, external bank confirmation, live test store sign-off).
- **Missing:** Not yet present in the codebase.

| Domain / Feature | Primary Modules | Current Classification | Evidence & Concrete Findings / Gaps |
|---|---|---|---|
| **Backend Architecture & HTTP Server** | `ai_earn/local_server.py`, `ai_earn/workspace_api.py`, `ai_earn/ai_api.py` | **Implemented and tested** (with **Partially implemented** body-limit/route gaps fixed in PR 1) | Loopback-only `ThreadingHTTPServer`, `HttpOnly` + `SameSite=Strict` session cookies, double-submit CSRF + `Origin` + `Host` checks. **Gap found:** `MAX_BODY = 16 * 1024` blocked >16 KB bank CSVs despite `settlement_reconciliation._MAX_CSV_BYTES = 1_000_000`; `proposals` lacked `PATCH` edit route; `refunds`/`fees` lacked HTTP routes; `opp-agent/analyses` dropped `opportunity_id` filter. |
| **Database Models & Migrations** | `ai_earn/state_storage.py`, `ai_earn/auth_storage.py`, `ai_earn/migrations/v02.py..v31.py` | **Implemented and tested** | Schema `v31` with `PRAGMA foreign_keys=ON`, WAL/integrity checks, `state_operations` idempotency, `state_audit` replay invariants, `backup_to` pre-migration chain (`before-v2..v31`), optional `postgres_adapter.py`. |
| **Auth, Sessions & Owner Isolation** | `ai_earn/auth.py`, `ai_earn/auth_storage.py`, `ai_earn/state_authorization.py`, `ai_earn/windows_security.py` | **Implemented and tested** + **Requires human/operator verification** | PBKDF2-HMAC-SHA256 (600k), single-use recovery codes + rotation, session TTL, per-row `owner_id` enforcement, Windows `icacls` / POSIX `0600`/`0700`. Physical Windows NTFS hardware/NVDA check remains operator-verified. |
| **Opportunity Discovery & Evaluation** | `ai_earn/opportunities.py`, `ai_earn/opportunity_intel.py`, `ai_earn/connectors/sources.py` | **Implemented and tested** (live sources **Requires external credentials** / network; connectors `gmail`/`drive`/`github` in `WorkspaceAPI` **Mocked or simulated**) | `OpportunityIntelService` supports `github_public`, `rss_feed`, `remoteok_api` with SSRF URL validation, dedup via `external_key`/`url_hash`, 0–100 Radar scoring, sync run pause/resume/cancel. `WorkspaceAPI._sandbox_connector` for `gmail`/`drive`/`github` uses deterministic local stubs. |
| **AI Opportunity Analysis & Proposal Generation** | `ai_earn/opportunity_agent.py`, `ai_earn/service_workspace.py`, `ai_earn/ai_assistant.py` | **Partially implemented** (closed partially in PR 1; deepened in PR 2) | Prompt-injection sanitization, `provenance`/`eligibility`, editable draft proposal creation (`status='draft'`). **Gaps found:** `Proposals` had no `update()` method or `PATCH` HTTP route to edit drafts before sending; `OpportunityAgent.analyze`/`prepare_application_draft` emitted no `state_audit` records; explicit pre-send approval state (distinct from `draft -> sent`) and duplicate-opportunity cross-linking need PR 2 hardening. |
| **Product Research** | `ai_earn/product_research.py` | **Implemented but insufficiently tested** | 9-factor scoring, SSRF-validated HTTP verification (`evidence_checked` on HTTP 2xx), GitHub competitor signals, `confidence_score`, `verified_facts` vs `hypotheses`, 14-day `stale_evidence` flag. Needs expanded HTTP/stale-cache/malformed-response boundary tests (PR 3). |
| **Product Factory & QA Pipeline** | `ai_earn/product_factory.py` | **Implemented but insufficiently tested** | 5 formats (`pdf_ebook`, `spreadsheet_xlsx`, `notion_template`, `python_tool`, `website_asset`), deterministic `spec_hash` + `MANIFEST.json`, fixed ZIP timestamps, placeholder/secret leak QA scan, `approve_job` gate. **Gap:** Needs explicit failure/corrupt-archive/missing-file/duplicate-file/manifest-mismatch/retry test suite (PR 3). |
| **Marketplace Integrations (Shopify, Etsy, Gumroad, Lemon Squeezy, Manual)** | `ai_earn/marketplace_engine.py`, `ai_earn/connectors/marketplace.py` | **Mocked or simulated** + **Requires external credentials** | `ShopifyAdminPublisher`, `EtsyOpenAPIPublisher`, OAuth refresh hook, mandatory `GET` read-back check, 429/5xx backoff, pagination across 4 sales fetchers, FX conversion warnings, QA publish gate. **Gap:** Tested exclusively via mocked HTTP handlers; requires controlled test-store validation + explicit field-comparison mismatch tests (PR 4). Gumroad/Lemon Squeezy publishing remains manual export pack (`manual_publication_required`). |
| **Orders, Invoices & Expenses** | `ai_earn/order_drafts.py`, `ai_earn/invoices.py`, `ai_earn/finance.py` | **Implemented and tested** | Unique accepted-proposal-to-order constraint, local PDF invoice artifacts (non-payment proof), owner-scoped expenses, `RefundRecords`, `FeeRecords`. **Gap fixed in PR 1:** `refunds` and `fees` had no HTTP endpoints in `WorkspaceAPI`. |
| **Payment & Settlement Reconciliation** | `ai_earn/finance.py`, `ai_earn/payment_providers.py`, `ai_earn/settlement_reconciliation.py`, `ai_earn/reporting_reconciliation.py` | **Partially implemented** + **Requires human/operator verification** | Live payments blocked (`ProviderConfig` `mode='live'` raises). `PaymentRecords` enforces `verified=0` until manual settlement + bank-statement CSV match + `confirmed=True`. **Gaps found:** `SettlementReconciliation.reconcile_statement` used `.fetchone()` (silently masking duplicate DB `provider_ref` rows, double-counting duplicate CSV rows, and hiding amount/status mismatch reasons) — fixed in PR 1; partial refunds/chargebacks/FX-difference reconciliation tolerance need PR 5 completion. |
| **Multi-Agent Orchestrator & Scheduler** | `ai_earn/agent_orchestrator.py` | **Partially implemented** | 10 agent roles + Phase I aliases, TTL-bound approval tokens, emergency stop, `cancel_run`, bounded `retry_run`, stale lease recovery, `AgentScheduler.pause`/`resume`. **Gaps:** `AgentScheduler` pause/resume and cycle status not exposed over `WorkspaceAPI` HTTP routes; retry classification (transient vs permanent) and concurrent run contention tests needed (PR 6). |
| **Background Tasks & Retry Mechanisms** | `ai_earn/task_queue.py`, `ai_earn/task_runner.py`, `ai_earn/project_task_runner.py` | **Implemented and tested** | Lease-based queue claiming, crash recovery, idempotent retry checks. |
| **Audit Logs** | `ai_earn/state_audit.py`, `ai_earn/state_storage.py` | **Implemented and tested** | Immutable owner-scoped `state_audit` + `state_operations` balance check; `GET /api/v1/workspace/audit`. Not tamper-evident against same-OS-user SQLite edits (pre-disclosed limitation). |
| **Backups & Recovery** | `ai_earn/backup.py`, `ai_earn/state_recovery_comparison.py`, `ai_earn/health.py`, `ai_earn/doctor.py` | **Implemented and tested** | SQLite online backup, pre-migration backup chain, backup verification, keystream+HMAC encryption module (`backup.py`). Note: encryption uses a stdlib HMAC/keystream format rather than external KMS/`age`. |
| **Security Headers, CSP, CORS & Validation** | `ai_earn/local_server.py`, `tools/security_check.py`, `ai_earn/connectors/sources.py` | **Implemented and tested** + **Requires human/operator verification** | `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Cross-Origin-Resource-Policy: same-origin`, restrictive CSP, no wildcard CORS, SSRF IP/redirect checks, `.resolve().relative_to` traversal checks. Independent pentest pending (`docs/PENTEST_HANDOFF.md`). |
| **Unified Business Dashboard** | `dashboard/app.html`, `dashboard/app.js`, `dashboard/app.css` | **Partially implemented** + **Requires human/operator verification** | 17-section SPA connected to `/api/v1/*` routes; zero `0.0.0.0` binds; axe-core 0 violations in jsdom. **Gaps:** No UI controls yet for draft proposal editing, recording refunds/fees, CSV statement reconciliation upload, or scheduler pause/resume; browser Edge/Chrome + NVDA manual audit pending (PR 7). |
| **GitHub Actions & Automated Acceptance** | `.github/workflows/tests.yml`, `tools/windows_phase3_gate.py`, `tools/windows_candidate_smoke.py` | **Implemented and tested** | 4-leg matrix (`ubuntu-latest` & `windows-latest` × Python `3.11` & `3.13`), Ruff, Mypy (+ `--strict` on 52 files), `compileall`, `security_check --audit`, `axe-core`, `unittest discover`, `windows_phase3_gate`. Run `46689360343` on `bf486e2` passed 4/4. |
| **Production Readiness & Docs** | `docs/PRODUCTION_READINESS.md`, `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md`, `docs/SECURITY_RELEASE_REVIEW.md`, `docs/PENTEST_HANDOFF.md`, `README.md` | **Partially implemented** | Several docs (`PRODUCTION_READINESS.md`, `LOCAL_OPERATOR_ACCEPTANCE_DRILL.md` header, `PENTEST_HANDOFF.md`) still carry older commit SHAs, `v30` / `29 backups` references, or pre-HTTP-API scope notes; `docs/PHASE_4_ACCEPTANCE_REPORT.md` not yet created (PR 8). |

---

## 2. End-to-End Dependency Map

```text
[Authorized Sources / Manual Intake]
  └─(SSRF check + dedup)─▶ [opportunities]
                              │
                              ▼
                     [OpportunityAgent] ──(prompt-injection sanitized + provenance)
                              │
                              ▼
             [proposals (draft)] ──(PATCH edit + human send/accept)──▶ [customer_orders]
                                                                            │
                                                                            ▼
[ProductResearchEngine] ──(live HTTP 2xx + freshness)                 [invoices (PDF)]
         │                                                                  │
         ▼                                                                  ▼
[ProductFactory (5 formats)] ──(QA + MANIFEST.json + ZIP)          [payment_records (verified=0)]
         │                                                                  ▲
         ▼                                                                  │
[MarketplaceEngine] ──(QA gate + GET read-back)──▶ [marketplace_listings] ──┴──(FX + sales sync)
                                                                            │
[FeeRecords + RefundRecords + ExpenseRecords] ──────────────────────────────┤
                                                                            ▼
[SettlementReconciliation (CSV match + human confirm)] ──────▶ [ReportingReconciliation]
                                                                            │
                                                                            ▼
[AgentOrchestrator (10 roles + TTL approvals + emergency stop)] ◀───────────┘
         │
         ▼
[EarnOSHTTPServer (loopback) + Dashboard SPA + Backup/Recovery + GitHub Actions]
```

---

## 3. Gaps Addressed Immediately in PR 1 vs. Scheduled PRs 2–8

### Closed in PR 1 (this PR)
1. **Draft Proposal Editability (`ai_earn/service_workspace.py`, `ai_earn/workspace_api.py`):** Added `Proposals.update()` (strictly `draft`-only, idempotent, audited via `("draft", "proposal_updated"): "draft"`) and `PATCH /api/v1/workspace/proposals/{id}`.
2. **Opportunity Agent Audit Trail & Filter (`ai_earn/opportunity_agent.py`, `ai_earn/workspace_api.py`):** Recorded `state_audit` entries (`opportunity_analyzed`, `opportunity_proposal_drafted`) and forwarded `opportunity_id` query filter on `GET /api/v1/workspace/opp-agent/analyses`.
3. **Settlement Duplicate & Mismatch Diagnostics (`ai_earn/settlement_reconciliation.py`):** Fixed `reconcile_statement` so duplicate CSV rows and duplicate DB `provider_ref` rows are detected and refused instead of silently matched with `.fetchone()`, and structured mismatch diagnostics (`amount_mismatch`, `status_not_settled`) are returned.
4. **Refunds & Fees HTTP API + Import Body Cap (`ai_earn/workspace_api.py`, `ai_earn/local_server.py`):** Exposed `/api/v1/workspace/refunds`, `/api/v1/workspace/fees`, and `/api/v1/workspace/fees/{id}/actions/verify`, and aligned `MAX_IMPORT_BODY = 1_048_576` on `/settlement/reconcile` and `/customers/import` while preserving `MAX_BODY = 16 * 1024` elsewhere.
5. **Integration Boundary Test Suite (`tests/test_pr1_integration_boundaries.py`):** Added HTTP + service boundary tests covering all 4 gaps and cross-owner isolation.

### Remaining Roadmap (PRs 2–8)
- **PR 2:** Opportunity-to-Proposal explicit pre-send approval workflow, duplicate opportunity cross-source linking, and frontend proposal edit/approval controls.
- **PR 3:** Product Factory failure/corrupt-archive/duplicate-file/manifest-mismatch/retry test suite and Product Research freshness/malformed-response tests.
- **PR 4:** Marketplace listing field-comparison verification, duplicate-listing prevention across providers, and controlled live test-account integration harness (`workflow_dispatch` / secret-gated).
- **PR 5:** Partial refunds, chargebacks, FX conversion difference tracking, and tolerance-aware settlement matching.
- **PR 6:** Multi-agent retry classification, HTTP scheduler pause/resume/status routes, and concurrent/timeout stress tests.
- **PR 7:** Dashboard controls for proposal editing, refund/fee logging, CSV statement upload, scheduler controls, and full E2E API-to-UI consistency tests.
- **PR 8:** Security hardening audit tests, CI workflow expansion, stale docs cleanup, and `docs/PHASE_4_ACCEPTANCE_REPORT.md`.
