# Completion Ledger — Ai-earn

**Status vocabulary:** `IMPLEMENTED_AND_VERIFIED` · `IMPLEMENTED_NOT_END_TO_END_VERIFIED` · `PARTIALLY_IMPLEMENTED` · `SIMULATED` · `MANUAL` · `BLOCKED` · `NOT_IMPLEMENTED`

A row may only be marked `IMPLEMENTED_AND_VERIFIED` when its acceptance criterion
has been **demonstrated against merged code**, with the evidence named. A passing
unit test whose subject is a stub is not verification.

---

## Baseline 0 — 2026-12-14, `main` @ `17163c5`

Merged history: PR #142 (`403a4f8`, Phases A–D) → PR #143 (`17163c5`, Phases E–H).
Schema v38, 38 migrations, 70,372 lines under `ai_earn/`, 132 test modules.

### Measured baseline (this audit, on `17163c5`)

| Gate | Result |
|---|---|
| Full test suite | `Ran 1666` → **OK (skipped=53)**, 0 failures (902 s) |
| A1–A9 acceptance (`ai_earn.generation.accept`) | **9/9 passed**, exit 0 |
| ruff (`ai_earn tests tools`) | clean |
| mypy default | clean, 240 files |
| `security_check` | pass |
| `security_verification` | ok=True, 12/12, `live_blocked=True` |
| Post-merge CI (run `49216789392`) | 6 jobs success, **PostgreSQL gate FAILURE** |

---

## Capability matrix

### A. Platform & security foundations

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| Password authentication | IMPLEMENTED_AND_VERIFIED | `ai_earn/auth.py`: PBKDF2-SHA256, 600,000 iterations, 16-byte salt, constant-time compare | Login over real HTTP succeeds; wrong password refused |
| Session & CSRF | IMPLEMENTED_AND_VERIFIED | `local_server.py` origin + `X-CSRF-Token` | Mutation without Origin → `403 origin_rejected` |
| Rate limiting | IMPLEMENTED_AND_VERIFIED | `_attempt()` per-subject + global sliding window; subjects stored as SHA-256 | Burst is refused; throttle is audit-logged |
| Owner isolation | IMPLEMENTED_AND_VERIFIED | Verified live: owner2 → 404 on owner1 package & preview | Cross-owner read returns 404, not 403 |
| Encrypted backup / restore | IMPLEMENTED_AND_VERIFIED | `backup.py` HMAC-derived enc+MAC keys, `verify_backup` | Encrypt→decrypt→integrity round-trip passes |
| State schema migrations | IMPLEMENTED_AND_VERIFIED | v38, 38 migrations, `test_state_migration*` | Migration chain applies from v2 to v38 |
| Postgres + RLS | **IMPLEMENTED_NOT_END_TO_END_VERIFIED** | Gate red at `17163c5` (run `49216789392`) | Gate green on `main` |
| Backup key rotation | NOT_IMPLEMENTED | No revocation path in `backup.py` | Rotate without losing restore |

