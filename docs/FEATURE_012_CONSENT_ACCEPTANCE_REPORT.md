# Feature 012 — Provider Consent Enforcement Increment

**Status:** Consent controls remain implemented. Deterministic authenticated generation-to-artifact-to-real-Chromium-preview acceptance is `VERIFIED` on merged PR #154 (fixture provider only); PR #154's PostgreSQL 16/NOBYPASSRLS and Linux/Windows matrix passed on its exact head. Overall Feature 012 remains `PARTIALLY_IMPLEMENTED`: Local Ollama is not configured or probed; live-provider acceptance, dashboard consent/revocation browser UX and owner review/export remain outstanding. A follow-up audit found call-budget concurrency and ambiguous-retry/revocation ordering gaps; focused fixes are under review in [PR #155](https://github.com/ay23-byte/Ai-earn/pull/155). Diagnostic run [50781907487](https://github.com/ay23-byte/Ai-earn/actions/runs/50781907487) found a test-only assertion mismatch: `ProviderCallRecorder.start()` returns a call ID, not `started`; the assertion now checks the ID format. Corrected exact-head run [50782702213](https://github.com/ay23-byte/Ai-earn/actions/runs/50782702213) passed PostgreSQL 16/NOBYPASSRLS, including the call-budget proof step, on `a8b6e9743bf8ab037681dca1304cefc2efe57e3f`. Remaining platform checks and overall security closure are still pending. See [`FEATURE_012_SECURITY_LIVE_READINESS.md`](FEATURE_012_SECURITY_LIVE_READINESS.md).

**Source:** PR [#154](https://github.com/ay23-byte/Ai-earn/pull/154) merged to `main` at `af96fe507ba290308cb42fa6e2837544c303dc56`; tested PR head `752e2bbae00b59f64850f3d1346d993e3b9f09f2`. The unaudited follow-up changes are not part of that merged SHA until their separate PR is reviewed and merged.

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

## PostgreSQL 16/RLS — passed on exact PR head; follow-up regressions pending

`RealPostgresRLSIsolationTests` exercises Feature 012 through authenticated `WorkspaceAPI` on PostgreSQL 16 using the configured `NOBYPASSRLS`, non-superuser application role: v41 schema version, consent-bound generation acceptance, queue row, persistence after a fresh connection, forced RLS, cross-owner visibility/update denial, owner-only artifact retrieval and foreign-owner 404. The deterministic provider fixture fails if invoked.

The gate passed on PR #154 exact head `752e2bbae00b59f64850f3d1346d993e3b9f09f2`, workflow run `50742750016`, job `156581539338`. The same exact-head run passed Linux and Windows Python 3.11/3.13 and Cloud API/S3/Worker. Local PostgreSQL DSNs remain unavailable, so this is remote CI evidence, not a local DB run. The security audit has since added PostgreSQL call-budget concurrency and revocation-ordering assertions; they have not yet run against PostgreSQL and must pass on the follow-up exact SHA before security closure.

The Python workflow invokes the authenticated browser acceptance on Linux/Python 3.13 with pinned browser tooling. A runner that cannot provide the required namespace emits an explicit skip and does not create build/preview evidence; a skip is not a pass.

## Still blocked; do not mark Feature 012 complete

- No external or local provider was contacted. Live provider/model/endpoint/retention terms, cost, provider-generated artifact, and live browser acceptance remain `PENDING OWNER AUTHORIZATION`. The synthetic fixture is not a substitute.
- The browser journey covers authenticated generation API consent and actual product preview, but not the dashboard consent/revocation UI or full owner review/export flow.
- The merged PR #154 PostgreSQL 16/RLS and Windows/Linux matrix results are recorded above. New PostgreSQL call-budget/revocation race assertions in the focused security follow-up are not yet CI-verified.
- The separate historical run `50727708296` ended with Windows Python 3.11 unit-test failure; Windows Python 3.13 later passed. PR #154 exact-head CI independently passed both Windows versions. The earlier 3.11 failure's cause remains undiagnosed because its log could not be retrieved.
- Worker restart, cancellation, and concurrent-call fault acceptance remains bounded and deterministic only; live provider fault acceptance and full owner QA remain open. See `specs/012-provider-backed-ai-product-factory-generation/tasks.md` and [`FEATURE_012_SECURITY_LIVE_READINESS.md`](FEATURE_012_SECURITY_LIVE_READINESS.md).

PR #154 was merged. No deployment, publication, provider request, paid request, customer contact, or payment was performed. No follow-up PR has yet been merged.
