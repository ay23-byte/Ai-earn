# Testing history and current validation

> Dated audit and release-checkpoint results below are historical evidence, not a description of current behavior or the current test total. The active branch is `arena/d598fc26-ai-earn`, based on `ca174c122a1c667c9643f7da355055be9856d386`. Current candidate verification is recorded first; older Prompt 7 snapshots are retained as history and are not current test evidence.

## Current candidate validation — 2026-12-10 (working tree, before PR)

- **Acceptance rubric:** The user supplied the authoritative 16-point list. Each item is mapped to code/test evidence and limitations in `docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md`; the repository's 30-check A–F matrix is supplementary context.
- **Focused tests:** 128 tests run; **127 passed, 0 failed, 1 skipped** (the real-PostgreSQL DSN test). Coverage includes app generation, Product Factory/specifications, marketplace/storage/deployment, AI execution/API, CloudWorker/Cloud API, E2E/schema parity, workspace business API, and Phase 5 rehearsal. The new model-draft/edit and worker-restart retry tests passed.
- **Full suite:** `.venv/bin/python -m unittest discover -s tests -v` — **1,345 run; 1,322 passed, 0 failed, 23 skipped**. Seventeen skips require Windows ACL APIs and six require disposable PostgreSQL DSNs. Pinned optional cloud dependencies were installed in `.venv`, so local Cloud API and fake-S3 tests ran.
- **Static checks:** `python -m compileall -q ai_earn tests tools`, `node --check ai_earn/app_generator/assets/app.js`, `node --check dashboard/app.js`, and `git diff --check` passed.
- **Release/security gates:** `tools.phase5_release_gate --json` passed (76/76 artifacts; schema v36; 86 state tables, 84 RLS tables); `tools.security_verification --json` passed 12/12 checks. External pentest remains false.
- **Launch/deploy gates:** `tools.launch_readiness --skip-load-benchmark --json` returned `ok: true` but `ready_for_public_launch: false` with seven human/external blockers; the load benchmark was skipped. Strict `tools.production_deploy_gate --check-env --json` correctly exited nonzero because `infra_provisioned` and `env_ready` are false. No deployment was attempted.
- **Scope limits:** No browser-driven visual/accessibility review, real PostgreSQL/Windows API run, external pentest, load benchmark, live marketplace/provider operation, or remote deployment was performed. No production-readiness claim is made.

## Prompt 7 release-snapshot validation — 2026-12-10 (historical; before candidate follow-up)

- **Behavior boundary:** Generic business approvals remain consent-only. Chat does not invoke tools. The v35 ledger covers fixed authenticated development-tool dispatch; schema v36 adds exact-package-bound marketplace approvals and owner-scoped deployment/rollback history. Website distribution remains a manual handoff; no remote deployment is implemented or claimed.
- **Deployment and legacy migration:** `python -m unittest tests.test_deployment_engine -v` ran **6 tests — OK**, including v35→v36 migration with an unbound legacy marketplace approval marker, approval binding/replay, manual export, tampered-ZIP rejection, export redaction, v36 recovery comparison, and verified-backup account deletion. `python -m unittest tests.test_pr4_marketplace -v` ran **7 tests — OK**; its harness reported no configured providers and made no provider call or live write.
- **Frontend and syntax:** `python -m unittest tests.test_frontend_spa -v` ran **29 tests — OK** (static structure/behavior checks; not browser interaction). `node --check dashboard/app.js` and targeted `py_compile` checks passed.
- **Related regressions:** AI execution/API ran **21 tests — OK**; state recovery comparison plus product specifications ran **41 — OK**; CRM/product/service ran **35 — OK**; opportunity/finance ran **7 — OK**; Phase 5 completion plus PostgreSQL adapter/schema tests ran **26 — OK, 3 real-PostgreSQL tests skipped** (no disposable DSN).
- **Release gate and bundle:** Phase 5 closure, release-bundle, and v36 schema-parity tests ran **10 — OK, 1 cloud E2E test skipped** because `fastapi/httpx` are not installed. The gate reported **76 required artifacts, none missing**, schema v36, 86 state tables, 84 tenant/RLS tables, clean secret scan, and live payments blocked. Release-bundle round-trip and tamper checks passed.
- **Not run:** Full unittest discovery, browser-level SPA interaction, real PostgreSQL/cloud integration, Windows acceptance, or any external-provider/deployment test. These targeted checks are not a full suite or production/security sign-off.
- **Scope limits:** No hosting provider call, infrastructure provisioning, website deployment, marketplace live write, customer communication, bank settlement, external penetration test, or production-readiness claim was performed.

## Historical baseline audit (2026-10-30)

The working tree was initially clean at `16bd10f091398cb191d455e1349164c731bbf713`.

| Check | Command or method | Observed result | Meaning |
|---|---|---|---|
| Inventory | `git ls-files -s`; `find . -type f ! -path './.git/*'` | Only `README.md` before audit | No project test/build entrypoints |
| History | `git log --all --stat --oneline` | One initial commit with README | Local reachable history only |
| Generic test discovery | `python3 -m unittest discover -v` | Exit 0; **Ran 0 tests** | Not an application test pass |
| Manifest and configuration inventory | Python `pathlib` check for common manifests, lockfiles, Docker, test config and `.env.example` | All checked paths absent | No project install, lint, typecheck, dependency audit or build command available |
| Limited secret pattern scan | Python `re` scan of tracked file content in every locally reachable commit | One commit scanned; no matches for selected key/token/credential-assignment patterns | Narrow heuristic, not a complete scan or guarantee |
| Tool availability | Version checks and `command -v` | Python 3.11.2, Node 22.22.3, npm 10.9.8; Docker and gitleaks/trufflehog/detect-secrets unavailable | Environment availability only |
| Audit document structure | One-off Python `pathlib`/`re` validation of the six documents | 17 phases and 33 unique requirement IDs found; relative links and trailing whitespace passed | Documentation structure only, not product functionality or security |
| Tracked changes whitespace | `git diff --check` | Exit 0, no output | Does not inspect untracked audit documents; those were checked separately |
| Untracked diff check attempt | `git diff --no-index --check /dev/null docs/ARCHITECTURE.md` (inside a `set -e` loop) | Exit 1, no output; the loop stopped on the first file | No-index reports a difference from `/dev/null`; this attempt is not counted as a pass. Python checked all audit files separately. |

No app exists to start or exercise end to end. No authentication, authorization, migrations, financial behavior, integrations, Windows installation, security posture, performance, or recovery has been tested. A dependency audit is not applicable until dependencies exist; no claim of zero vulnerabilities is made. No external services, credentials or live payments were used.

## Subsequent verification

As code is introduced, replace absence with exact reproducible install, test, lint, typecheck, build and restore commands and record observed results. Include negative authorization and cross-account tests before treating protected features as usable. Record failures and limitations rather than treating a zero-test run as a pass.

## Phase 1 foundation

The Phase 0 results above are historical and describe the initial commit, not the current foundation. Current verification results and exact commands are recorded in the Phase 1 section of [PHASE_STATUS.md](PHASE_STATUS.md). The automated suite uses Python's standard `unittest` and runs with `python -m unittest discover -v`; it covers configuration defaults and rejection, structured log allowlisting/filtering, omission of supplied secrets, error envelopes, failure paths and a clean-copy CLI invocation. It does not test authentication, authorization, a database, a network server, payments or external services because none exist. Passing these tests is not a security audit.

`python -m compileall -q ai_earn tests` checks Python syntax but is not a production build, static type check or lint. No project lint, static type checker or third-party dependency audit is currently configured. Windows execution and external integrations remain unverified.

## Phase 3 initial state-storage checks

Earlier Windows-pending statements below describe their checkpoints; see the later user-reported Windows run and new creation-event results for current evidence.

On Linux, `python3 -m unittest discover` ran **114 tests: 97 passed and 17 Windows-only skipped**. The 22 new `tests/test_state_storage.py` tests cover disposable new-file confirmation, existing files and sidecars, missing/empty/foreign/auth databases, schema and migration-history refusal, rollback and restart, concurrent transactions, unsafe POSIX paths, backup/restore to new files, failed copies, corruption, deletion races and special URI paths. `python3 -m compileall -q ai_earn tests tools`, `git diff --check`, local Markdown links and whitespace checks including new files passed. These are not a security audit, real-data recovery, or verification of Phase 3 business requirements. The user later reported the corrected state-storage tests passing on Windows; see the follow-up below. To rerun, use `.\.venv\Scripts\python.exe -m unittest tests.test_state_storage -v` and then `.\.venv\Scripts\python.exe -m unittest discover -v`; only disposable temporary databases are used. Do not paste secrets into results.

### Phase 3 explicit migration increment

Linux `python3 -m unittest tests.test_state_migration -v` passed 14 disposable-database tests, and `python3 -m unittest discover` ran **130 tests: 113 passed, 17 Windows-only skipped**. Tests cover explicit confirmation, backup overwrite refusal, unknown versions, rollback and preserved backup on injected failures, corrupt backup verification, v1/v2 reopen and copy restore, WAL mode, competing writer serialization, and constraints. A child exits during uncommitted migration DDL; the test restores the checked pre-migration backup to a new file, not a real-data disaster recovery or guaranteed automatic repair of the original. The test-first run failed because the new migration method was absent; subsequent tests passed. Compilation, whitespace and local Markdown links passed. The user later reported these migration tests passing on Windows. To rerun, use `.\.venv\Scripts\python.exe -m unittest tests.test_state_migration -v` followed by `.\.venv\Scripts\python.exe -m unittest discover -v`. Preserve all existing databases and do not use real data.

### Phase 3 session-bound unit of work