### B. AI generation engine (feature 004)

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| Provider adapter (mode from instance) | IMPLEMENTED_AND_VERIFIED | `generation/providers.py`; `_LOCAL/_SIMULATED/_EXTERNAL` sets | `generation_mode_for()` never reads provider output |
| **OllamaProvider (real LLM)** | IMPLEMENTED_AND_VERIFIED | `ai_assistant.py:468-596` — real HTTP `POST /api/chat`, real `prompt_eval_count`/`eval_count`, loopback-only, proxy+redirect disabled, 2 MB cap | Reaches a live Ollama; returns non-empty draft with usage |
| **OpenAICompatibleProvider.generate()** | **SIMULATED** | `ai_assistant.py:463-466` — `return StubProvider(...).generate(...)` | Must POST to a real endpoint |
| **HostedProvider.generate()** | **SIMULATED** | `ai_assistant.py:613-616` — same delegation to `StubProvider` | Must reach a real provider |
| Live mode enablement | **BLOCKED** | `__post_init__` raises `"Live AI provider is not enabled"` | An approved enablement path exists |
| Generation plan (structured) | IMPLEMENTED_AND_VERIFIED | `generation/plan.py`, FR-002 strict schema | Plan validated before any source |
| Eight generation routes | IMPLEMENTED_AND_VERIFIED | Probed live: ids → 404 `not_found`; no provider → `409 generation_provider_unavailable` | All eight answer per contract |
| Provider configured on local server | **NOT_IMPLEMENTED** | No `generation_provider` wired in `local_server.py`/`__main__.py` | Server can be pointed at a provider |
| Sandboxed execution (QA) | IMPLEMENTED_AND_VERIFIED | `unshare --user --map-root-user --net --mount --pid --fork`, ro mounts; "5 generated tests passed in 0.551s inside … namespace" | Generated tests execute and are reported truthfully |
| Bounded repair | IMPLEMENTED_AND_VERIFIED | A6 green; `repair.py` 285 lines; repair shares the attempt cap | Attempts bounded; each recorded with a diff |
| Attempt cap atomicity (SQLite) | IMPLEMENTED_AND_VERIFIED | 8/8 `SqliteCapTests` incl. concurrent threads | Cap exact under contention |
| Attempt cap atomicity (Postgres) | **IMPLEMENTED_NOT_END_TO_END_VERIFIED** | `PostgresCapTests` (3) skipped without a DSN; gate red | Cap exact under READ COMMITTED |
| Isolated preview, 300 s | IMPLEMENTED_AND_VERIFIED | Live: real HTML served, host **cannot** reach the port, PID dead after expiry | Expires ≤300 s; dies cleanly |
| One preview per owner | IMPLEMENTED_AND_VERIFIED | Live `PreviewLimit` on second request | Second request refused |
| Restart → fresh session | IMPLEMENTED_AND_VERIFIED | Live: new PID; `live_owners()==()` after shutdown | No session survives restart |
| Artifact versioning / diff | IMPLEMENTED_AND_VERIFIED | `generation/artifacts.py`; hash-based bounded diff (FR-021) | Modified files only, bounded |
| Readiness invariant | IMPLEMENTED_AND_VERIFIED | Live: approval refused **400** with browser QA `not_run`, while `server_passed=True` | Never `ready` without execution |

### C. Product Factory (template engine)

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| 5 product formats (PDF/XLSX/Notion/Python/site) | IMPLEMENTED_AND_VERIFIED | 56-file real ZIP over HTTP; `product_factory.py` 2947 lines | Package downloads and verifies |
| 23-check QA pipeline | IMPLEMENTED_AND_VERIFIED | Live report: 17 passed, 6 `not_run`, 1 n/a, severities | Report persisted with evidence |
| Owner-scoped package download | IMPLEMENTED_AND_VERIFIED | Live HTTP 200, 59,624 bytes; cross-owner 404 | Only owner may download |
| `app_generator` (runnable apps) | IMPLEMENTED_AND_VERIFIED | `app_generator/runtime/entrypoint.py`; used by preview tests | Generated app boots and serves |
| Browser QA (6 checks) | **MANUAL** | `not_run`; needs an owner browser session | Automated path to `ready` |

### D. Business operating system

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| Opportunity discovery (GitHub + RSS) | IMPLEMENTED_AND_VERIFIED | `connectors/sources.py`: real `api.github.com` search, RSS, SSRF guard, canonical dedupe | Real fetch returns deduped opportunities |
| Opportunity scoring | IMPLEMENTED_AND_VERIFIED | `opportunities.py`, `opportunity_intel.py` | Score decomposed into visible factors |
| CRM | IMPLEMENTED_AND_VERIFIED | `crm.py` 1519 lines, 11 classes | Customer CRUD owner-scoped |
| Services & proposals | IMPLEMENTED_AND_VERIFIED | `service_workspace.py` 1545 lines | Proposal lifecycle persisted |
| Projects, tasks, milestones | IMPLEMENTED_AND_VERIFIED | `product_workspace.py`, `task_associations.py` | Task dependencies tracked |
| Finance (invoices, payments, fees) | IMPLEMENTED_AND_VERIFIED | `finance.py` 1907 lines | Invoice ≠ payment ≠ settlement |
| Razorpay/Stripe webhook verification | IMPLEMENTED_AND_VERIFIED | `payment_providers.py`: HMAC-SHA256, Stripe `t=,v1=`, constant-time | Bad signature refused |
| Settlement reconciliation | IMPLEMENTED_AND_VERIFIED | `settlement_reconciliation.py` | Reconciled against provider evidence |
| Live payments | **BLOCKED** by design | `ProviderConfig.__post_init__` raises for `mode='live'` | Requires explicit approval |
| AI workspace tools | **PARTIALLY_IMPLEMENTED** | `ToolRegistry` is a validated preview catalog; execution limited to an isolated dev allow-list | Tools execute through permission boundaries |

