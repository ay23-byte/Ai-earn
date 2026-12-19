# Post-Merge Acceptance and Product Readiness Audit — Feature 004

> **Chronology note:** This artifact is dated 2026-12-14, later than the supplied 2026-12-11 session date. Retain its timestamp and findings as a historical repository record only; it is not current branch, CI, or release evidence. Current status is in [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md).

**Audit date:** 2026-12-14
**Repository:** https://github.com/ay23-byte/Ai-earn
**Audited commit:** `17163c5a737122764967e16ffc7684bde0467fa7` (merge of PR #143)
**Branch state:** working tree byte-identical to `main` (tree `ef111af`), clean
**Nature of this milestone:** audit and validation only. Nothing was deployed, published, merged, or activated.

---

## 1. Phase 1 — Main verification

### Merge state — confirmed

| PR | State | Merged at | Merge commit | Head branch |
|---|---|---|---|---|
| #142 | MERGED | 2026-12-13T15:01:06Z | `403a4f8` | `arena/47701250-ai-earn` |
| #143 | MERGED | 2026-12-14T05:05:12Z | `17163c5` | `feature/004-product-creation-engine-pr-b` |

`17163c5` is the tip of `origin/main` and is the commit named in the audit request. The working tree's tree object equals `main`'s, so everything below was measured against merged code, not a branch snapshot.

### Post-merge CI — **one failure**

Run `49216789392` (head `17163c5`), completed 2026-12-14T05:16:19Z:

| Job | Result |
|---|---|
| Python 3.11 on ubuntu-latest | **success** |
| Python 3.13 on ubuntu-latest | **success** |
| Python 3.11 on windows-latest | **success** |
| Python 3.13 on windows-latest | **success** |
| Cloud API, S3 & Worker gate | **success** |
| **PostgreSQL 16 integration & RLS gate** | **FAILURE** |

**This is reported before proceeding, as instructed.** Details:

- The **PostgreSQL suite itself passed** (step 6, "Provision non-owner NOBYPASSRLS role and run Postgres integration suite" → success).
- The failure is step 7, "Prove the generation cap tests ran against PostgreSQL" — a guard whose stated purpose is to catch a *skipped* cap test. It exited 1.
- **The same code passed this exact gate at `50324cd`** (PR #143 pre-merge, run `49154113210`), and the previous **11 consecutive runs** on `main` all passed it. This is the first failure in the gate's history, on an unchanged workflow.
- Diagnosis is constrained: GitHub Actions logs redirect to Azure blob storage and are **unreachable from this environment** (`EOF`), and the only check-run annotation is generic (`Process completed with exit code 1.`). No PostgreSQL server or `psycopg` driver exists locally, so the guard cannot be reproduced here.
- The most likely cause is the guard's `grep -qi "skipped" /tmp/cap.log`. If the cap tests emitted any skip line — e.g. an `unittest` skip inside the 4-suite invocation, a transient server/connection state, or a docstring line containing the word — the grep fires regardless of whether the *cap assertions* ran. That is a **guard too broad to distinguish "cap test skipped" from "something benign said 'skipped'"**, and it is a real test-infrastructure defect worth fixing whether or not it is this run's trigger.

**Conclusion:** the product code is not implicated; a CI guard failed once, on unchanged code, after passing 11 times and passing again 30 minutes earlier. It should be treated as **CRITICAL-severity CI flakiness** (it blocks a green main) but **not** as evidence that feature 004 is broken.

---

## 2. Phase 2 — Feature 004 acceptance (A1–A9)

### 2.1 The project's own acceptance runner

```
$ python3 -m ai_earn.generation.accept
 A1  passed   Authoring
 A2  passed   Execution truth
 A3  passed   Durable acceptance
 A4  passed   Idempotency
 A5  passed   Cancellation
 A6  passed   Bounded repair
 A7  passed   Inspection and isolation
 A8  passed   Preview
 A9  passed   No regression
passed=9   ALL GREEN   (exit 0)
```

The runner is honest by design: it exits non-zero if any scenario is skipped, because "I could not check A8" is not "everything is fine."

### 2.2 Independent end-to-end run (not isolated unit tests)

As instructed, I did not rely on that alone. I wrote `tools/audit_e2e_demo.py`, which boots the **real** `EarnOSHTTPServer` on a loopback port and drives the whole chain over **real HTTP sockets** with real SQLite migrations and the real generation engine.

```
[PASS] 0. owner-scoped product            HTTP 201
[PASS] 1. idea -> specification           HTTP 201   approval=pending verification=draft_unverified
[PASS] 2. owner confirmation              HTTP 200
[PASS] 2b. fit gate                       10 disclosed gaps acknowledged
[PASS] 3. factory job created             HTTP 201
[PASS] 4. build+execute+test              HTTP 200 in 0.89s
       job_status=completed  qa_status=pending_browser  server_passed=True
[PASS] 5. artifact package download       HTTP 200, 59,624 bytes (real ZIP, 56 files)
[PASS] 6. owner isolation                 owner2 -> HTTP 404
[PASS] 7. package verification            HTTP 200 (56 files, no problems)
[INFO] 8. owner approval gate             HTTP 400 — correctly REFUSED
[PASS] 9. preview state                   HTTP 200, status=completed
[PASS] 9b/9c. preview idempotent & owner-scoped
16 steps ok, 0 failed
```

The approval gate is the most important line. It refused with:

> "Product QA evidence, acceptance results, package revision, and required browser or owner-review gates must all pass for this exact approved specification."

Browser QA had not run, so **the job could not become `ready`**. That is the readiness invariant working, verified over HTTP rather than asserted in a unit test.

### 2.3 Criterion-by-criterion

| Requirement | Verdict | Evidence |
|---|---|---|
| Generation jobs persist correctly | **VERIFIED** | Job row survives run; `qa_report` persisted with 23 checks; history endpoint returns `items` |
| Attempt limits are atomic | **VERIFIED (SQLite)** / **BLOCKED (PostgreSQL)** | 8/8 cap tests pass incl. `test_concurrent_threads_cannot_exceed_the_cap`; PG concurrency test exists but PG gate is red |
| Cancellation works | **VERIFIED** | `test_cancel_from_queued_is_terminal`, `test_cancel_from_generating_is_cancelling`; route 8 answers 404 for unknown ids |
| Idempotency works | **VERIFIED** | `test_replay_yields_exactly_one_generation_and_one_job`; operation-key replay is documented and tested |
| Only verified execution produces `ready` | **VERIFIED** | Live approval refused 400 with browser QA `not_run`; `server_passed=True` but status stayed `pending_browser` |
| Artifacts/revisions owner-scoped | **VERIFIED** | owner2 → 404 on owner1's package; same for preview |
| All eight API routes work | **VERIFIED** | Probed each over HTTP; unknown ids → `404 not_found`; no provider → `409 generation_provider_unavailable` |
| Preview isolated, expires ≤300 s | **VERIFIED LIVE** | `PREVIEW_LIFETIME_SECONDS=300`; boots in 0.21 s; served real HTML; host **could not** reach the sandbox port |
| One live preview per owner | **VERIFIED LIVE** | Second request → `PreviewLimit: This owner already has a live preview.` |
| Restart creates a fresh session | **VERIFIED LIVE** | After expiry, new session has a new PID; `live_owners()==()` after shutdown |
| Processes terminated, resources cleaned | **VERIFIED LIVE** | PID dead after expiry; supervisor is deliberately non-persistent |
| Failures reported honestly | **VERIFIED** | `unverified` → `not_executed`; preview unavailable names its reason instead of faking a URL |

**Preview depth (live, not simulated).** Sandbox runs under `unshare --user --map-root-user --net --mount --pid --fork`, binds an ephemeral loopback port inside its own network namespace, and relays through the filesystem. `urllib` from the host to that port raised `URLError` — the isolation claim held under direct attack, not just inspection.

### 2.4 QA report observed on a real build (23 checks)

```
approved_revision_binding  passed (critical)   generated_unit_tests   passed (high)
source_compile             passed (high)       backend_api            passed
saas_authentication        passed (critical)   database_migrations    passed
accessibility_semantics    passed              responsive_layout      passed (high)
broken_links               passed              performance_budget     passed
dependency_vulnerability   passed              secret_scan            passed (critical)
placeholder_scan           passed (high)       archive_integrity      passed (critical)
manifest_checksums         passed (critical)   format_validation      passed (high)
browser_* (6 checks)       NOT_RUN             human_review_plan      not_applicable
```

`generated_unit_tests` evidence, quoted verbatim:

> "5 generated tests passed in 0.551s inside a Linux user, PID, mount, and network namespace with read-only project/system/interpreter mounts."

This is a genuine sandboxed execution, not a claim.

---

## 3. Phase 3 — Product Factory capability audit

The central finding of this audit, and the one to read first:

> **There are two entirely separate generation systems in this repository, and only one of them is AI.**

- **`ai_earn/product_factory.py`** — deterministic **template** generation, fully working. Produces real PDF/eBook, XLSX, Notion, Python tool, and website deliverables. This is what the end-to-end run above exercised and what produced the 56-file package.
- **`ai_earn/generation/`** — the **AI** generation surface (eight routes, preview, sandbox QA). feature-complete, but it **cannot currently author anything**, because live AI is hard-blocked at provider construction.

Verbatim from `ai_earn/ai_assistant.py` during `AIProviderConfig.__post_init__`:

```python
if self.mode == "live":
    raise AssistantError("Live AI provider is not enabled; sandbox only until explicit approval.")
```

And the sandbox-mode OpenAI-compatible provider reports `is_available() == False`, so `generate()` raises rather than returning a draft. There is **no code path in this repository that produces AI-authored source for a real user requirement.**

### Capability matrix

| Capability | Classification | Evidence |
|---|---|---|
| Auth, sessions, CSRF, rate limiting | **IMPLEMENTED AND VERIFIED** | PBKDF2-SHA256 600k iterations, 16-byte salt; per-subject + global attempt caps; login demonstrated over HTTP |
| Owner isolation (products, jobs, artifacts, previews) | **IMPLEMENTED AND VERIFIED** | owner2 → 404 on owner1's package and preview, over real HTTP |
| Idea → specification drafting | **IMPLEMENTED AND VERIFIED** | 10 disclosed fit gaps; `verification=draft_unverified` |
| Owner confirmation / approval gate | **IMPLEMENTED AND VERIFIED** | Approval 200; generation then refused 400 until browser/owner gates pass |
| Template product generation (5 formats) | **IMPLEMENTED AND VERIFIED** | 56-file real ZIP over HTTP; all 5 formats covered by the factory suite |
| Build → execute → test in namespace sandbox | **IMPLEMENTED AND VERIFIED** | 5 generated tests executed under `unshare` with read-only mounts |
| QA pipeline (23 checks, severities) | **IMPLEMENTED AND VERIFIED** | Full report above; `server_passed=True`, status `pending_browser` |
| Bounded repair | **IMPLEMENTED AND VERIFIED** | A6 passes; repair budget shares the attempt cap |
| Attempt limits (atomic) | **IMPLEMENTED AND VERIFIED (SQLite)** | 8/8 cap tests; concurrent-thread test passes |
| Attempt limits (PostgreSQL READ COMMITTED) | **IMPLEMENTED BUT NOT END-TO-END VERIFIED** | PG gate red on this run; cannot confirm on this host |
| Eight generation API routes | **IMPLEMENTED AND VERIFIED** | Probed individually over HTTP |
| Isolated preview, 300 s, one per owner | **IMPLEMENTED AND VERIFIED** | Live: real HTML, host cannot reach port, PID dies, fresh session after restart |
| Artifact storage / integrity | **IMPLEMENTED AND VERIFIED** | Manifest checksums, ZIP reopen, disk-hash verification |
| **Actual AI provider integration** | **BLOCKED** | `mode='live'` raises at construction; no live run recorded anywhere |
| **AI-generated source for real requirements** | **BLOCKED** | `generate_source()` cannot succeed: stub is refused by design, live is disabled |
| Website / SaaS generation (AI-authored) | **BLOCKED** | Only the template generator produces websites |
| Website / SaaS generation (templated) | **IMPLEMENTED AND VERIFIED** | `website_asset` produced 56 files incl. HTML/CSS/JS |
| Automated repair effectiveness (AI) | **BLOCKED** | Repair of *template* output verified; repair of AI output cannot be exercised |
| Automated repair effectiveness (template) | **IMPLEMENTED AND VERIFIED** | A6 green |
| Browser QA (6 checks) | **MANUAL** | `not_run`; requires an owner-supplied browser session |
| Owner approval & release workflow | **IMPLEMENTED AND VERIFIED** | Refuses 400 without browser evidence — the gate that makes `ready` meaningful |
| Marketplace publishing | **NOT IMPLEMENTED** | Matrix row `MARKETPLACE-PUBLISH`; `approve_and_publish` exists but no live publisher |
| Customer & order lifecycle | **PREVIEW ONLY** | `order_drafts.py`; no real customer records |
| Payment & settlement | **SIMULATED** | `payment_providers.py`: `mode='live'` raises `ProviderError`; sandbox-only, no card storage, no money |
| Backup / recovery | **IMPLEMENTED AND VERIFIED** | Encrypted backup (HMAC-derived encrypt+MAC keys), `verify_backup`, integrity round-trip |
| Marketplace listing drafts | **IMPLEMENTED BUT NOT END-TO-END VERIFIED** | Draft creation only; no readback from a real channel |
| M2 unified lifecycle (M0–M5) | **NOT IMPLEMENTED** | Matrix row `M2-LIFECYCLE` |

### The distinction that must not be blurred

**A green simulated build is not a real AI-generated product.** In this audit the pipeline was green end to end, and the 56 files were real, valid, and correctly QA'd — but they came from a **deterministic template**, not from a model reasoning about the owner's idea. The `mode` field says so (`simulated`), and the code refuses to let a stub pretend otherwise. Anyone reading "QA passed" as "the AI wrote a working app" would be misled, and the codebase is deliberately built to prevent that reading.

---

## 4. Phase 4 — Security and operational audit

| Area | Finding |
|---|---|
| Authentication | PBKDF2-SHA256, 600,000 iterations, 16-byte random salt per account, constant-time comparison, tokens stored only as SHA-256 digests |
| Brute-force resistance | Per-subject **and** global caps inside a sliding window; subjects stored as digests, never usernames or passwords; throttling is audit-logged |
| CSRF / origin | Mutations require a matching `X-CSRF-Token` + cookie **and** an `Origin` matching `Host`; verified live (a request without it got `403 origin_rejected`) |
| Owner isolation | Enforced at the query boundary and verified by direct cross-owner attempts (404, not 403 — it does not leak existence) |
| Sandbox boundaries | `unshare --user --map-root-user --net --mount --pid --fork`; project, system and interpreter mounts read-only; fresh netns loopback brought up explicitly; host cannot reach sandbox ports (verified) |
| Resource limits | `RLIMIT_CPU/FSIZE/NOFILE/CORE/NPROC`; `NPROC` now budgeted against ambient task load instead of pinned to 64 (the PR #143 fix) |
| Secret handling | 15,000-byte bounded reports; secret patterns scanned in QA (`secret_scan` critical); `security_check` clean; no `.env`; no private keys; no `0.0.0.0` DB binding |
| Encryption at rest | Backups use HMAC-derived separate encryption and MAC keys with per-backup salt/nonce |
| Audit logging | Auth events, throttling, repairs, publishes, payments each audited with owner scope |
| Backup / recovery | Create, verify, metadata, encrypted round-trip; `state_recovery_comparison.py` for parity checks |
| Failure recovery | Preview supervisor treats a killed process as a retired session (`reason="died"`) rather than relaying to a dead PID; `unverified` QA maps to `not_executed`, never optimistic |
| Security tooling | `security_check` pass; `security_verification` **ok=True, 12/12, `live_blocked=True`** |

**No activation performed.** No payments enabled, nothing published externally, nothing deployed, no paid infrastructure provisioned, no real customer data touched. Every live path in the codebase remains gated behind an explicit-approval check that raises.

### Security findings (no critical, no high)

- **MEDIUM** — No secret-rotation or key-revocation path is exercised for the backup master key; compromise recovery is documentation-only.
- **MEDIUM** — Rate limiting is SQLite-backed and local; the cloud/Postgres path inherits it but distributed enforcement across worker replicas was not verified.
- **LOW** — `browser_*` QA checks are `not_run`, so `ready` depends on a manual owner step; correct by design, but it means no automated path to `ready` exists.

---

## 5. Phase 5 — Findings by severity

### CRITICAL

1. **PostgreSQL RLS gate is red on merged `main`.** `main` is not green. The suite passed; the anti-skip guard failed. Either a skip line appeared in a log that should not contain one, or the guard is over-broad. **This must be resolved before anything else is built on this merge.** (Test infrastructure; product code not implicated — same code passed the gate 30 minutes earlier and 11 times before.)

### HIGH

2. **No AI-generated product is possible in the current build.** Live providers raise at construction; the sandbox provider is unavailable; the stub is refused by design. Every "generated product" in this audit came from deterministic templates. Feature 004's AI surface is **structurally complete but functionally inert**.

### MEDIUM

3. **PostgreSQL concurrency invariant unverified on the merged tree**, because the gate that proves it is red. The SQLite proof remains valid; the READ COMMITTED proof does not.
4. Backup key rotation/revocation unexercised (see §4).
5. Distributed enforcement of rate limits across replicas unverified.
6. **The acceptance suite's own boundary:** A1–A9 pass by driving `dispatch` in-process. The isolated-unit-test concern you raised is legitimate — my independent HTTP run is what closes it, and it should become a permanent CI artifact rather than a one-off.

### LOW

7. `ai_earn/generation/routes.py` is missing its `# -- 4.` section marker (route 4 is implemented and works; the comment is absent). Cosmetic, but it breaks the eight-route documentation symmetry.
8. Windows CI jobs take ~92–217 minutes, slowing feedback substantially.
9. My audit tool `tools/audit_e2e_demo.py` is untracked and intentionally uncommitted (see §7).

---

## 6. Honest completion estimates

Judged against the full product vision, not against M1 scope.

| Dimension | Estimate | Reasoning |
|---|---|---|
| Feature 004 code, as specified for M1 | **~95%** | Every documented route, invariant and gate exists and was verified working; the 5% is the PG gate and unproven concurrency on the merged tree |
| Product Factory as a deliverable | **~85%** | Template generation is genuinely complete and QA'd; browser QA manual; marketplace publish absent |
| **AI generation of real products** | **~15%** | The scaffolding is excellent and the honesty discipline is real, but **no model has ever authored a product here**. Live is a hard block, not a config flag |
| End-to-end commercial product (idea → paid sale) | **~10%** | No live payments, no publishing, no order lifecycle, no settlement |
| Test and evidence discipline | **~90%** | Unusually strong: 1,666 tests, A1–A9, 23 QA checks, honest skip semantics. Weakened by one flaky guard and the Windows slowness |

**Overall: this is a well-engineered, honestly-reported M1 foundation with a deliberately disabled AI core.** Calling it "an AI product factory" today would overstate it. Calling it "a verified template factory with a complete, audited AI surface awaiting activation" would be accurate.

---

## 7. Exact next development milestone

**Milestone: M1.5 — Activate and verify one real AI authoring path, and make `main` green.**

Ordered, smallest-first:

1. **Fix the PostgreSQL guard (blocking).** Narrow the skip detection so it fails only on a genuine skip of the cap test — parse `unittest` output structurally (or assert `testsRun >= expected`) instead of `grep -qi "skipped"`. Re-run to confirm `main` is green. Without this, every later claim rests on a red baseline.
2. **Provide a real provider enablement path** behind an explicit, auditable approval — the current `raise` in `AIProviderConfig.__post_init__` is correct as a default, but there is no approved route through it, so `external` mode can never be exercised.
3. **Record one live external generation** against a real requirement and persist the artifact, with `verified=false` until QA passes. This is the single row the matrix leaves `NOT_IMPLEMENTED` (`LIVE-PROVIDER-RUN`) and the only honest way to move AI generation off BLOCKED.
4. **Exercise bounded repair on AI-authored output**, not just template output — repair is the one capability whose value cannot be demonstrated on deterministic source.
5. **Promote the end-to-end HTTP demonstration into CI** as a permanent artifact (the `docs/` or `tools/` equivalent of §2.2), so "integrated, not isolated" is proven on every run rather than at audit time.

Explicitly **not** next: marketplace publishing, payments, deploy. All three remain gated behind signed production readiness, and nothing in this audit justifies opening them.

---

## 8. Audit boundary statement

- No feature PR was created.
- Nothing was merged, deployed, published, or activated.
- No paid infrastructure was provisioned; no real customer data was used.
- `main` is at `17163c5`; the working tree matches it exactly.
- One untracked file was added for measurement only: `tools/audit_e2e_demo.py`. It is **not** committed and can be deleted or adopted on your instruction.

**Stopping here and awaiting approval.**