Linux `python3 -m unittest tests.test_state_authorization -v` passed 12 tests; `python3 -m unittest discover` ran **142 tests: 125 passed, 17 Windows-only skipped**. Tests use disposable databases and reduced password-derivation cost in test setup only. They cover derived session identity, invalid/revoked/expired sessions, post-lock and pre-commit expiry, recovery/logout interactions, rollback, same-file and POSIX hard-link rejection, missing auth storage, version refusal, and ambiguity if the auth transaction fails after state commit. The test-first run failed because the new module did not exist; subsequent tests passed. `python3 -m compileall -q ai_earn tests tools` and `git diff --check` passed. No domain ownership or full business audit/idempotency is implemented by this unit of work. The user later reported these tests passing on Windows. To rerun, use `.\.venv\Scripts\python.exe -m unittest tests.test_state_authorization tests.test_state_migration -v`, then the full suite; do not use real data.

### Phase 3 opportunity draft increment

On Linux, `python3 -m unittest tests.test_opportunity_drafts -v` passed 15 tests; `python3 -m unittest discover` ran **157 tests: 140 passed, 17 Windows-only skipped**. Disposable tests cover explicit migration and rollback, session/ownership denial, draft-to-archived transitions, input and SQL constraints, same-key retries and conflicting reuse, concurrent duplicates, audit/mutation rollback, ambiguous auth-exit retry, and v3 backup/reopen. The test-first run failed because the service did not exist; subsequent tests passed. Compilation and `git diff --check` passed. Auth password iterations are reduced only in the test setup. This is not a security audit, verification of real opportunity claims, or full Phase 3 completion. The user later reported these suites passing on Windows. To rerun, use `.\.venv\Scripts\python.exe -m unittest tests.test_opportunity_drafts tests.test_state_authorization tests.test_state_migration -v`, then the full suite. Do not use real data.

### Phase 3 task plans and v4 migration

On Linux, `python3 -m unittest tests.test_task_plans -v` passed **18 tests**; `python3 -m unittest discover` ran **175 tests: 158 passed and 17 Windows-only skipped**. Disposable tests cover owner isolation, denied/expired sessions, planned-to-cancelled and illegal states, same-key and concurrent retries, key collisions across record types, audit and operation rollback, an ambiguous auth exit, v3 opportunity preservation, migration failure, non-overwriting backup, WAL mode, schema tampering and restoration of the v3 backup after an injected child-process crash. The test-first run failed because the new module was absent; subsequent runs passed. Compilation, `git diff --check`, local Markdown links and whitespace checks passed. These do not test a task queue, execution, completion, real-data recovery or an independent security audit. The v4 increment was not verified on Windows at that checkpoint; see the later user-reported run. Once available in a Windows checkout, run `.\.venv\Scripts\python.exe -m unittest tests.test_task_plans -v` and then `.\.venv\Scripts\python.exe -m unittest discover -v` using disposable data only.

### Phase 3 order drafts and v5 migration

On Linux, `python3 -m unittest tests.test_order_drafts -v` passed **18 tests**; `python3 -m unittest discover` ran **193 tests: 176 passed and 17 Windows-only skipped**. Tests use disposable databases and cover strict integer INR paise bounds, owner and session denial, valid and invalid transitions, shared key conflicts, concurrent create and cancel retries, atomic rollback, ambiguous auth-exit retry, preservation of v4 records and retry keys, backup integrity failure, non-overwrite, WAL, schema tampering and recovery from a v4 backup after an injected child-process migration crash. The test-first run failed because the module did not yet exist; subsequent runs passed. Compilation, `git diff --check`, and source/document whitespace and local Markdown link checks passed. These tests do not establish financial verification, real-data recovery or independent security review. Windows verification for v4 and v5 was pending at that checkpoint; see the later user-reported run. Once these changes are available in the Windows checkout, run `.\.venv\Scripts\python.exe -m unittest tests.test_task_plans tests.test_order_drafts -v` and then `.\.venv\Scripts\python.exe -m unittest discover -v`. Use disposable data only.

### Phase 3 invoice drafts and v6 migration

At the earlier v6 checkpoint on Linux, `python3 -m unittest tests.test_invoice_drafts -v` passed **16 tests** and full discovery ran **209 tests: 192 passed, 17 Windows-only skipped**. Disposable tests cover owned-parent and draft isolation, snapshots and parent cancellation, illegal states, conflicting keys, concurrent retries and parent cancellation, expiry and injected rollback, ambiguous auth exit, previous service compatibility, non-overwriting backup, failed integrity check, WAL committed frames, schema tampering and restoring a v5 backup after an injected migration crash. Compilation, `git diff --check`, source/document whitespace and local Markdown link checks passed. V6 has not been run on Windows; these are not real invoices, real-data recovery or an independent audit. Once available in a Windows checkout, use `.\.venv\Scripts\python.exe -m unittest tests.test_invoice_drafts -v` and `.\.venv\Scripts\python.exe -m unittest discover -v` with disposable data only.

### Phase 3 integrity and audit-read follow-up

Linux `python3 -m unittest tests.test_state_audit tests.test_invoice_drafts -v` passed **25 tests**; full discovery ran **218 tests: 201 passed and 17 Windows-only skipped**. New disposable tests cover composite parent/owner foreign keys, tampered indexes, invalid source and copy foreign keys despite passing SQLite `quick_check`, owner-filtered audit pagination, denial, bounded inputs, read-only behavior and backup/reopen. This is not proof of tamper resistance, real-data recovery, payment correctness or production readiness. The user has not run v6 or the audit reader on Windows. Once these local changes become available in the Windows checkout, run `.\.venv\Scripts\python.exe -m unittest tests.test_state_audit tests.test_invoice_drafts -v` then `.\.venv\Scripts\python.exe -m unittest discover -v` with disposable data.

### Phase 3 durable scheduling queue and v7 migration

On Linux, `python3 -m unittest tests.test_task_queue -v` passed **22 tests**, followed by five successful focused repetitions. Full discovery ran **240 tests: 223 passed and 17 Windows-only skipped**. Tests cover owner isolation and denied sessions, strict bounds, readiness and priority, deadline and backoff, retry limits, timeout recovery after reopening a backup, stale-lease fencing, concurrent same/different-key claims, rollback, ambiguous auth exit, prior-service compatibility, schema tamper, checked backup failure, WAL and restoration from a v6 backup after an injected child-process crash. An earlier full run failed because a test assumed ordering between two randomly identified entries of equal priority; the test was corrected to use distinct priorities. These are disposable tests, not execution, output validation, live financial action, real recovery or independent audit. V6/v7 are not yet verified on Windows. Once this branch is available there, run `.\.venv\Scripts\python.exe -m unittest tests.test_task_queue tests.test_invoice_drafts tests.test_state_audit -v`, then `.\.venv\Scripts\python.exe -m unittest discover -v`.

### Phase 3 task lifecycle and v8 migration

Linux `python3 -m unittest tests.test_task_workflows -v` passed **22 tests**, with three successful focused repetitions. Full discovery ran **262 tests: 245 passed and 17 Windows-only skipped**. Disposable tests cover syntactic output bounds, matching review and explicit confirmation, rejection/resubmission, illegal transitions, ownership, concurrent decisions and retries, expiry and rollback, ambiguous auth exit, v7 compatibility, backup/reopen, failed verification, WAL, schema tampering and restoration of a v7 backup after an injected migration crash. This is not evidence of human identity, business correctness, external delivery, real-data recovery or production readiness. V8 is unverified on Windows. Once available in the Windows checkout, run `.\.venv\Scripts\python.exe -m unittest tests.test_task_workflows tests.test_task_queue tests.test_invoice_drafts tests.test_state_audit -v`, then `.\.venv\Scripts\python.exe -m unittest discover -v` using disposable data only.

### Queue consistency hardening

On Linux, `python3 -m unittest tests.test_task_queue tests.test_task_workflows -v` passed **50 tests**; full discovery ran **268 tests: 251 passed and 17 Windows-only skipped**. The initial two new tests failed before implementation, demonstrating that SQLite `quick_check` and foreign-key checks alone did not detect lease-expiry or history disagreements. The subsequent tests verify record-scoped refusal, owner-scoped ready reads, v7 migration refusal before backup creation, invalid copied-backup refusal, lease/deadline consistency and v8 backup refusal. Compilation passed. These tests do not demonstrate real-data recovery, tamper resistance, a complete business audit or Windows verification. Once the changes are available in a Windows checkout, run `.\.venv\Scripts\python.exe -m unittest tests.test_task_queue tests.test_task_workflows -v` and then `.\.venv\Scripts\python.exe -m unittest discover -v`, using disposable data only.

### Unverified payment placeholders and v9 migration

Linux `python3 -m unittest tests.test_payment_observations -v` passed **21 tests**; full discovery ran **289 tests: 272 passed and 17 Windows-only skipped**. Disposable tests cover parent and owner isolation, cancellation, flags and illegal financial states, cross-resource conflicts, concurrency, rollback, expiry, ambiguous auth exit, previous-service compatibility, active-lease preservation, backup, WAL, schema tamper, inconsistent queue refusal and crash-backup restoration. These placeholders do not represent an observed or settled payment; no provider verification or real-data recovery was tested. V9 and queue hardening remain unverified on Windows. Once available in the Windows checkout, run `.\.venv\Scripts\python.exe -m unittest tests.test_payment_observations tests.test_task_queue tests.test_task_workflows -v`, then `.\.venv\Scripts\python.exe -m unittest discover -v` with disposable data only.

### Mutation crash/restart verification

At the earlier checkpoint on Linux, `python3 -m unittest tests.test_state_crash_recovery -v` passed **8 tests**, with three successful repeated runs; full discovery ran **297 tests: 280 passed and 17 Windows-only skipped**. A subprocess uses temporary synthetic databases and exits via `os._exit` after transactional writes but before commit, or after state commit before the auth transaction exits. Queue, local task review and unverified payment placeholder tests check rollback, exact-key retries and no duplicate audit/operation entries. One test checks a revoked session cannot retry until a new session is established; another exercises WAL and a checked backup. Compilation passed. These are controlled crash points, not arbitrary kills, power failure, external-effect fencing or real-data recovery. Windows verification remains pending. Once these local changes are available in the Windows checkout, run `.\.venv\Scripts\python.exe -m unittest tests.test_state_crash_recovery tests.test_payment_observations tests.test_task_queue tests.test_task_workflows -v`, then `.\.venv\Scripts\python.exe -m unittest discover -v`, using disposable data only.

