# Implementation Plan: Provider-Backed AI Product Factory Journey

**Branch**: `arena/5ccc5ae3-ai-earn` (fixed active Arena branch) | **Date**: 2026-12-19 | **Spec**: [spec.md](spec.md)

## Summary

Bridge—not rebuild—the merged provider adapter, AI source generator, durable generation worker, Product Factory lifecycle, sandbox, artifact store, and owner Chromium/review paths. Close the measured gaps: durable redacted provider-call evidence, true provider-backed repair from bounded failure evidence, an owner-consented lifecycle-to-generated-artifact browser journey, and an opt-in live acceptance procedure. Existing code remains authoritative for revisions, fit approval, queue leases, artifact receipts, isolation, and release approval.

## Technical Context

**Language/version**: Python 3.11+; CI matrix includes Python 3.11/3.13 on Linux/Windows.  
**Primary dependencies**: Existing stdlib HTTP/provider stack, SQLite/PostgreSQL adapters, existing pinned Node/Chromium QA harness; no new runtime dependency planned.  
**Storage**: SQLite migration v40 for provider-call events and v41 for durable owner/revision/provider-bound consent; generated PostgreSQL schema/RLS parity; existing ArtifactStore for write-once project versions.
**Testing**: `unittest`; existing provider wire tests, generation/lifecycle suites, PostgreSQL integration, and pinned Chromium harness.  
**Target platform**: Linux and Windows service/test paths; generated-code execution fails closed when the Linux namespace sandbox is unavailable. Chromium-generated-app QA is Linux-only unless existing supported tooling proves otherwise.  
**Project type**: Python service, durable worker, owner dashboard, browser QA.  
**Performance/resource limits**: Reuse 30-second default / 60-second max provider request bound, existing 2 MiB HTTP response bound, existing project/file limits, 75-second sandbox test limit; add explicit per-run call and repair ceilings without increasing these defaults.  
**Scope**: Product Factory provider journey for existing validated Python project format; website and application acceptance inputs; no production actions.

## Evidence-based design

### Existing pieces to reuse

- `ProviderBase`, `OllamaProvider`, `OpenAICompatibleProvider`, `live_ai_approved`, `generation_provider_from_env`.
- `ProviderAdapter`, `draft_plan`, `generate_source`, `validate_project`.
- `accept_generation`, `claim_and_run`, `CloudWorker`, `run_generation_job`, `bounded_repair` and attempt snapshots.
- Lifecycle v39 `queue_generation(engine="ai")`, `_reconcile_generation`, `prepare_preview`, owner approval, owner-scoped evidence.
- P1.2 durable artifact effects, `GeneratedArtifacts`, `GeneratedAttemptArtifacts`, digest verification, leases/heartbeat/fencing.
- Existing actual Chromium tools under `tools/browser_qa/` and generated app browser tests; extend a precise harness boundary rather than introducing a second browser stack.

### New/changed seams

1. Add provider-call event evidence with durable pre-call/start and terminal events, owner/generation/revision bindings, request/response digests, stage, trusted configured identity, bounded validated usage, and unknown outcomes. Keep raw prompts/output out of storage.
2. Instrument adapter calls through an injected evidence sink so provider details are not embedded in generation JSON or inferred from model text. Pass provider usage through a validated contract.
3. Add provider-backed repair strategy in the worker. Build failure output is reduced/redacted/capped; repair outputs are full candidates or a closed patch schema, validated by existing project/test/permission gates. The database attempt cap remains the authority.
4. Add v41 durable per-generation disclosure/consent binding and no-network authenticated readiness. Recheck the active grant and provider-configuration fingerprint inside the recorder immediately before every provider request; explicitly revoke on owner action/cancellation. Keep process-level live approval + key guard.
5. Connect the existing Chromium QA runner to the exact generated artifact version via a private temporary export/runtime interface; persist browser observations only through existing authenticated binding checks. No caller-provided source label may grant pass status.
6. Add an opt-in live acceptance entry point that uses already configured secrets only, requires explicit flag/guard, never runs in ordinary CI, enforces configured call/output ceiling, and emits redacted exact-SHA evidence.

## Constitution Check

