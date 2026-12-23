# Tasks: Provider-Backed AI Product Factory Journey

**Input**: `spec.md`, `plan.md`, `research.md`, `data-model.md`, `contracts/api.md`  
**Execution policy**: Work in focused reviewable increments on the active Arena branch. Do not switch/create branches; do not merge PRs without owner authorization.

## Phase 1 — Provider call evidence and bounds (US1)

- [x] T001 Add no-call readiness, owner/config/revision-bound consent, provider/model/revision staleness, restart persistence, owner isolation, revocation, and event-time active-consent tests.
- [x] T002 Add migration v40 provider-call event table, SQLite schema validation, migration/backup tests, generated PostgreSQL schema and RLS parity.
- [x] T003 Instrument `ProviderAdapter` with durable call-start and terminal event callbacks, validated usage/correlation metadata, request/response digests, and no raw-content persistence.
- [x] T004 Add owner-scoped readback and interrupted-call reconciliation to `outcome_unknown`; test foreign-owner 404, duplicate events, stale binding and conflicting digest.
- [ ] T005 Enforce hard per-generation provider call/output/timeout bounds and count ambiguous outcomes against the budget; verify no silent template/stub fallback. (Partial: per-generation call-count guard and existing transport response/time limits; additional adversarial budget/timeout acceptance remains.)
- [x] T006 Existing loopback contract tests cover OpenAI-compatible and Ollama request/response usage/failure behavior; they are not live-model proof.

## Phase 2 — Provider-backed bounded repair (US2)

- [x] T007 Add a worker integration test using an actual captured failed `BuildResult` and provider-call evidence; success and append-only attempt outcomes are asserted.
- [x] T008 Implement bounded sanitization/size caps for repair context; the worker test asserts a bearer token is redacted before provider I/O.
- [x] T009 Implement provider repair closed-schema response and full-candidate/path/project validation; the one-file boundary, dependency changes, unsafe imports and permission changes are refused.
- [ ] T010 Record each repair provider call, candidate digest, immutable attempt snapshot, refusal and result; rerun affected/full relevant tests after each candidate. (Partial: call event, attempt candidate snapshot and build result are persisted; refusal reasons and the call-to-candidate digest link are now recorded and tested; cancellation during repair needs additional tests.)
- [ ] T011 Prove timeout, cancellation, worker restart, stale fence, cap exhaustion, and non-repairable failure preserve honest status and prior artifact versions.

## Phase 3 — Owner-confirmed lifecycle to real Chromium (US3/US4)

- [x] T012 Add no-network authenticated readiness disclosure, exact owner/revision/provider/model/config-bound consent, durable v41 grant, pre-request worker/recorder enforcement, and explicit owner revocation.
- [ ] T013 Finish dashboard consent acceptance: UI disclosure/confirmation/revocation and persisted status readback are implemented; still prove through authenticated browser that page load/spec save cause zero provider requests and that errors/restarts are handled.
- [ ] T014 Extend the trusted Chromium harness to execute the exact persisted provider-generated project artifact in an isolated disposable runtime, not a local-template substitute. (Partial: exact-artifact Chromium run is implemented and tested with a fixture provider; a real provider artifact remains.)
- [ ] T015 Capture load/navigation/responsive/basic-interaction/runtime/request/browser-failure observations; deny external HTTP(S); bind write/readback to generation, lifecycle, revision and package digest.
- [ ] T016 Add actual failure/recovery browser cases, stale package/revision refusal, owner isolation and restart recovery; no source-label-only evidence may pass.
- [ ] T017 Exercise website and application-shaped approved synthetic specs through configured-provider fixture runs; label fixtures as simulated and keep live-acceptance requirement separate.

## Phase 4 — Live acceptance and completion evidence

- [x] T018 Add an opt-in manual live acceptance command with explicit flag/config/call/output ceilings; verify default refusal before network access and no automatic CI invocation. (`python -m ai_earn generation accept-live`; tested only against a loopback stand-in.)
- [ ] T019 Run full focused suites, Ruff, Mypy configured scopes, compile/security checks, PostgreSQL/RLS and Linux/Windows CI on each exact PR head.
- [ ] T020 Run actual Chromium against a real provider-generated artifact in an authorized environment; if no provider/model/cap is authorized, leave criterion `BLOCKED / UNVERIFIED LIVE` and do not claim completion.
- [ ] T021 Update completion ledger and feature matrix with exact-SHA evidence, explicit provider/Chromium evidence source, remaining gaps and at-least-once boundary.