### Cross-process queue claims

Two additional disposable tests coordinate separate processes around an in-flight queue claim. Same-key claims return the original lease; different-key claims produce one successful lease and audit entry. Linux `tests.test_state_crash_recovery` passed **10 tests**, followed by three successful repetitions; full discovery ran **299 tests: 282 passed and 17 Windows-only skipped**. An initial harness tried to initialize the follower's auth database while the leader held its lock and failed; both processes are now initialized before the barrier. This tests selected local process interleavings, not every possible schedule or external-effect fencing. Windows verification remains pending.

### Retry-result integrity in checked backups

At the earlier checkpoint on Linux, `python3 -m unittest tests.test_state_operation_integrity -v` passed **7 tests**. The focused group including state storage, migration and payment-observation tests passed **66 tests**; full discovery ran **306 tests: 289 passed and 17 Windows-only skipped**. The first test-first run had 18 expected failures before implementation. Disposable tests cover missing and cross-owner results for eight known types, schemas v3–v8, valid restore/retry, corrupt copies, migration refusal and the explicit limitations for unknown types and a wrong same-owner reference. Compilation and `git diff --check` passed. The check runs on checked backup/restore and pre-migration snapshots, not every ordinary access; it does not verify requests, complete operation history or audit authenticity. Windows and real-data recovery remain unverified.

### Audit/retry count balance and migration validation

Linux `python3 -m unittest tests.test_state_operation_integrity -v` passed **13 tests**. The storage, migration, payment, queue and crash-recovery regression group passed **109 tests**. Full discovery ran **312 tests: 295 passed and 17 Windows-only skipped**. Compilation and `git diff --check` passed. The initial test-first run had 24 expected failures before implementation. Disposable tests remove individual audit or retry entries for eight recognized result types, corrupt a copied backup, cover valid transitions and restore, and test v2–v9 migration collision rollback. A queue-lease retry result is balanced against its parent queue audit. At that checkpoint, negative tests demonstrated that deleting a matched pair or swapping same-owner results could escape detection; later checks catch selected creation-pair deletions and selected terminal-transition pair deletions. Matching counts do not establish authenticity, correctness or completeness; unknown types remain outside the check. No real-data recovery or Windows verification is claimed.

### Owner-relative audit pagination

On Linux, `python3 -m unittest tests.test_state_audit -v` passed **9 tests**; the audit/authorization/integrity/invoice group passed **54 tests**. Full discovery ran **316 tests: 299 passed and 17 Windows-only skipped**; compilation and `git diff --check` passed. The four new tests initially errored before the reader existed. Disposable tests check interleaved-owner pagination, bounded input, authorization, append and backup/reopen, no write side effects, and how deletion shifts a cursor. The reader does not emit global IDs, but it is internal and not a side-channel defense. Legacy `list_events` still exposes global IDs. Restore/deletion can change positions and large offsets may be expensive. Windows verification remains pending.

### Proposed-amount snapshot checks

On Linux, `python3 -m unittest tests.test_state_snapshot_integrity -v` passed **8 tests**; the related integrity/invoice/order/payment/migration group passed **94 tests**. Full discovery ran **324 tests: 307 passed and 17 Windows-only skipped**. Compilation and `git diff --check` passed. The initial six-test run had 8 expected subtest failures before implementation. Disposable checks cover mismatched source and copied invoice/placeholder amounts, v6–v9, refusal before migration, injected post-migration rollback, valid cancellation and boundary amounts. A negative test demonstrates that changing all related amounts consistently can evade detection. These are proposed draft amounts only, not verified payments. At that checkpoint ordinary reads were not checked; see the scoped follow-up below. Windows/real-data verification remains pending.

### Scoped snapshot checks on service use

On Linux, `python3 -m unittest tests.test_state_snapshot_integrity -v` passed **15 tests**; snapshot, invoice, payment-placeholder and crash/recovery suites passed **66 tests**. Full discovery ran **331 tests: 314 passed and 17 Windows-only skipped**. Compilation and `git diff --check` passed. The first test-first run had 12 failures and one cascading error before the scoped checks were implemented. Tests use disposable databases and cover v6–v9, mismatches, missing parents, cross-owner denial, unchanged audit/retry counts, unrelated records and exact retries after cancellation. Invoice and placeholder services check only the requested record chain; the order service and unrelated records are not scanned. Matching or jointly altered values do not prove financial authenticity, and Windows verification remains pending.

### User-reported Windows run through scoped snapshot checks

The user reported the requested eight-suite focused run from `F:\AI-EARN\Ai-earn`: **138 passed** in 56.220 seconds. Full discovery ran **331 tests: 286 passed and 45 skipped** in 79.137 seconds, with no failures; Windows-specific auth tests in the supplied output ran and passed. Reported test names include the scoped snapshot follow-up. Exact commit and Python version were not supplied. This is user-reported disposable-data evidence, not real-data recovery or independent security review; the later creation-event checks have not been tested on Windows.

### Creation-event completeness checks

On Linux, `python3 -m unittest tests.test_state_operation_integrity -v` passed **20 tests**, and the related integrity/snapshot/migration/queue/workflow/crash group passed **109 tests**. Full discovery ran **338 tests: 321 passed and 17 Windows-only skipped**. Compilation and `git diff --check` passed. An initial test-first run had 18 expected failures. Disposable tests cover missing creation event/retry pairs, duplicate creation events, all recognized record types and queue leases, v3–v9, copied-file corruption, migration failure/rollback and legitimate transitions. At that checkpoint deleting a matched transition audit/operation pair could still evade detection; later checks catch selected one-way terminal transitions. Checks are not tamper evidence. Windows testing of this increment and real-data recovery remain pending.

### Cross-version disposable recovery rehearsal

Linux `python3 -m unittest tests.test_phase3_recovery_rehearsal tests.test_state_operation_integrity tests.test_state_snapshot_integrity tests.test_state_migration tests.test_state_crash_recovery` passed **60 tests**. Full discovery ran **339 tests: 322 passed and 17 Windows-only skipped**. Compilation and `git diff --check` passed. The new rehearsal migrates disposable state through v1–v9, with two owners, an active lease, WAL, a local review, draft invoices and an unverified placeholder. It tests checked backup/restore, retained retry keys, cross-owner denial and divergence after later cancellation and lease recovery. A stale restored copy can accept an operation independently, demonstrating why it must not be resumed without reconciliation. This does not test real-user data, payment verification, queue/workflow integration, arbitrary crashes or external exactly-once effects. The new test has not been run on Windows.

### V10 queue/workflow association

On Linux, `python3 -m unittest tests.test_task_associations -v` passed **22 tests**, followed by two successful repetitions. The focused queue/workflow/integrity/recovery group passed **118 tests**; full discovery ran **361 tests: 344 passed and 17 Windows-only skipped**. Compilation and `git diff --check` passed. Test-first import failed before the module existed; the first implementation run had 11 errors from an incorrect digest call, subsequently fixed. Disposable tests cover ownership, exact and competing retries, one-to-one and SQL foreign-key constraints, failure rollback, expiry, explicit migration, failed and interrupted migration, WAL, controlled process exits, backup/restore and earlier-service compatibility. At that checkpoint these associations did not coordinate lifecycle state; the later opt-in paired cancellation does not execute or fence work. Windows v10 and real-data recovery are unverified.

### Association status view

On Linux, `python3 -m unittest tests.test_task_associations -v` passed **29 tests**, followed by three successful repetitions. The association/queue/workflow/authorization/integrity/recovery group passed **112 tests**; full discovery ran **368 tests: 351 passed and 17 Windows-only skipped**. Compilation and `git diff --check` passed. Six new tests initially errored because the method did not yet exist. Disposable tests cover owner denial, session expiry, missing/corrupt parents, lease and deadline boundaries, independent cancellation/review states, no write side effects, a controlled competing writer and backup/reopen. The view samples a wall clock and can become stale immediately; it does not authorize execution or prove work. Windows verification remains pending.

### Owner-scoped recovery comparison

On Linux, `python3 -m unittest tests.test_state_recovery_comparison -v` passed **12 tests**, followed by three successful repetitions. The comparison/rehearsal/integrity/authorization/crash group passed **55 tests**; full discovery ran **380 tests: 363 passed and 17 Windows-only skipped**. Compilation and `git diff --check` passed. The test-first import failed before implementation. Disposable tests cover owner isolation, stale/divergent histories, same-key conflicts, no application-data mutation, schema mismatch, same/hardlinked or missing copies, corrupt snapshots, expiry and concurrent locking. A negative test shows identical operation histories can coexist with different record contents. This is not actual recovery or proof of safe reconciliation; Windows testing remains pending.

### User-reported Windows run for Phase 3 through v5

The user reported task-plan and order-draft focused tests **36 passed** in 7.627 seconds, followed by full discovery **193 tests: 148 passed, 45 skipped** in 24.868 seconds, no failures. The exact commit and Python version were not supplied. This is user-reported disposable-test evidence, not proof of real-data recovery, production readiness or independent security review. It predates v6.

### User-reported Windows run for Phase 3 through v3

The user reported `.\.venv\Scripts\python.exe -m unittest tests.test_opportunity_drafts tests.test_state_authorization tests.test_state_migration -v`: **41 tests, 40 passed and one POSIX-only skipped**, in 4.470 seconds. Full discovery ran **157 tests, 112 passed and 45 skipped**, in 15.144 seconds, with no reported failures. The command was run from `F:\AI-EARN\Ai-earn`; exact commit and Python version were not supplied. This supports the tested disposable migration, authorization and opportunity-draft paths on that machine, not production readiness or independent security review. These results predate the v4 task-plan increment.

### Windows cleanup failure and follow-up

