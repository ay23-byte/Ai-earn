# Tasks: Provider-Backed AI Product Factory Journey

**Input**: `spec.md`, `plan.md`, `research.md`, `data-model.md`, `contracts/api.md`  
**Execution policy**: Work in focused reviewable increments on the active Arena branch. Do not switch/create branches; do not merge PRs without owner authorization.

## Phase 1 — Provider call evidence and bounds (US1)

- [x] T001 Add no-call readiness, owner/config/revision-bound consent, provider/model/revision staleness, restart persistence, owner isolation, revocation, and event-time active-consent tests.
- [x] T002 Add migration v40 provider-call event table, SQLite schema validation, migration/backup tests, generated PostgreSQL schema and RLS parity.
- [x] T003 Instrument `ProviderAdapter` with durable call-start and terminal event callbacks, validated usage/correlation metadata, request/response digests, and no raw-content persistence.
- [x] T004 Add owner-scoped readback and interrupted-call reconciliation to `outcome_unknown`; test foreign-owner 404, duplicate events, stale binding and conflicting digest.
- [x] T005 Enforce hard per-generation provider call/output/timeout bounds and count ambiguous outcomes against the budget; verify no silent template/stub fallback. (`tests/test_generation_failure_recovery.py`: total response deadline against a trickling endpoint, oversized answer, exhausted budget. Configured timeouts of 121–600 s, previously refused by the transport, now work.)
- [x] T006 Existing loopback contract tests cover OpenAI-compatible and Ollama request/response usage/failure behavior; they are not live-model proof.

## Phase 2 — Provider-backed bounded repair (US2)

- [x] T007 Add a worker integration test using an actual captured failed `BuildResult` and provider-call evidence; success and append-only attempt outcomes are asserted.
- [x] T008 Implement bounded sanitization/size caps for repair context; the worker test asserts a bearer token is redacted before provider I/O.
- [x] T009 Implement provider repair closed-schema response and full-candidate/path/project validation; the one-file boundary, dependency changes, unsafe imports and permission changes are refused.
- [x] T010 Record each repair provider call, candidate digest, immutable attempt snapshot, refusal and result; rerun affected/full relevant tests after each candidate. (Cancellation and revocation around repair: `tests/test_generation_failure_recovery.py`.)
- [x] T011 Prove timeout, cancellation, worker restart, stale fence, cap exhaustion, and non-repairable failure preserve honest status and prior artifact versions. (`tests/test_generation_failure_recovery.py`; refused repair and attempt cap: `tests/test_generation_live_acceptance.py`.)

## Phase 3 — Owner-confirmed lifecycle to real Chromium (US3/US4)

- [x] T012 Add no-network authenticated readiness disclosure, exact owner/revision/provider/model/config-bound consent, durable v41 grant, pre-request worker/recorder enforcement, and explicit owner revocation.
- [x] T013 Finish dashboard consent acceptance: UI disclosure/confirmation/revocation, persisted status readback, zero provider requests on page load/spec save, a refused consent, and revocation after a restart. (Real Chromium: `tests/test_generation_consent_browser_e2e.py`.)
- [ ] T014 Extend the trusted Chromium harness to execute the exact persisted provider-generated project artifact in an isolated disposable runtime, not a local-template substitute. (Partial: exact-artifact Chromium run is implemented and tested with a fixture provider; a real provider artifact remains.)
- [x] T015 Capture load/navigation/responsive/basic-interaction/runtime/request/browser-failure observations; deny external HTTP(S); bind write/readback to generation, revision, commit and artifact digest. (`test_real_chromium_checks_the_exact_artifact`, `test_report_binds_everything_and_survives_restart`; fixture provider. Generated scripts stay blocked in preview, so script behaviour is not observed.)
- [x] T016 Add actual failure/recovery browser cases, stale package/revision refusal, owner isolation and restart recovery; no source-label-only evidence may pass. (`test_browser_problems_fail_the_run`, `test_replaced_artifact_or_edited_report_is_detected`, `test_other_owner_gets_nothing`, `test_a_label_without_lineage_is_not_provenance`, and the consent browser test.)
- [x] T017 Exercise website and application-shaped approved synthetic specs through configured-provider fixture runs; label fixtures as simulated and keep live-acceptance requirement separate. (SIMULATED: website in `tests/test_generation_browser_e2e.py`, stateful application in `tests/test_generation_consent_browser_e2e.py`.)

## Phase 4 — Live acceptance and completion evidence

- [x] T018 Add an opt-in manual live acceptance command with explicit flag/config/call/output ceilings; verify default refusal before network access and no automatic CI invocation. (`python -m ai_earn generation accept-live`; tested only against a loopback stand-in.)
- [ ] T019 Run full focused suites, Ruff, Mypy configured scopes, compile/security checks, PostgreSQL/RLS and Linux/Windows CI on each exact PR head.
- [ ] T020 Run actual Chromium against a real provider-generated artifact in an authorized environment; if no provider/model/cap is authorized, leave criterion `BLOCKED / UNVERIFIED LIVE` and do not claim completion.
- [ ] T021 Update completion ledger and feature matrix with exact-SHA evidence, explicit provider/Chromium evidence source, remaining gaps and at-least-once boundary.
