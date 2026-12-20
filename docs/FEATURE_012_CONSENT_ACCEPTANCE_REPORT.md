# Feature 012 — Provider Consent Enforcement Increment

**Status:** Consent controls are `IMPLEMENTED_NOT_END_TO_END_VERIFIED`. Overall Feature 012 remains `PARTIALLY_IMPLEMENTED`.

**Source:** branch `arena/5ccc5ae3-ai-earn`, base commit/HEAD at start `36a5d97` (PR #152 merged). The current consent work is uncommitted on that branch; this report describes the local worktree, not a candidate commit or CI result.

## Implemented in this increment

- Added SQLite schema v41 with owner/generation/revision/provider/model/mode binding, opaque provider configuration fingerprint, exact disclosure text/version/digest, consent timestamp, and explicit revocation fields. Migration is backup-first from v40 and generated PostgreSQL DDL/RLS parity includes the table.
- Added authenticated, no-network provider readiness/disclosure on `GET /product-specifications/{id}/generation`. It returns the exact revision, provider/model/configured mode, data scope and destination, disclosure digest, 12-call and 1,024-output-token ceilings, and states that no network probe occurred.
- Require exact `confirmed: true` consent for OpenAI-compatible and Ollama queue acceptance; stale revision, model/provider/config/disclosure mismatch, missing consent, or revoked replay is rejected before enqueue.
- Persist the presented disclosure and grant with the generation; recheck the active grant and provider fingerprint in worker dispatch and transactionally at every durable provider-call start immediately before generation I/O.
- Added explicit owner-scoped `POST /generation/{id}/consent/revoke`. Cancellation also revokes consent. Revocation prevents future requests but cannot recall a request already sent.
- The Product Lifecycle AI queue now accepts the same consent object returned for its exact specification revision; idempotent lifecycle replay re-enters the generation consent gate and refuses revoked consent.
- Removed provider availability probes from generation flow. They would otherwise be untracked network requests outside the durable call limit. No live provider was called during this work.

## Deterministic verification observed

On the local Python 3.11.2 workspace, the combined focused command passed **143 tests, no skips** in 158.065 seconds:

```text
python -m unittest tests.test_generation_provider_consent tests.test_generation_provider_events tests.test_generation_routes tests.test_generation_worker_dispatch tests.test_generation_cancellation tests.test_generation_durability tests.test_state_migration_v40 tests.test_state_migration_v41 tests.test_migration_modules tests.test_pr121_e2e_journeys_and_schema_parity.Phase9SchemaParityAndBackupDRTests.test_latest_sqlite_postgres_schema_and_rls_parity tests.test_generation_provider_wiring tests.test_generation_plan_and_provider tests.test_generation_ai_source tests.test_product_specifications.ProviderConsentDashboardContractTests -v
```

Provider wiring tests that exercise an HTTP transport use an in-process loopback fixture; they are not calls to an actual provider.

Coverage includes missing/stale consent refusal, changed provider config, changed revision hash, explicit and cancellation revocation, idempotent/revoked replay, owner isolation, consent survival after reopening state storage, provider-event call-budget persistence, backup-first migration, generated PostgreSQL schema/RLS inventory, and the existing generation-route regressions. Provider fixtures fail if generation is invoked; tests are deterministic and are not live-provider acceptance.

The earlier 143-test run above predates the final adapter and dashboard edits and is retained as historical evidence only. After those edits, `python -m compileall -q ai_earn tests`, `node --check` on every `dashboard/*.js` file, and `git diff --check` passed. The revalidated focused consent/event/routes/worker/plan/provider-wiring/repair command passed **89 tests, no skips** in 111.568 seconds:

```text
python -m unittest tests.test_generation_provider_consent tests.test_generation_provider_events tests.test_generation_routes tests.test_generation_worker_dispatch tests.test_generation_plan_and_provider tests.test_generation_provider_wiring tests.test_scenario_d_repair_ai_output -v
```

A separate follow-up of the v41/v40/migration-module/dashboard-contract/schema-parity checks passed **9 tests, no skips** in 7.135 seconds. After the Product Lifecycle queue was wired to the consent gate, the latest focused consent/lifecycle/route run passed **61 tests, no skips** in 120.405 seconds; Ruff, compileall, diff checks, and the regular Mypy gate also passed on that working tree. The phase-5 release gate passed locally at schema v41, 92 state tables, 90 RLS tables, 137 required artifacts present, and zero secret-scan offenders; this release-gate result predates the lifecycle queue edits and was not rerun. These are local deterministic results, not exact-commit CI.

## Still open; do not mark complete

- The dashboard now has explicit disclosure, checkbox confirmation, queue-status readback, and revocation controls, but no real-browser test has exercised them. No authenticated Chromium journey covers specification approval → consent → queued generation → generated artifact/preview → owner review/export.
- No provider was called (per owner instruction). Live provider/model/endpoint/retention terms, actual cost, provider-generated artifact, and browser acceptance remain `BLOCKED` pending separate authorization. Deterministic fixture results cannot satisfy those live gates.
- No real PostgreSQL 16/RLS service run, Cloud API/S3/Worker deployment or staging verification, Windows Python 3.11/3.13 run, security review, or exact-PR CI was executed for the v41 increment.
- Existing Feature 012 gaps remain: exact generated-artifact Chromium provenance and end-to-end owner evidence, restart/cancellation/concurrency fault acceptance for worker execution, and full feature QA. See `specs/012-provider-backed-ai-product-factory-generation/tasks.md`.

No deployment, publication, external provider request, paid request, customer contact, commit, push, or merge was performed in this increment.