The user reported the first Windows Phase 3 run failed: **22 targeted tests: 17 passed, four errors, one POSIX-only skip**; **114 full tests: 66 passed, four errors, 44 skips**. The errors occurred during temporary-directory cleanup with open-database warnings and `WinError 32`. The user was on local branch `arena/981e3e0c-ai-earn`, seven commits ahead of its upstream; the exact commit was not supplied. In the Phase 3 tests, SQLite connection context managers committed or rolled back but did not close their connections. Tests now explicitly close these connections; additional tests check test-helper commit/rollback/close and state-storage connection closure after successful and failed operations. On Linux the corrected focused suite passed 24 tests and the full suite ran **116 tests: 99 passed, 17 Windows-only skipped**; compilation passed. The original focused test-first check failed because the helper did not exist; the subsequent tests passed. The user subsequently reported a Windows rerun: 24 focused tests, 23 passed and one POSIX-only skipped; 116 full tests, 72 passed and 44 skipped in 17.714 seconds, with no errors. The exact commit and Python version were not supplied. This supports the fix on that machine but is not an independent audit or evidence of complete Phase 3 functionality.

## Phase 2 interim checks

Latest Linux regression (2026-10-30): `python3 -m unittest discover -v` ran **92 tests: 75 passed, 17 Windows-only skipped**; `python3 -m compileall -q ai_earn tests tools` and `git diff --check` passed. Recovery replacement is covered by service and CLI tests, transaction rollback, output/interrupted-flush retry, and a real POSIX terminal test with hidden input. New session-time tests cover expiry, issuance and rate limiting after simulated transaction delay and a real SQLite lock-contention test using a controlled clock. One Windows-specific session-time test was skipped on Linux; the user later reported it passed on Windows. The user subsequently reported the unpatched Windows suite, including missing-database/URI and unsafe-ACL tests, passed at `72241cc`. These checks are not an independent security audit.

Use `python3 -m unittest discover -v` and `python3 -m compileall -q ai_earn tests`. Auth tests use temporary, disposable databases and test-only passwords. Coverage includes account registration/login, salted hashes, token digests and expiry, logout, one-time recovery and revocation, rate limits (including concurrent attempts), unauthorized/cross-account access, storage permissions and symlink denial, unknown schemas, SQLite backup to a separate copy, hidden input, and a POSIX pseudoterminal registration/login/recovery workflow. Tests do not prove the system secure, validate a multi-user server, test Windows ACLs, or rehearse real-user disaster recovery. Unsupported non-POSIX/non-Windows account storage is disabled, and POSIX-specific tests are skipped on other platforms. The user reported successful Windows development-path and missing-database tests at `72241cc`. Exact results are recorded in the phase register.

### Latest Windows verification (2026-10-30)

The user reported a fast-forward to `72241cc`, `python -m unittest discover -v` with **92 total, 49 passed and 43 POSIX-only skipped** in 10.568 seconds, and a successful no-override disposable smoke including registration, login, code replacement and recovery. All three new Windows missing-database/URI tests ran and passed. The smoke mocked CLI secret input; hidden terminal input was separately confirmed by the user for the earlier gate-overridden harness. This is user-reported evidence, not a sandbox Windows run or independent audit.

### Earlier unpatched Windows regression (2026-10-30)

The user reported pulling `main` to `83fbe84`, then running `python -m unittest discover -v`: **84 tests, 46 passed, 38 POSIX-only skips** in 10.404 seconds. The no-override synthetic smoke also reported success and temporary-directory removal. These results predate the missing-database fix; the user subsequently reported passing its three new Windows tests and SQLite URI open mode, as recorded above. The Linux test-first checks reproduced missing-file and between-check-and-open recreation and passed after the fix.

### Isolated Windows candidate (user-reported result)

`tools/windows_candidate_smoke.py` requires Windows and a gate already enabled in the copy being tested. It never patches the gate at runtime; it uses mocked CLI input and a new temporary private directory with synthetic data. The separately supplied test-only candidate changes only the gate in the packaged application code; it is not approved for real data or release. Three local utility tests and a POSIX rehearsal of the extracted candidate passed; OS detection and directory creation were substituted and this is not Windows evidence. The user subsequently reported the isolated Windows candidate completed successfully. The current working branch prepares the ordinary Windows development path; its updated unpatched checkout still requires Windows verification and review.

### User-reported Windows result (2026-10-30)

The user shared Windows console output for `.\.venv\Scripts\python.exe -m unittest tests.test_windows_security tests.test_windows_auth -v` (13 passed) and `.\.venv\Scripts\python.exe -m unittest discover -v` (51 total, 30 passed, 21 POSIX-only skips). They subsequently reported a successful disposable Windows terminal run with all four actions and temporary-directory cleanup. These are user-reported results, not runs performed in this sandbox; Python version and exact commit were not supplied. Input prompts appeared blank, and the user later confirmed both password and recovery-code input were hidden. At that checkpoint the terminal harness and Windows integration tests overrode the gate; the current development path was subsequently user-reported tested without a gate override as described above. See [WINDOWS_TESTING.md](WINDOWS_TESTING.md).

### Latest Windows targeted regression (2026-10-30)

The user reported a `main` fast-forward to `4858bfb`, Python **3.13.5**, and a successful `python -m unittest tests.test_windows_security tests.test_windows_auth -v` run: **15 passed, none skipped**. This includes the two new recovery replacement tests and a test that forced the gate to false; despite its name, that test did not exercise the unpatched gate. The auth integration tests use a process-local gate override and the CLI replacement test mocks hidden input. The user then reported `python -m unittest discover -v`: **70 tests run, 37 passed and 33 POSIX-specific tests skipped**, in 7.985 seconds. These are user-reported results, not an independent security audit or verification of the skipped tests.

### Windows session-time regression (2026-10-30)

The user reported `python -m unittest discover -v`: **75 tests, 38 passed and 37 POSIX-only skips**, in 12.109 seconds. The new Windows session-time test passed. The earlier test named `test_unpatched_windows_auth_remains_disabled` actually mocked the gate to false, so it did not verify the actual default gate; that test has since been corrected and an unpatched CLI rejection test added, neither yet run on Windows. The remainder of the Windows auth integration suite used a process-local override. These results are user-reported, not an independent audit; no exact commit or bundle identity was supplied with this run.

### Terminal harness follow-up (2026-10-30)

`python3 -m unittest discover -v` exited 0: 56 tests total, 47 passed and 9 Windows-only tests skipped. Five new harness unit tests use isolated fakes; they do not verify a real Windows terminal. `python3 -m compileall -q ai_earn tests tools` and `git diff --check` exited 0. `python3 -m tools.windows_terminal_smoke` correctly refused Linux with exit 2. At that checkpoint the manual Windows harness had not yet been run; the later user-reported result is described above and in [WINDOWS_TESTING.md](WINDOWS_TESTING.md).

### POSIX terminal-harness integration (2026-10-30)

`python3 -m unittest tests.test_windows_terminal_harness_pty -v` passed, followed by five successful repetitions. It exercises the disposable harness using real POSIX hidden input and authentication, replacing only Windows detection and directory creation. This checks harness reliability, not Windows behavior. The subsequent `python3 -m unittest discover -v` exited 0: 57 tests total, 48 passed and 9 Windows-only tests skipped. `python3 -m compileall -q ai_earn tests tools` and `git diff --check` exited 0. This checkpoint did not verify Windows; the later user-reported Windows terminal run is described above. Normal Windows authentication remains unverified.

### Windows follow-up implementation

`tests/test_windows_security.py` tests platform-independent ACL-policy decisions. `tests/test_windows_auth.py` is a separate real-Windows suite for Win32 ACL creation and inspection, unsafe ACLs, reparse points, auth and backup; the current tests use the normal development path without a gate override and were reported passed by the user on Windows at `72241cc`. On Linux the real-Windows tests are skipped and must not be counted as verification. At that earlier checkpoint, `python3 -m unittest discover -v` exited 0: 51 tests total, 42 passed and 9 Windows-only tests skipped. `python3 -m compileall -q ai_earn tests` exited 0. The later Windows results and limitations are recorded above and in [WINDOWS_TESTING.md](WINDOWS_TESTING.md).

### One-way terminal transition consistency (2026-10-30)

On Linux `python3 -m unittest tests.test_state_operation_integrity` passed **26 tests**; the integrity, recovery comparison, rehearsal, crash, association and snapshot group passed **93 tests**. Full `python3 -m unittest discover` ran **386 tests: 369 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed. Before implementation, two test-first cases had five expected failures. Tests use disposable v3–v10 databases, including valid histories, missing matched transition pairs, unexpected or duplicated events, insertion ordering, blocked migration, corrupt copy refusal and a consistent record/history reversion that remains undetected. The check is limited to four simple one-way state machines, only runs at integrity checkpoints, is not tamper evidence or repair, and may reject previously accepted databases. Windows and real-data recovery are unverified.

### Multi-step history consistency (2026-10-30)

On Linux `python3 -m unittest tests.test_state_operation_integrity` passed **36 tests**. The integrity, comparison, rehearsal, crash, association, snapshot, queue, workflow and placeholder group passed **174 tests**. Full `python3 -m unittest discover` ran **396 tests: 379 passed and 17 Windows-only skipped**; compileall and `git diff --check` passed. Before implementation two test-first cases had seven expected failures. Disposable tests exercise valid workflow review/cancellation, queue recovery/exhaustion, placeholder cycles, paired deletions, illegal/unknown/reordered events, both owners, v7–v10, migration refusal and corrupted copies. A deleted complete flag/unflag cycle remains undetected. Replay only checks recorded statuses and legal event order, not output correctness, event authenticity, real payments, external effects or complete history. Checks occur at backup/restore and migration validation, not ordinary reads; they may be expensive or reject existing files. Windows and real-data recovery remain unverified.

### Opt-in paired cancellation (2026-10-30)

