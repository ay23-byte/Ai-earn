# Feature 012 — Provider Consent Enforcement Increment

**Status:** Consent controls remain implemented. Deterministic authenticated generation-to-artifact-to-real-Chromium-preview acceptance is `VERIFIED_LOCALLY`; the new PostgreSQL 16/NOBYPASSRLS consent/generation/artifact assertions passed on PR candidate `ec1748c3b6fe2b867fcecd3f1a9bf433bb78023f`. Overall Feature 012 remains `PARTIALLY_IMPLEMENTED` because live-provider acceptance and owner-dashboard consent UX/review-export remain outstanding.

**Source:** branch `arena/5ccc5ae3-ai-earn`, based on merged main commit `b344b287fc32ee925ea83982248c181232f2e9ac`; focused review is open in PR [#154](https://github.com/ay23-byte/Ai-earn/pull/154). This report records local verification and does not claim exact-head CI until the PR checks complete.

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

## New deterministic authenticated acceptance — verified locally

Added `tests/test_generation_browser_e2e.py` and the pinned real-Chromium driver `tools/browser_qa/generation_preview_chromium.mjs`. This is an HTTP-level real-app test, not a mocked route or local-template-only exercise. It authenticates two owners against the local Earn OS HTTP server, obtains consent disclosure for the exact approved revision/hash, accepts a generation, runs the durable worker and actual isolated build, reopens the state database and server, then inspects persisted lifecycle and owner-scoped artifacts. Chromium loads the actual authenticated `/generation/{id}/preview` endpoint and verifies the generated product title/content, in-page navigation, strict preview CSP, and zero external requests.

Most recent observed browser result (synthetic IDs/hashes omitted here):

```json
{
  "result": "passed",
  "evidence_scope": "deterministic in-process provider fixture; not live-provider acceptance",
  "persisted_status_after_restart": "ready",
  "build_outcome": "passed",
  "artifact_count": 3,
  "unauthenticated": "401 authentication_required",
  "owner_isolation": "other owner received 404 for status, files, artifact, preview",
  "chromium": {
    "result": "passed",
    "preview_isolation": "linux-user-net-mount-namespace",
    "http_status": 200,
    "title": "Northstar Tutor Studio",
    "navigation": ["#features", "#pricing"],
    "scripts_blocked": true,
    "external_requests": 0
  }
}
```

The test asserts exactly two fake-provider invocations (`plan`, `source`); the test provider has no network transport and all responses are fixed fixtures. Its consent/provider-call rows are test data only and must not be represented as evidence of an OpenAI request or live-provider acceptance. Provider-event API evidence is limited to hashes and redacted metadata (no prompt/output body); the test also verifies a durable owner-attributed `product_generation_ready` audit row. No credentials, prompts, generated source, or provider responses are written to the report.

Generation state, queue, worker attempt, cancellation, provider consent, provider-call evidence, and generation route transactions now bind the PostgreSQL transaction-local owner context before touching RLS-protected tables. This closes an RLS gap in generation paths rather than weakening policies.

The local acceptance was run with the actual Linux user/network/PID preview namespace and real Chromium from `tools/browser_qa` dependencies. After the owner-binding and audit changes, this focused suite passed **121 tests, no skips**, in 230.835 seconds:

```text
python -m unittest tests.test_generation_provider_consent tests.test_generation_provider_events tests.test_generation_routes tests.test_generation_worker_dispatch tests.test_generation_cancellation tests.test_generation_durability tests.test_generation_acceptance tests.test_state_migration_v41 tests.test_migration_modules tests.test_pr121_e2e_journeys_and_schema_parity.Phase9SchemaParityAndBackupDRTests.test_latest_sqlite_postgres_schema_and_rls_parity tests.test_generation_browser_e2e -v
```

Local checks also passed: `python -m compileall -q ai_earn/generation tests/test_generation_browser_e2e.py tests/test_pr105_postgres_persistence.py`, Ruff on changed Python modules/tests, regular `.venv/bin/mypy` across 253 source files, `node --check tools/browser_qa/generation_preview_chromium.mjs`, and `git diff --check`. An exploratory strict mypy run across the generation modules is not clean because of existing transitive errors in `windows_security.py`, `generation/build.py`, `opportunities.py`, and `ai_assistant.py`; after removing an obsolete ignore in the changed repair module, it reported no errors in the changed files themselves.

## PostgreSQL 16/RLS — passed on PR candidate

Extended `RealPostgresRLSIsolationTests` to exercise Feature 012 through the authenticated `WorkspaceAPI` on PostgreSQL 16 using the configured `NOBYPASSRLS`, non-superuser application role: v41 schema version, real consent-bound generation acceptance, queued worker row, consent/generation persistence via a fresh connection, forced RLS policies, cross-tenant row invisibility/denied updates, owner-only artifact retrieval, and 404 for a different owner. The deterministic provider fixture raises if invoked.

This new test passed in PR #154's PostgreSQL 16/RLS job on head `ec1748c3b6fe2b867fcecd3f1a9bf433bb78023f`: workflow run `50742245134`, job `156579930087` (completed successfully in 1m13s). Local PostgreSQL DSNs remain unavailable, so this is remote CI evidence, not a local database run. The remaining PR matrix jobs are tracked on GitHub; this result is specific to the recorded candidate SHA.

The Python workflow now invokes the authenticated browser acceptance directly on Linux/Python 3.13 after installing pinned browser tooling. If a runner refuses the required namespaces, the test emits an explicit skip explaining that no build/preview evidence was made; a skip is not a pass.

## Still blocked; do not mark Feature 012 complete

- No external or local provider was contacted. Live provider/model/endpoint/retention terms, cost, provider-generated artifact, and live browser acceptance remain `BLOCKED` until separately authorized. The synthetic fixture is not a substitute.
- The browser journey covers authenticated generation API consent and actual product preview, but not the dashboard consent checkbox/revocation UX or the full owner review/export flow.
- PostgreSQL 16/NOBYPASSRLS assertions passed on candidate `ec1748c3b6fe2b867fcecd3f1a9bf433bb78023f`; any subsequent source change requires rerunning the gate. PR #154's remaining Python/Windows/Docker checks were still in progress at this report update.
- Windows post-merge run `50727708296` remains unresolved at this report revision: Python 3.11 Windows unit tests failed and Python 3.13 Windows was still in progress; the 3.11 artifact log could not be downloaded from the restricted blob host. This is distinct from exact-candidate CI.
- Restart/cancellation/concurrency fault acceptance beyond existing deterministic tests and full feature QA remain open. See `specs/012-provider-backed-ai-product-factory-generation/tasks.md`.

No deployment, publication, external provider request, paid request, customer contact, or merge was performed. No PR has been merged.
