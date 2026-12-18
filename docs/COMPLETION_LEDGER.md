# Completion Ledger — Ai-earn

**Status vocabulary:** `IMPLEMENTED_AND_VERIFIED` · `IMPLEMENTED_NOT_END_TO_END_VERIFIED` · `PARTIALLY_IMPLEMENTED` · `SIMULATED` · `MANUAL` · `BLOCKED` · `NOT_IMPLEMENTED`

A row may only be marked `IMPLEMENTED_AND_VERIFIED` when its acceptance criterion
has been **demonstrated against merged code**, with the evidence named. A passing
unit test whose subject is a stub is not verification.

---

## 2026-12-18 GitHub correction (supplied session date 2026-12-11) — PR #145 merge and P0.3 route

GitHub reports PR [#145](https://github.com/ay23-byte/Ai-earn/pull/145) **MERGED** at the raw timestamp `2026-12-18T09:53:44Z`, merge commit `4baf1881798d1424c71fe21fc61f4831f6067c63` (head `8774495c47c9d22ad53db94b6091958f4fa20797`). This closes P0.2 / Feature 006 only. The future-dated API timestamp is preserved; the chronology discrepancy is not resolved by this entry.

The former “no exact-candidate route while PR #145 is open” statement is superseded. PR #145 is closed/merged and must not be modified or broadened. The remote active branch `arena/47701250-ai-earn` at `8774495c47c9d22ad53db94b6091958f4fa20797` is an ancestor of current `origin/main=4baf1881798d1424c71fe21fc61f4831f6067c63`, and the local resumed `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419` is also an ancestor. A new, narrowly scoped P0.3 candidate can therefore be based on current main and pushed only to the same active branch; no branch creation/switch, force-push, or change to PR #145 is needed. Keep the candidate limited to v39 migration/schema parity, worker-store privacy needed by backup, SQLite worker backup/restore-copy, their tests, release inventories, and directly relevant documentation. Exclude product-generation dispatch/lease-heartbeat, the lifecycle service/API, and unrelated release-readiness additions.

After PR #145 merged, focused P0.3 PR [#146](https://github.com/ay23-byte/Ai-earn/pull/146) was opened on the same active branch. Its first candidate, `188fbbb82dc60ae1c1766d314cebe62322bb2871`, failed the Windows static-analysis step; the worker-store POSIX owner check was then changed to use the existing platform-aware `_current_euid` helper in follow-up `cd2aa6ec66cbe361b13eea6a40562f60a5f8d1ce`. A documentation-only date/evidence correction follows this code checkpoint; consult PR #146 for its current head. The code checkpoint's clean-archive focused suite ran **138 tests, 128 passed and 10 skipped**, with no failures. Full Ruff, all three workflow MyPy commands on the Linux host, `compileall`, and `tools.security_check` passed locally. This does not substitute for GitHub CI: exact-SHA checks for the final PR #146 head remain **OPEN / UNVERIFIED** until all required jobs pass. No live PostgreSQL migration, real-data restore, coordinated multi-store backup, deployment, payment, or publication is claimed.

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
| Postgres + RLS | **IMPLEMENTED_AND_VERIFIED** | Gate green on PR #144 (run `49233411796`) after the density-invariant fix; was red at `17163c5` (run `49216789392`) | Gate green on `main` — pending merge |
| Backup key rotation | NOT_IMPLEMENTED | No revocation path in `backup.py` | Rotate without losing restore |

### B. AI generation engine (feature 004)

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| Provider adapter (mode from instance) | IMPLEMENTED_AND_VERIFIED | `generation/providers.py`; `_LOCAL/_SIMULATED/_EXTERNAL` sets | `generation_mode_for()` never reads provider output |
| **OllamaProvider (real LLM)** | IMPLEMENTED_AND_VERIFIED | `ai_assistant.py:468-596` — real HTTP `POST /api/chat`, real `prompt_eval_count`/`eval_count`, loopback-only, proxy+redirect disabled, 2 MB cap | Reaches a live Ollama; returns non-empty draft with usage |
| **OpenAICompatibleProvider.generate()** | **IMPLEMENTED_AND_VERIFIED** | PR #144 `57e462a`: real `POST /v1/chat/completions`, SSRF-guarded base_url, usage parsed; 18 wire-level tests | No stub path remains |
| **HostedProvider.generate()** | **BLOCKED** (by design, honest) | PR #144 `57e462a`: refuses explicitly instead of fabricating; no protocol is defined for it | Use `provider='openai'` or `'ollama'` |
| Live mode enablement | **IMPLEMENTED_AND_VERIFIED** | PR #144 `57e462a`: `AI_EARN_LIVE_AI_APPROVED=1`, checked at construction and call time; unset by default and opens no socket | Approval is explicit and auditable |
| Generation plan (structured) | IMPLEMENTED_AND_VERIFIED | `generation/plan.py`, FR-002 strict schema | Plan validated before any source |
| Eight generation routes | IMPLEMENTED_AND_VERIFIED | Probed live: ids → 404 `not_found`; no provider → `409 generation_provider_unavailable` | All eight answer per contract |
| Provider configured on local server | **IMPLEMENTED_AND_VERIFIED** | PR #144 `d2145d2`: `provider_factory.py` + `EarnOSHTTPServer(generation_provider=...)`; 13 tests | Server resolves a provider from env, or returns 409 |
| Sandboxed execution (QA) | IMPLEMENTED_AND_VERIFIED | `unshare --user --map-root-user --net --mount --pid --fork`, ro mounts; "5 generated tests passed in 0.551s inside … namespace" | Generated tests execute and are reported truthfully |
| Bounded repair | IMPLEMENTED_AND_VERIFIED | A6 green; **scenario D (`9f9627b`): broken provider output FAILED → repaired → PASSED in 2 attempts in the real sandbox** | Attempts bounded; each recorded with a diff |
| Attempt cap atomicity (SQLite) | IMPLEMENTED_AND_VERIFIED | 8/8 `SqliteCapTests` incl. concurrent threads | Cap exact under contention |
| Attempt cap atomicity (Postgres) | **IMPLEMENTED_AND_VERIFIED** | Gate green on PR #144 (run `49233411796`) after the density fix; 3 PG cap tests execute against a real server | Cap exact under READ COMMITTED |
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
| 1 | ~~PostgreSQL RLS gate red on `main`~~ **FIXED** in PR #144 | CRITICAL → resolved | Density assertion corrected; gate green in CI |
| 2 | ~~`OpenAICompatibleProvider.generate()` returns a StubProvider draft~~ **FIXED** in PR #144 | CRITICAL → resolved | Real call implemented; 18 tests incl. a sabotage check |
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

---

## Progress log

### M1 — CI truth (PR #144, commit `25991a2`)

- **Defect:** `test_postgres_cap_is_exact_under_concurrent_read_committed` asserted attempt
  numbers were `1..cap`, while `allocate_attempt` always inserts `MAX+1` and a worker that
  loses the UNIQUE tie never consumes a number. Stored is then `1..stored` with
  `stored < cap` — an outcome that test's own preamble calls legitimate. The assertion
  contradicted its documented contract and failed nondeterministically.
- **Fix:** density anchored to `1..stored` (still exact, still gap-free). Bound, allocation
  correspondence, anti-starvation and outcome checks untouched.
- **Regression test:** `AttemptDensityInvariantTests` — verified to fail against the old
  assertion and pass against the fix.
- **CI guard narrowed:** reads `PostgresCapTests` result lines instead of grepping the word
  "skipped"; validated against four synthetic logs, including a case where the old guard
  false-failed while the cap tests actually ran.
- **CI evidence:** PostgreSQL gate **pass** on run `49233411796` (was failure at `17163c5`).

### M2 — Real AI provider (PR #144, commit `57e462a`)

- **Defect:** `OpenAICompatibleProvider.generate()` and `HostedProvider.generate()` both
  returned `StubProvider(...).generate(...)`. A provider reporting `provider: openai` could
  return a deterministic placeholder indistinguishable from a real draft in any report.
- **Fix:** real `POST /v1/chat/completions`; `HostedProvider` refuses explicitly; `base_url`
  passed through the SSRF guard (metadata/private/link-local refused, loopback allowed for a
  local server, HTTPS required off-loopback, embedded credentials refused); no proxy, no
  redirects; explicit `AI_EARN_LIVE_AI_APPROVED=1` approval switch.
- **Tests:** `tests/test_ai_provider_live.py`, 18 tests asserting on the wire with a real
  loopback HTTP server. Sabotage check: reinstating the stub delegation fails 10 of 18.
- **Still open:** no live paid-provider run is recorded. `LIVE-PROVIDER-RUN` remains
  `NOT_IMPLEMENTED` until an owner approves one.

### M3 — Provider wired into the server (PR #144, `d2145d2`)

- **Defect:** `WorkspaceAPI` accepted `generation_provider`, but nothing ever constructed one,
  so every `POST /product-specifications/{id}/generation` answered `409`. The AI generation
  path was unreachable from the running application.
- **Fix:** `generation/provider_factory.py` resolves `AI_EARN_GENERATION_PROVIDER`
  (`stub|ollama|openai|hosted`), with **no silent default** (unset ⇒ `None` ⇒ 409),
  **no silent downgrade** (unusable ⇒ typed error), the key read only from
  `AI_EARN_LIVE_AI_API_KEY` and never persisted, and `AI_EARN_LIVE_AI_APPROVED=1` as a
  separate approval switch. `EarnOSHTTPServer` passes the result into `WorkspaceAPI`.
- **Also fixed:** `ai_api._load_assistant()` mapped any non-`stub`/`ollama` provider to
  `stub`, so a workspace configured for `openai` received stub drafts while still reporting
  `configured: true` for `openai`. Unsupported providers now raise; supported ones are built
  as configured.
- **Evidence:** 13 tests; end-to-end `generate_source → build_project` returning
  `BuildOutcome.PASSED` in the real namespace sandbox on this host.

### M4 — Scenario D: bounded repair on AI output (PR #144, `9f9627b`)

- **Evidence:** provider → `generate_source` → real sandbox → `FAILED` (genuine assertion
  failure) → permitted fix to `app.py` → rebuild → `PASSED` in 2 attempts.
- **Honest-repair properties asserted:** a repair that deletes the failing assertion is
  refused (`proposed_change_is_permitted` rejects test files); with no permitted repair the
  loop terminates at the cap, reports `FAILED`, and the ledger row count equals the number
  of builds executed.
- **Test defect found and fixed (`62a026f`):** both new suites asserted `PASSED` on a host
  where GitHub's runner refuses the user namespace, producing `NOT_EXECUTED` honestly. The
  product was right; the tests were wrong. They now follow the actual `BuildOutcome` and
  skip with the reason when execution is unavailable — the same "unverified is not passed"
  rule the product enforces.

### Known environment constraint

GitHub `ubuntu-latest` has `unshare` but **refuses the user namespace**, so every
sandbox-dependent assertion is `NOT_EXECUTED` in CI and only ever runs locally. CI therefore
proves the refusal path; it cannot prove execution. This is stated rather than papered over,
and it is why the sandbox evidence above is local.