On Linux `python3 -m unittest tests.test_task_associations` passed **38 tests**. The association, queue, workflow, authorization, integrity and recovery group passed **159 tests**. Full `python3 -m unittest discover` ran **405 tests: 388 passed and 17 Windows-only skipped**; compileall and `git diff --check` passed. Two test-first cases errored before the method existed. Disposable tests cover same-owner checks, conflicting and exact retries, internally generated key collisions, concurrent identical and competing operations, partial failure and expiry rollback, ambiguous auth exit, controlled subprocess termination before and after state commit, and checked backup/restore. Direct parent methods remain independent, so this is not a general coordination invariant or an external-effect fence. Controlled failures do not prove arbitrary power-loss durability. Windows and real-data recovery remain unverified.

### Opt-in paired start (2026-10-30)

On Linux the association, queue, workflow, authorization, integrity and recovery group passed **169 tests**. Full `python3 -m unittest discover` ran **415 tests: 398 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed; three focused concurrency/crash cases passed in a separate run. Two test-first cases errored before the method existed. Disposable tests cover authorization, exact/conflicting retries, invalid duration, deadlines and lease expiry, stale retry after recovery, collision and failure rollback, session expiry, concurrent direct calls, a corrupt retry result, controlled subprocess exits before/after state commit and checked backup/restore. The original queue service uses the same extracted claim helper and was regression-tested. Parent services still bypass this opt-in operation; retrying returns an old lease, not current authority. Controlled failures do not prove arbitrary power-loss durability; Windows and real-data recovery remain unverified.

### Lease-aware paired submission and review (2026-10-30)

On Linux the association, queue, workflow, authorization, integrity and recovery group passed **178 tests**. Full `python3 -m unittest discover` ran **424 tests: 407 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed; three focused concurrency/crash/recovery cases passed separately. Two test-first cases errored before the methods existed. Disposable tests cover owner denial, incorrect or stale leases, a replacement lease after recovery, output matching and explicit decisions, conflicting or corrupted retry results, session/lease expiry rollback, competing decisions, controlled subprocess exits before/after commit and checked backup/reopen. The existing workflow service uses extracted shared transition helpers and was regression-tested. Exact retries acknowledge historical mutations even when leases expire; independent parent calls can bypass the checks. A local review is not proof of human review or actual work, and a lease does not fence external effects. Windows, arbitrary power-loss durability and real-data recovery remain unverified.

### Opt-in paired lease recovery and resumption (2026-10-30)

On Linux the association, queue, workflow, authorization, integrity and recovery group passed **187 tests**. Full `python3 -m unittest discover` ran **433 tests: 416 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed; three focused concurrency, crash and clock-boundary cases passed separately. Two test-first cases errored before the methods existed. Disposable tests cover authentication, backoff and stale/replacement leases, retry conflicts, pending-review preservation, exhaustion, session and lease expiry rollback, a wall clock crossing the lease boundary, competing exact retries, bypass through independent APIs, controlled subprocess exits before and after state commit, and checked backup/reopen. The queue service shares the extracted rescheduling helper and now rejects new retry/recovery mutations if the expiry boundary changes before commit; exact retries still return their original result. Parent services can bypass paired checks; no work, review identity, completion or external-effect fence is established. Windows, arbitrary power loss and real-data recovery remain unverified.

### Owner-scoped record comparison (2026-10-30)

On Linux `python3 -m unittest tests.test_state_recovery_comparison` passed **22 tests**. The comparison, rehearsal, integrity, authorization, crash and association group passed **161 tests**. Full `python3 -m unittest discover` ran **443 tests: 426 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed; the populated-record and competing-writer tests passed separately. Two test-first cases errored before the method existed. Disposable tests compare v2–v10 copies, all nine populated record types, changed records with matching operation keys, owner isolation, missing/corrupt files, aliases, session expiration, serialization and a case where records match despite differing audit/operation history. No real data was restored or migrated. Record matches do not establish authenticity, freshness, complete history or external effects; full-database checks may expose other-owner corruption or timing and block writers. Windows and real-data recovery remain unverified.

### Windows Phase 3 evidence gate (2026-10-30)

On Linux `python3 -m unittest tests.test_windows_phase3_gate` passed **8 tests** using fakes; the gate, comparison, rehearsal, integrity, authorization, crash and association group passed **169 tests**. Full `python3 -m unittest discover` ran **451 tests: 434 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed. An initial test-first import failed before the tool existed. The utility refused actual invocation on Linux with exit code 2; a focused-suite rehearsal on Linux correctly failed the gate because Windows authentication tests were skipped. These are not Windows results. The Windows-only tool requires a Git-reported clean checkout, records its commit and Python version, runs focused and full tests, requires Windows authentication cases and each focused module, rejects unexpected focused skips/expected failures, and checks checkout state afterward. See [WINDOWS_PHASE3_TESTING.md](WINDOWS_PHASE3_TESTING.md) for safe execution after the utility is available in a committed checkout. It does not prove real-data recovery, environment integrity, arbitrary crashes, external effects or Phase 3 completion.


### Versioned opt-in paired local completion (2026-10-30)

On Linux `python3 -m unittest tests.test_paired_completion` passed **23 tests**; the completion/comparison/rehearsal/integrity/authorization/crash/association/queue/workflow/Windows-gate focused group passed **243 tests**. Full discovery ran **474 tests: 457 passed and 17 Windows-only skipped**. `compileall` and `git diff --check` passed. The first test-first migration case errored before the method existed; a later test-first completion-timestamp corruption check failed before validation was added. A compatibility test caught a missed v11 payment-placeholder guard, which was fixed and rerun.

Disposable tests exercise explicit backup-first migration, crash/rollback and reserved-operation collisions, earlier services on v11, v11 owner-scoped comparison, foreign-owner and output denials, confirmation, expiry/session rollback, exact/conflicting retries, competing review and same-key requests, checked backup/reopen, source and copied corruption, and controlled process exits before/after completion commit. One test deliberately removes a completion marker and its operation and audit event together and shows that checks can accept the resulting formerly legitimate v10-style leased/completed ambiguity; no tamper-evidence or arbitrary power-loss guarantee is claimed. The actual Windows gate, Windows v11 tests and real-data recovery have not run. The gate now requires the v11 completion module as part of its focused run. This is not Phase 3 completion, worker fencing, financial verification or a human-review proof. No user data was migrated.


### Explicit abandonment of stranded local workflows (2026-10-30)

On Linux the association suite passed **76 tests**; the association/completion/queue/workflow/authorization/integrity/comparison/rehearsal/crash/Windows-gate group passed **254 tests**. Full discovery ran **485 tests: 468 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed. The first test-first case errored before the method existed.

Disposable v10/v11 tests cover exhausted and deadline-stranded pending output, independently cancelled queues, explicit confirmation, cross-owner/missing-session denials, refusal of leased or completed pairs, exact/conflicting retry keys and child-key collisions, clock/session changes, rollback, ambiguous auth exit, simultaneous identical and competing direct operations, controlled process exits before/after state commit, and checked backup/reopen. Abandonment deliberately clears the pending output hash/size and is not completion or external-effect cancellation. Existing independent APIs remain bypassable; wall-clock checks and controlled crashes do not prove worker fencing or arbitrary power-loss durability. Actual Windows and real-data recovery are unverified. No real data was migrated.


### V11 recovery rehearsal and scoped queue-read hardening (2026-10-31)

On Linux `python3 -m unittest tests.test_phase3_recovery_rehearsal` passed **2 tests**; the focused recovery/completion/queue/workflow/association/integrity/authorization/crash/gate group passed **256 tests**. Full discovery ran **487 tests: 470 passed, 17 Windows-only skipped**; `compileall` and `git diff --check` passed. The corruption test initially failed because a malformed completion could be listed as ready; after hardening, the ready list and new claim refuse it. Another owner's independent ready item remains accessible.

The additional end-to-end rehearsal migrates disposable state through v11 with an association and pending output, checks that comparing v10/v11 copies fails, compares owner-scoped stale and completed copies, reopens a completed backup in a new interpreter and retries the exact completion, and demonstrates that the stale copy can independently recover and abandon work already marked completed in the current copy. This is evidence of a **recovery hazard**, not a safe reconciliation or real-data recovery procedure. The queue check applies only to the requested item or rows actually returned by `ready`; it is not a full scan or tamper-evident audit. Windows execution, external-effect fencing and financial verification remain unverified.


### Scoped workflow completion integrity (2026-10-31)

Linux completion/workflow/association/rehearsal tests passed **126 tests**, the focused recovery/completion/queue/workflow/association/integrity/authorization/crash/gate group passed **257**, and full discovery ran **488 tests: 471 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed. A test-first corruption case initially showed that a marked workflow in an inconsistent state could be read or mutated; it now fails closed for get/submit/cancel and leaves an unrelated owner's workflow accessible. This check is scoped to linked owned workflows, is not history authentication or repair, and does not prevent bypass before completion. Windows and real-data recovery remain unverified.


### User-reported Windows Phase 3 gate at `dfe86c6` (2026-10-31)

The user reported running `python -m tools.windows_phase3_gate` on Windows, checkout commit `dfe86c6a08c1f7187b62ecf802a5cbf2fce80c19`, Python **3.13.5**. The focused suite ran **418 tests: 414 passed and 4 skipped** in **312.544 seconds**. Full discovery ran **488 tests: 441 passed and 47 skipped** in **285.316 seconds**. The gate reported `WINDOWS PHASE 3 TESTS PASSED` with exit code **0**. The focused skip count is consistent with the gate's four explicitly allowed POSIX-only skips; the full output supplied did not include individual skip reasons. This is user-reported evidence, not an independent reproduction.

A passing disposable gate is not an independent security audit, full business validation, safe real-data recovery, proof of actual work, financial verification, or Phase 3 exit. Skipped tests are not counted as passes. Earlier Windows-pending notes in this document describe their original checkpoints; the above result is the latest reported evidence for this exact commit, not for future changes.


### Opt-in v12 managed pairs (2026-10-31)