### E. Marketplace & distribution

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| Shopify publisher adapter | **IMPLEMENTED_NOT_END_TO_END_VERIFIED** | `marketplace_engine.py:870-874`; needs `AI_EARN_SHOPIFY_SHOP` + token | Authenticated listing against a real dev store |
| Etsy publisher adapter | **IMPLEMENTED_NOT_END_TO_END_VERIFIED** | `:875-880`; needs shop id + api key + oauth | Authenticated listing against a real shop |
| Sales sync / reconciliation | **IMPLEMENTED_NOT_END_TO_END_VERIFIED** | `_resolve_sales_fetcher`, readback verification | Orders reconcile against provider |
| Listing drafts, no external action | IMPLEMENTED_AND_VERIFIED | `create_listing_draft`; FR-023 asserts no route publishes | Draft mode takes no external action |
| Live publishing | **BLOCKED** | Requires configured credentials + explicit approval | Owner-approved publish with real evidence |
| Deployment engine | **MANUAL** | `deployment_engine.py` — export + health check, no hosting integration | Documented as manual only |

### F. Experience & operations

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| Dashboard (static SPA) | IMPLEMENTED_AND_VERIFIED | `dashboard/*.js/html/css` | Renders from real records |
| Browser-driven E2E | PARTIALLY_IMPLEMENTED | 4 `*e2e*` modules drive HTTP, not a real browser engine | A real browser session executes journeys |
| Durable job queue + worker | IMPLEMENTED_AND_VERIFIED | `worker/cloud_worker.py`, `agent/agent_hub.py` | Leases, retries, recovery tested |
| Observability | IMPLEMENTED_AND_VERIFIED | `observability.py` 714 lines | Alerts dispatch |
| Production readiness gate | IMPLEMENTED_AND_VERIFIED | `production_readiness.py` 796 lines | Fails closed when checks missing |

---

## Critical blockers (ordered)

| # | Blocker | Severity | Why it blocks |
|---|---|---|---|
| 1 | PostgreSQL RLS gate red on `main` | **CRITICAL** | `main` is not green; every later claim rests on a red baseline |
| 2 | `OpenAICompatibleProvider.generate()` returns a StubProvider draft | **CRITICAL** | Would fabricate AI output while reporting `provider: openai` |
| 3 | No provider wired into the running server | **HIGH** | The real Ollama path is unreachable from the app |
| 4 | Postgres cap atomicity unproven on merged tree | HIGH | The SQLite proof does not transfer to READ COMMITTED |
| 5 | No automated path to `ready` (browser QA manual) | MEDIUM | A product can never self-certify |
| 6 | Backup key rotation absent | MEDIUM | Compromise recovery is undocumented |

---

## Milestones

| Milestone | Objective | Exit criteria | Depends on |
|---|---|---|---|
| **M1** | CI truth: `main` green, PG guard honest | PG guard green; guard fails only on a real skip | — |
| **M2** | Real OpenAI-compatible generation | `generate()` performs a real HTTP call; tests prove no stub path | M1 |
| **M3** | Wire a provider into the server | `python -m ai_earn serve` can be given Ollama/OpenAI; `/generation` returns a real draft | M2 |
| **M4** | Scenario D: deliberate failure → bounded repair on AI output | A broken generated project is repaired within the cap | M3 |
| **M5** | Postgres cap proof | PG gate proves READ COMMITTED atomicity | M1 |
| **M6** | Marketplace verification | Shopify/Etsy adapters verified against a dev store (needs credentials → owner action) | — |
| **M7** | Browser-driven journeys | At least one real browser session executes A→H scenarios | — |