- **No invented capability**: passes; work is limited to gaps observed by source inspection and ledger.
- **Owner-scoped access/RLS**: required for provider evidence table and API; no bypass through worker or browser runner.
- **Approval-first**: live/external provider call requires visible owner confirmation plus existing runtime live approval; no release/publish/deploy/pay/customer contact.
- **Fail-closed isolation**: generated code executes only in existing sandbox; browser app runtime is disposable and network-denied except owner-controlled local test routes.
- **No weakened tests/skips**: acceptance negative cases are additive; unavailable environment is a truthful BLOCKED result.
- **No new runtime dependencies**: reuse current stack and pinned browser QA tooling.

## Data and transaction design

- Add migration **v40** only if source review confirms an existing table cannot represent append-only call events without overloading unrelated records. Proposed `product_generation_provider_events`: immutable event ID, owner ID, generation ID, approved revision ID/hash, generation attempt number/stage, provider call ID, event kind (`started`, `response_received`, `failed`, `outcome_unknown`), timestamp, safe provider/model/mode fields, request/response SHA-256, bounded usage JSON, typed error code, safe correlation ID. Include FK/uniqueness and owner index; add to generated PostgreSQL schema and RLS table set.
- Pre-call event is persisted before opening a provider connection. Final event persistence follows result. A crash without terminal event is reconciled to `outcome_unknown`; replay uses a new call ID and preserves the earlier event. No exactly-once call guarantee.
- Artifact versions remain in `ArtifactStore`; provider events link to generated candidate/attempt digests but do not copy raw source or prompt.
- Lifecycle table need not be duplicated. Existing `generation_id`, approved revision binding, lifecycle events, attempt digests, and package digest remain the source of truth.

## Implementation increments (PR-sized)

1. **Increment A — provider call evidence and hard bounds**: event schema/SQLite+Postgres parity/RLS; adapter telemetry; route owner-scoped readback; no external calls by default; unit, restart, tamper, and provider wire tests. Keep external live test off.
2. **Increment B — provider-backed bounded repair**: bounded/redacted failure evidence prompt and strict repair manifest; append-only candidate versions and attempt history; actual provider call budget; rerun isolated tests; preserve deterministic CSS repair only as explicitly named fallback selected by owner/config—not silent downgrade. Add failure/recovery tests.
3. **Increment C — consented lifecycle and generated-app Chromium QA**: owner-visible provider/config disclosure and explicit queue confirmation; bridge exact immutable generated package to current Chromium runtime; persist/read back exact-bound browser evidence; test owner isolation, stale digests, runtime errors, failed/external requests.
4. **Increment D — live acceptance and release evidence**: opt-in command/docs and exact-SHA acceptance record. Execute only after owner separately configures/authorizes a provider and hard usage cap. No CI live calls. If unavailable, ledger status remains `BLOCKED / UNVERIFIED LIVE`.

Each increment should be a focused PR on the active feature branch. The Arena session only permits this current branch; do not create/switch to another branch. PRs are not merged without explicit owner authorization.

## Verification strategy

- Test-first for new persistence, consent, failure, repair, cancellation, and browser binding behavior.
- Run relevant unit and integration modules per increment, Ruff, configured regular/strict Mypy, compilation, security checks, and `git diff --check`.
- Run applicable PostgreSQL 16/RLS and Cloud API/S3/Worker jobs; confirm explicit Windows CI matrix outcomes.
- Run existing Chromium suite and new actual-generated-artifact journey where isolation/browser prerequisites exist. It is not a pass if mocked, skipped, or run against the deterministic template path.
- Live provider acceptance is a separately authorized manual gate, not a standard test. Never claim completion from a loopback fake server, mock provider, or documentation.

## Risks / mitigations

- Provider call may have succeeded after client timeout: record `outcome_unknown`, count it against budget, do not auto-retry unless an explicit safe policy allows it.
- Repair prompt may echo generated secrets or hostile logs: sanitize and cap evidence, exclude env/headers, treat all project/test output as untrusted, and never persist raw prompt.
- A browser observation could be fabricated: capture it in trusted test runner and bind artifact digest; user-submitted source label alone cannot grant passing state.
- SQLite/PostgreSQL/RLS migration drift: generate Postgres schema from migration chain and test actual RLS isolation.
- No owner-configured provider: implement and test safe refusal, but leave live-generation definition-of-done explicitly blocked rather than making a fake pass.