On Linux `python3 -m unittest tests.test_managed_pairs` passed **25 tests**. The managed/association/queue/workflow/completion/recovery/authorization/integrity/crash/gate focused group passed **282 tests**. Full discovery ran **513 tests: 496 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed. Test-first migration, inconsistent-parent and missing-marker checks failed before implementation. An initial managed-abandonment test caught an uncancelled queued parent and was fixed before the passing run.

Disposable tests cover v11-to-v12 checked backup and rollback, interrupted migration, reserved type collisions, owner/session denials, independent-service bypass denial, managed and legacy compatibility, retry-key and child-key collisions, creation/transition rollback, session expiry, competing direct and paired calls, exact retries and ambiguous auth exit, controlled subprocess exits before/after commit, priority/owner ready filtering, pending-review exhaustion/resumption/abandonment, scoped parent inconsistency, audit corruption, v12 recovery comparison, prior services and checked backup/reopen. Missing markers with retained operation or audit fail closed, while deliberate coordinated deletion of marker, operation and audit demonstrates that a managed pair can be indistinguishable from a legacy association. Controlled exits do not prove arbitrary power-loss durability; managed markers are not tamper-evident or an OS boundary. The Windows gate now requires this module, but the user-reported `dfe86c6` gate predates v12. Windows v12 and real-data recovery remain unverified. No user data was migrated and no external action performed.


### Owner-scoped managed-pair discovery (2026-10-31)

On Linux `python3 -m unittest tests.test_managed_pairs` passed **36 tests**; the managed/association/queue/workflow/completion/recovery/authorization/integrity/crash/gate focused group passed **293 tests**. Full discovery ran **524 tests: 507 passed and 17 Windows-only skipped**. Compileall, the Windows-gate fake unit suite and `git diff --check` passed. A test-first case failed because discovery did not exist.

Disposable tests cover owner and legacy isolation, bounded keyset pagination and bad input, priority, availability and deadline, lease expiry/recovery/resumption, completed/cancelled states, stale point-in-time observations, missing marker checks including corruption outside the returned page, session expiry before return, unchanged audit/operation counts and checked backup/fresh-process reopen. Calls perform an owner-wide recognized managed-state check before returning pages; this is not whole-database authentication, repair, external-effect fencing, a stable snapshot or proof of actual work. The user-reported Windows run at `dfe86c6` predates v12 and this discovery work. Windows v12/current changes and real-data recovery remain unverified. No user data was migrated.


### V12 managed-pair recovery rehearsal (2026-10-31)

On Linux `python3 -m unittest tests.test_phase3_recovery_rehearsal` passed **3 tests**; the managed/association/queue/workflow/completion/recovery/authorization/integrity/crash/gate group passed **294 tests**. Full discovery ran **525 tests: 508 passed and 17 Windows-only skipped**. Compileall, Windows-gate fake tests and `git diff --check` passed.

The new disposable scenario migrates through v12 while preserving earlier queue/workflow records and pre-migration backups, refuses a cross-version comparison, checks managed discovery and owner isolation on a restored snapshot, and demonstrates that the same retry key can create a distinct active lease on a stale copy after the current copy completed. This is evidence of a stale-recovery hazard, **not** safe reconciliation or external-effect fencing. Windows v12 and real-data recovery remain unverified; no existing user data was migrated.


### Atomic owner-scoped managed claim (2026-10-31)

On Linux `python3 -m unittest tests.test_managed_pairs tests.test_phase3_recovery_rehearsal` passed **54 tests**. The managed/association/queue/workflow/completion/recovery/authorization/integrity/crash/gate focused group passed **309 tests**. Full discovery ran **540 tests: 523 passed and 17 Windows-only skipped**. Compileall, Windows-gate fake tests and `git diff --check` passed. Test-first cases failed before the claim method existed and before a binding was added to reject swapped same-owner stored results.

Disposable tests cover priority, same/different owner and operation keys, deadline capping, availability, no-ready key reuse, in-progress and pending-review resumption, completion and stale retry acknowledgements, invalid inputs, marker corruption, same-owner swapped retry results, injected failures and collisions, lease/session expiry, ambiguous auth exit, threads, separate-process competition and controlled pre/post-commit crashes, checked backup/reopen, and divergent same-key active leases on a stale restored copy. The retry binding is not tamper-evident or proof of safe external execution. The user-reported Windows gate at `dfe86c6` predates v12 and this work; Windows v12/current changes and real-data recovery are unverified. No real data was migrated or external action performed.


### Fresh legacy discovery and adoption (2026-10-31)

Linux `python3 -m unittest tests.test_managed_pairs` passed **63 tests**; managed pairs and disposable recovery rehearsals together passed **67 tests**. The focused association/queue/workflow/completion/recovery/authorization/integrity/crash/gate group passed **322 tests**. Full discovery ran **553 tests: 536 passed, 17 Windows-only skipped**. Compileall and `git diff --check` passed. The first discovery and adoption tests failed before the corresponding methods existed.

Disposable tests cover scoped keyset listing, stale eligibility and rechecks, confirmation, input/version/session/owner denial, previous lease or started workflow rejection, historical retry and result/key conflicts, marker loss, direct mutation denial, managed completion, failure and session-expiry rollback, controlled subprocess crashes before and after state commit, thread and separate-process competition with a direct claim, and checked backup/reopen. These tests do not prove historical authenticity, absence of outside work, safe stale-copy reconciliation, Windows v12 behavior or real-data recovery. No real data or external actions were involved.


### Coordinated financial-draft withdrawal (2026-10-31)

`python3 -m unittest tests.test_financial_draft_workflows` passed **14 tests** on Linux. The financial draft, state authorization/integrity/recovery and Windows-gate-fake focused group passed **180 tests**; managed-pair plus financial-draft suites passed **77 tests**. Full discovery ran **567 tests: 550 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed. The test-first run failed because the module did not exist. The Windows gate now includes the new suite, but it has not been run on Windows for these changes.

Disposable tests cover v9–v12 and older-version rejection, owner isolation, explicit confirmation, input/key conflicts and result swaps, scope limit and generated-key collisions, selected snapshot inconsistencies, independently cancelled parents, partial cleanup, rollback/session expiry, concurrent creation/retries, subprocess crashes before and after state commit, checked backup/reopen and independently repeated withdrawal on a stale backup. Replayed local drafts do not verify real external state; no user data, actual invoice/payment, refund or external action was involved.


### User-reported Windows Phase 3 gate at `cd7f6ff` (2026-10-31)

The user reported the disposable Windows gate on checkout commit `cd7f6ff300e7c0249c8b9982ab2f3e63ce856f1b`, using Python **3.13.5**. Focused: **497 run, 493 passed, 4 skipped**, in **264.299 seconds**. Full discovery: **567 run, 520 passed, 47 skipped**, in **302.888 seconds**. The gate reported `WINDOWS PHASE 3 TESTS PASSED` and exit code **0**. The output did not identify individual skipped tests; the focused count is consistent with the gate's four explicitly permitted POSIX-only skips. This is user-reported evidence, not an independent reproduction.

The checkout includes v12 managed pairs, discovery, adoption, atomic claims and coordinated financial-draft tests. Skips are not passes; the gate does not establish authenticity, production readiness, actual financial verification, safe real-data recovery or Phase 3 completion. Earlier Windows-pending statements are historical checkpoint descriptions, not the latest evidence; later changes need their own verification.


### V13 unverified financial assertions (2026-10-31)

Linux `python3 -m unittest tests.test_financial_assertions` passed **15 tests**. The financial-draft, state-migration/integrity/recovery and gate focused group passed **193 tests**; assertions/managed/completion suites passed **103 tests**. Full discovery ran **582 tests: 565 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed. The migration test initially failed because v13 did not exist. A backup test then exposed tuple-versus-row access and was fixed before the passing run.

Disposable tests cover explicit backup-first migration, pre-v13 snapshot/version mismatch, reserved retry-resource collision, interrupted migration, old-service and managed completion compatibility, denial/ownership, bounded INR values, forward-only and withdrawn stages, explicit confirmation, historical retry, pagination, recognized stage and amount/binding corruption, same-owner result swaps, cross-owner isolation, session expiry, concurrent keys, controlled process crashes, checked backups and v13 record comparison. Raw/coordinated rewriting can evade checks; stale backups are not external-effect fences. The user-reported Windows gate at `cd7f6ff` predates v13; the new changes have not run on Windows. No real data or external action was involved.


### User-reported Windows v13 gate at `a2651b7` (2026-10-31)

The user reported running the disposable gate on Windows at commit `a2651b73da6bf509f43c24f0ced82cca41995acf`, Python **3.13.5**. The pasted output says the focused suite contained **512 cases** and its final summary says **582 tests ran, 535 passed and 47 skipped**, in **369.957 seconds**. The gate reported `WINDOWS PHASE 3 TESTS PASSED` and exit code **0**. The pasted output omits the focused-suite result/counts and full-suite label; individual skipped tests were not provided. The gate's success message is reported only after its focused and full checks succeed, but the missing focused counts cannot be reconstructed from this excerpt. This is user-reported evidence, not independent reproduction.

This is disposable test evidence for the v13 checkout, not proof of verified payments, settlement, safe real-data recovery, production readiness or Phase 3 completion. Skipped tests are not passes; later changes require their own verification. Earlier Windows-pending statements describe their original checkpoints.


### Synthetic payment-event policy (2026-10-31)

Linux `python3 -m unittest tests.test_payment_sandbox` passed **11 tests**; synthetic plus Windows-gate fake tests passed **19**; financial/recovery focused group passed **204**. Full discovery ran **593 tests: 576 passed and 17 Windows-only skipped**. Compileall and `git diff --check` passed. Test-first imports failed before the module existed. The Windows gate includes the new suite, but the user-reported `a2651b7` pass predates it.

Tests use a hard-coded disposable synthetic key and cover exact-byte HMAC authentication, signature/format errors, malformed JSON and duplicate fields, strict amount/currency/payment binding, boundary timestamps, ordering and gaps, stale retries, event-ID conflicts, failed-payment terminal behavior, synthetic refund, concurrency, copied acknowledgements and loss of all state on restart. This is not a real provider protocol or durable replay protection, financial verification, reconciliation, external payment action or Phase 3 completion.


### User-reported Windows gate at `66784fb` (2026-10-31)

The user reported tests on Windows at commit `66784fbfbe57dba401cd11e579b9adee057ac2a8`, Python **3.13.5**. The standalone `tests.test_payment_sandbox` suite ran **11 tests, all passed**, in **0.012 seconds**, exit **0**. The focused Windows gate ran **523 tests: 519 passed, 4 skipped**, in **314.849 seconds**. Full discovery ran **593 tests: 546 passed, 47 skipped**, in **370.571 seconds**. The gate reported `WINDOWS PHASE 3 TESTS PASSED` with exit code **0**. Individual skip names were not supplied. This is user-reported evidence, not independent reproduction.

This is disposable test evidence for that checkout. Skipped cases are not passes. The synthetic helper does not verify real provider payments or settlements, persist replay history, or authorize financial action. The gate is not proof of real-data recovery, production readiness or Phase 3 completion. Earlier Windows-pending notes describe original checkpoints; later changes require new verification.


### V14 durable synthetic payment rehearsal (2026-10-31)

On Linux `python3 -m unittest tests.test_durable_sandbox_payments` passed **18 tests**. The financial/recovery focused group passed **222 tests** and the durable/managed/completion group passed **106 tests**. Full discovery ran **611 tests: 594 passed and 17 Windows-only skipped**. Compileall, `git diff --check`, and local Markdown checks passed. The test-first migration failed because v14 did not exist; an initial expiry test had to isolate the simultaneous freshness and session guards before the passing run.

Disposable tests cover explicit checked migration/backup, reserved operation type rejection, interrupted migration, v14 previous-service/managed-completion compatibility, owner/amount/test-key and signature denials, expiry before commit, session-expiry rollback, accepted and conflicting event IDs, exact retries across reopen, new-key duplicate semantics, concurrency, controlled subprocess crashes around commit, selected history/body-hash/result/fingerprint corruption, checked backup, owner-scoped recovery comparison and diverging stale copies. Event bodies, signatures and test keys are not saved, though a test-key fingerprint is stored. Checks do not authenticate a real provider, prove real payment/settlement, resist coordinated raw database changes or fence stale copies. The user-reported Windows gate at `66784fb` predates v14; see the later v14 Windows result below. No real data or external actions were involved.


### User-reported Windows gate at `f26c6b9` (2026-10-31)

The user reported running the disposable gate on Windows at commit `f26c6b9325b7220cfb9de3f0fc693f7a82012989`, Python **3.13.5**. The focused gate ran **541 tests: 537 passed, 4 skipped**, in **207.729 seconds**. Full discovery ran **611 tests: 564 passed, 47 skipped**, in **363.593 seconds**. The gate reported `WINDOWS PHASE 3 TESTS PASSED` and exit code **0**. The pasted output does not identify individual skipped tests. This is user-reported evidence, not independent reproduction; skipped tests are not passes.

This disposable test result includes the v14 durable synthetic journal but does not prove real payment or settlement verification, safe real-data recovery, production readiness or Phase 3 completion.


### Skip identification and local regression (2026-10-31)

The Windows gate now prints sanitized repository test IDs for skipped cases after each suite, without printing skip reasons or arbitrary identifiers; existing required-test and allowlist policy is unchanged. This cannot retrospectively identify skips in the user's `f26c6b9` output. Linux `python3 -m unittest tests.test_windows_phase3_gate tests.test_durable_sandbox_payments tests.test_payment_sandbox` passed 39 tests; full discovery ran 613 tests: 596 passed and 17 Windows-only skipped. Compileall and `git diff --check` passed. Gate logic uses mocks, not actual Windows; the modified gate has not been run on Windows.


### Snapshot comparison increment (2026-10-31)

`compare_snapshot` compares recognized owner-scoped rows, operations and synthetic payment event rows together under validated copy locks, reporting counts only. Three added disposable tests cover event hash conflicts, one-sided events, owner isolation, old-schema behavior, invalid and expiring sessions, corrupt history and same-file refusal. Test-first methods were missing. On Linux, the recovery/managed/financial/gate focused group passed 135 tests; full discovery ran 616 tests: 599 passed and 17 Windows-only skipped. Compileall and `git diff --check` passed. Windows testing is pending. Comparison is not audit equality, authenticity, freshness, reconciliation, an external-effects fence or permission to restore real data.


### Invoice-level local draft withdrawal (2026-10-31)

The test-first call failed because `withdraw_invoice` did not exist. On Linux the financial-draft suite passed 21 tests, the financial/recovery/gate focused group passed 148, and full discovery ran 623 tests: 606 passed and 17 Windows-only skipped. Compileall and `git diff --check` passed. Tests use disposable data and exercise owner/confirmation denial, siblings, bounds, corruption, key conflicts and swapped results, rollback, expiry, concurrent retries, checked backup and pre-cancelled invoice cleanup. A separate test-first check found that swapping two invoice withdrawal operation results preserved generic audit counts and escaped backup checks; scoped withdrawal and full checked backups now verify the recognized request-hash-to-invoice/audit binding. This is not tamper evidence against coordinated rewriting. No real invoice or payment is affected. This increment has not been run on Windows.


### Offline tracker first increment (2026-10-31)

Linux tracker/CLI/assertions/draft/gate group: 63 tests passed. Full discovery: 629 run, 612 passed and 17 Windows-only skipped. Compileall and `git diff --check` passed. Tracker tests cover new-file initialization and backup refusal, account isolation, creation/listing, amount parsing, stage/withdrawal confirmation, production and noninteractive refusal, and refusing missing/old state on open. Tests use mocked terminal/password input and disposable data; actual interactive Windows operation is unverified. The Windows gate includes the new suite. This is not payment verification, receipt recording, real-data readiness, or completion of the original Phase 3. The terminal generates a new operation key on each attempt; an ambiguous error can have committed, so inspect before retry.

### Phase 16 production hardening + testing requirements compliance (2026-11-17)

**Goal:** Satisfy testing requirements — every phase has meaningful automated tests; cover 15 required categories (unit, integration, API, authentication, authorization, account-isolation, database migration, recovery, financial calculation, payment webhook, AI tool permission, approval workflow, frontend, end-to-end, Windows-specific); test failure conditions, not only success; never weaken assertions; run full suite after major phase and record totals; skipped is not passing.

**New tests added (stdlib-only, disposable DBs, never network):**

- `tests/test_api_contract.py` — 14 tests. API contract for `health`/`status` JSON, auth (wrong password, invalid token, revoked token, expired/revoked via `AccessDenied`), authorization (cross-account `AccessDenied`, invalid transition `OpportunityError`, duplicate `operation_key` conflict), account isolation (opportunity/service/customer/ledger isolated per owner), database migration (old `v17` blocks `Ledger` → `StateStorageError`, then `migrate_to_v18` succeeds + `backup_to` verified), recovery (`backup_to` new path, never overwrite, `StateRecoveryComparison.compare_records`/`compare_snapshot`, version-mismatch fails), financial calculation (`Ledger` invalid kind/amount `LedgerError`, `net` arithmetic, `eleven_concepts` `net_realized_synthetic`/`net_realized_verified`, `Analytics.funnel`/`mrr` + invalid range), payment webhook (Razorpay `ProviderConfig` sandbox, `HMAC-SHA256(raw_body, secret)` valid `authorized`, invalid signature `ProviderError`, amount mismatch `ProviderError`, replay conflict, live blocked), AI tool permission (read/draft `draft_unverified` without approval, consequential without `approval_id` → `ApprovalError`, with approved `approved_consequential`, emergency `confirmed=True` blocks), approval workflow (request → `decide` requires `confirmed=True`, `revoke`, TTL `pending` + `effective_status`, expiry harness), frontend snapshot (`ai-earn-dashboard-snapshot` `read_only=True` + 1 MB cap, rejects `read_only=False`, no secrets), Windows policy (refuses `dashboard/` auth DB, no `0.0.0.0` in health payload), unit `load_settings`/`Event` allowlist (rejects invalid env without echo, rejects non-`Event`).

- `tests/test_e2e_journey.py` — 2 tests. Full user journey `alice`+`bob` isolation: register/login, `Opportunities` create/list/vetted/invalid inputs (`title`, `url`, `budget`) + `AccessDenied` + `operation_key` idempotency/conflict, `Services` create/publish + invalid price, `Products` create, `Customers` create + invalid contact, `Communications` create/sent, `Followups` create/completed, `Ledger` income/expense `net` + invalid kind/control-char, `Analytics` funnel/MRR/revenue_analytics + invalid range, `OrderDrafts`→`Invoices` create/issued + `AccessDenied`, `TaskPlans` create, `DashboardMetrics` counts + no secrets, `PaymentProviders` Razorpay order→webhook (valid HMAC + failures amount mismatch/invalid sig), `AIAssistant` read/draft/consequential + `ApprovalQueue` emergency (`confirmed=True`) → request/approve/execute/revoke + `AccessDenied` for bob, snapshot validation, `health` ok + `production_ready:false`, `backup_to` never overwrite, `StateRecoveryComparison` matching, `AuthStorage` dashboard reject, logout revocation, `tracker_cli._paise` unit (`0`, `123.45`, `-1`/`1.999` fail).

- Existing Phase 16 hardening `tests/test_phase16_production_hardening.py` — 17 tests covering production config, secret generation/redaction, backups, recovery docs (new path + never overwrite), health/monitoring, structured logs redacted, error reporting 8-hex, dependency `pip-audit` placeholder + secret scan, CI `compileall`+`security_check`+`health`, deployment `127.0.0.1` + never expose, migration backup-first, rollback new path, export owner-scoped redacted bounded, deletion two-phase `DELETE <8>` + backup, privacy, runbooks, never-expose network.

All new tests assert failure conditions via `assertRaises` (`AccessDenied`, `ProviderError`, `LedgerError`, `OpportunityError`, `ApprovalError`, `StateStorageError`, `ConfigurationError`, `ValueError`, generic `Exception` for revoked/expired) and success paths via equality + shape checks. No existing assertion was weakened; new tests are additive and use isolated `tempfile` + `PASSWORD_ITERATIONS=1000` only in test setup.

**Historical coverage matrix at the Phase 16/DoD checkpoint (2026-11-17; not current AI behavior):**

| Category | Representative files | Failure conditions tested |
|---|---|---|
| Unit tests | `test_config`, `test_events`, `test_api_contract` unit, `test_e2e_journey` `_paise` | invalid env/level, non-Event, invalid note/amount |
| Integration tests | `test_state_authorization`, `test_state_crash_recovery`, `test_api_contract` integration | expired after lock, revoked during operation |
| API tests | `test_api_contract`, `test_health`, `test_cli`, `test_dashboard_export` | missing DB → `missing`, invalid env → `invalid_configuration`, invalid JSON shape |
| Authentication tests | `test_auth`, `test_auth_cli`, `test_auth_terminal`, `test_api_contract` auth | wrong password, invalid token, revoked (`logout`), expired, rate limit |
| Authorization tests | `test_state_authorization`, `test_state_operation_integrity`, `test_api_contract` authz | cross-account `AccessDenied`, invalid transition, missing approval |
| Account-isolation tests | `test_customers`, `test_opportunities`, `test_api_contract` isolation, `test_e2e_journey` | bob cannot get/list alice records, ledger net isolated |
| Database migration tests | `test_state_migration`, `test_phase3_completion`, `test_api_contract` migration | old version blocks `StateStorageError`, backup overwrite refused, corrupt backup fails, interrupted migration rollback |
| Recovery tests | `test_recovery_drill`, `test_state_recovery_comparison`, `test_state_snapshot_integrity`, `test_phase3_recovery_rehearsal` | corrupt copy refuses `backup_to`, stale copy diverges, version mismatch fails |
| Financial calculation tests | `test_ledger`, `test_financial_assertions`, `test_financial_draft_workflows`, `test_analytics`, `test_api_contract` financial | invalid kind/amount `LedgerError`, negative, overflow `1_000_000_000_001`, control-char note, unverified vs `net_realized_synthetic` |
| Payment webhook tests | `test_payment_providers`, `test_payment_sandbox`, `test_durable_sandbox_payments`, `test_api_contract` webhook | invalid HMAC `ProviderError`, amount mismatch, replay/conflict, stale, live blocked, `t=`/`v1=` invalid, duplicate field |
| AI tool permission tests | `test_ai_assistant`, `test_api_contract` AI | read/draft without approval succeeds (`read_only`/`draft_unverified`), consequential without `approval_id` → `ApprovalError`, injection treated as data |
| Approval workflow tests | `test_ai_assistant` queue, `test_api_contract` queue | request requires `confirmed=True`, decide without confirm fails, `expired`/`revoked` cannot decide, emergency blocks, `is_stopped` |
| Frontend tests | `test_frontend_spa`, `test_dashboard_metrics`, `test_dashboard_export`, `test_api_contract` snapshot | 1 MB cap, missing `read_only`/`format` rejected, no `fetch(http`, dark/light CSS, responsive breakpoints, `aria-current` |
| End-to-end tests | `test_e2e_journey`, `test_phase3_recovery_rehearsal`, `test_tracker_cli`, `test_phase3_completion` | full flow register→opp→service→customer→ledger→analytics→payment webhook→AI approval→snapshot→backup restores, plus `AccessDenied`/`ProviderError` etc. |
| Windows-specific tests | `test_windows_security`, `test_windows_auth`, `test_windows_phase3_gate`, `test_windows_terminal_*` | unsafe ACL fails closed, junction/reparse rejected, sidecar inherits private ACL, non-Windows skips, dirty checkout refused; **skipped on Linux (17)** is not pass |

**Full suite run after Phase 16 + DoD final (this branch `arena/a2b30614-ai-earn`, LATEST 28):**

- Command: `python -m compileall -q ai_earn tests tools && python -m unittest discover -s tests -v` (also `python -m tools.security_check` + `--audit` and `python -m ai_earn health --json` in CI)
- Platform: `Linux e2b.local 6.1.158+ #1 SMP PREEMPT_DYNAMIC Mon May 11 18:48:24 UTC 2026 x86_64 GNU/Linux`, `Python 3.11.2`, `STD-library only, no requirements.txt`
- Commit: `40a16c9966d6af9226075ed5631ccd769a91aead` (`40a16c9`) on branch `arena/a2b30614-ai-earn` — `LATEST 28`, `python -m compileall -q ai_earn tests tools` OK (Phase 16)
- Result (Phase 16): **Ran 963 tests in 176.692s — OK (skipped=17)** `Passed 946` `Failed 0` `Skipped 17` `Total 963`.

**Full suite run after DoD final (LATEST 28 + 20 DoD):**

- Command: `python -m unittest discover -s tests -v` + `tests.test_dod_final` 20 tests
- Platform: `Linux e2b.local 6.1.158+` Python 3.11.2
- Result: **Ran 983 tests in 199.132s — OK (skipped=17)** `Passed 966` `Failed 0` `Skipped 17` `Total 983`. `compileall OK`, `tools/security_check` pass, `health --json production_ready:false`. DoD final 20 tests prove 20 workflows end-to-end with failure conditions (AccessDenied, ProviderError, ApprovalError, etc.), no fabricated data (empty bob metrics 0, draft_unverified, synthetic vs verified separation, no hardcoded amounts, no auto-send).

**DoD final coverage (20 items → test_dod_final.py 20 tests):**
1 Register/login → test_01 (wrong pass, bad token, logout)
2 Manage account/private data → test_02 (replace_recovery_code confirmed, export redacted, health no leak)
3 Discover genuine opportunities → test_03 (manual create, evidence_score, ToS reject, ranked+explain, isolation)
4 Services → test_04 (create/publish/archive, invalid price, isolation)
5 Proposals → test_05 (packages, proposals draft with delivery_days, idempotency, conflict)
6 Customers → test_06 (create/contacted/converted, CSV, notes)
7 Projects → test_07 (from opportunity, subtasks, review/approve, cycle detection)
8 Execute/track tasks → test_08 (runner claim_next, logs, complete)
9 AI drafts → test_09 (draft_unverified, injection isolation, read_only)
10 Approve consequential → test_10 (requires approval, confirmed flag, emergency stop)
11 Orders → test_11 (customer_orders create/confirm/fulfill + order_drafts)
12 Invoices → test_12 (create/issued pdf_hash/paid, invalid re-issue)
13 Payment events → test_13 (HMAC, reconcile, amount/sig fails, live blocked at ProviderConfig)
14 Expenses/fees → test_14 (ledger net, eleven_concepts verified/synthetic, isolation)
15 Verified reports → test_15 (funnel, revenue_analytics, MRR, empty zeros, time-range)
16 Connect external → test_16 (available_connectors, create_connector api_key, normalize bounded, never log token, manual fallback)
17 Recover backups → test_17 (backup_to never overwrite, list 27, verify, health with_backups, StateRecoveryComparison)
18 Dashboard → test_18 (snapshot read_only 1MB, format, html/css/js router, aria, no fetch)
19 Export → test_19 (export_user_data redacted 50MB, isolation, bad token)
20 No fabricated/unsafe → test_20 (empty metrics 0, draft_unverified, managed pair direct claim fails, ledger synthetic)
All 20 assert failure via `assertRaises` and success via equality; no existing assertion weakened; disposable tempfile + PASSWORD_ITERATIONS=1000 only in test setup.

- Windows: `17` skipped tests are `test_windows_auth` 17 cases requiring Win32 ACL APIs and a local ACL-capable drive; they are not executed on Linux. A skipped test is not a passing test. Windows verification requires `python -m unittest discover -v` on a clean Windows checkout (NTFS fixed drive, `create_private_directory`, Python 3.11/3.13) plus `tools/windows_phase3_gate` / `tools/windows_candidate_smoke` as documented in `docs/WINDOWS_TESTING.md`. Latest user-reported Windows gate was at `f26c6b9` (pre-Phase 16, 611 tests 564 passed 47 skipped); Phase 16 Windows gate not yet user-reported.

**Historical known limitations at the Phase 16/DoD checkpoint (2026-11-17):** Suite was disposable-data only (temporary `private` dirs, never real user data). Audit was not tamper-evident; coordinated raw DB edits could evade checks. `auth`/`state` were separate commits, so ambiguity after `state` commit remained (retry with same `operation_key` acknowledges). Financial amounts were owner-asserted/local `unverified`, payment was Razorpay/Stripe sandbox HMAC-only (no bank settlement, live blocked). At that checkpoint AI tools were described as stub drafts (`draft_unverified`) with approval required for consequential execution; this wording is historical and is superseded for the active branch by the preview-only, fail-closed behavior above. Health `production_ready` stayed `false` until `docs/PRODUCTION_READINESS.md` 11-item manual sign-off. `pip-audit` placeholder reported clean because `stdlib-only`. Windows ACL and recovery were not verified on Linux. No network, no external secret vault, no `GET /healthz` listener yet.

**Historical Phase 16 re-run instructions (local, no secrets in output; expected totals are from the 2026-11-17 checkpoint):**

```sh
python -m compileall -q ai_earn tests tools
python -m tools.security_check && python -m tools.security_check --audit
python -m unittest discover -s tests -v 2>&1 | tail -n 5  # expect Ran 963 OK (skipped=17) on Linux
python -m ai_earn health --json --with-backups | python -m json.tool
# Windows (clean NTFS checkout):
# .\.venv\Scripts\python.exe -m unittest discover -v  # expect 17 Windows skips on Linux become passes; verify Skipped is not counted as passed
```
