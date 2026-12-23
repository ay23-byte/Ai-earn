# Feature 012 — Post-PR #155 independent audit & first-provider readiness

> **Superseded:** PR #156 has merged. See [`FEATURE_012_LIVE_ACCEPTANCE_READINESS.md`](FEATURE_012_LIVE_ACCEPTANCE_READINESS.md) for the current state and owner procedure.

**Assessment:** `PARTIALLY_IMPLEMENTED — NOT READY FOR LIVE AUTHORIZATION`

**Scope / safety boundary:** Code and configuration review only, with deterministic local regression tests. No Ollama endpoint probe, model-list request, model download, provider generation, paid request, deployment, publishing, payment, customer contact, or merge was performed by this audit. Fixture tests are identified separately and are not live-provider evidence.

## 1. Main reconciliation and CI evidence

- Fetched `origin/main`; exact current main is **`695c7d2ad14b4ed7d68c5d068cc906fa31b0b880`**, merge commit for PR #155. PR #155 is `MERGED`; its tested head is **`6d67c02085bb90897f5c935a947b85b07a30a46c`**. Main includes that exact code as its first parent. The current Arena checkout is still on `arena/5ccc5ae3-ai-earn` at `6d67c02` (the merge parent); it was not switched or reset.
- `gh pr list --state open` returned **0 open PRs**. The fetched Actions list showed **0 pending/in-progress runs**. PR #155 exact-head Python run [50857236859](https://github.com/ay23-byte/Ai-earn/actions/runs/50857236859) completed with **6/6 jobs successful**; Cloud/Staging run [50857236853](https://github.com/ay23-byte/Ai-earn/actions/runs/50857236853) had **2/2 build/smoke jobs successful** and its main-only deploy job skipped on the PR.
- Post-merge main Python run [50975987384](https://github.com/ay23-byte/Ai-earn/actions/runs/50975987384) completed with **6/6 jobs successful**, including Linux/Windows Python 3.11/3.13, PostgreSQL 16/RLS and Cloud API/S3/Worker. Main Cloud/Staging run [50975987408](https://github.com/ay23-byte/Ai-earn/actions/runs/50975987408) had Docker build/audit and Compose staging smoke successful. Its staging deploy-hook job also reported `success` on the main push. Whether it sent a remote webhook is **unverified**: the job is configured to send when its secret exists; secret-list access returned 403 and the run log could not be retrieved from the Actions log host. The workflow's old main-push condition therefore could have caused a staging deployment outside this audit. Owner should check the staging provider's deployment history. The candidate change below disables implicit main-push deploy hooks; only a manual `workflow_dispatch` with `deploy_staging: true` will qualify.
- Successful CI jobs include intentional conditional skips: Linux/Python 3.11 and Windows skip the Chromium/accessibility feature steps; those run on Linux/Python 3.13. Windows/Python 3.13 runs the strict Windows Phase 3 gate instead of the ordinary unit-test step. Failure uploads/comments are skipped when there is no failure. These are workflow conditions, not missing top-level PR triggers. No CI job failure or cancellation was observed on the merged baseline.

## 2. Independent implementation audit

### Controls verified in source and existing tests

| Area | Implementation/evidence | Assessment |
|---|---|---|
| Owner / generation / revision binding | `generation/provider_consent.py`: `provider_config_sha256`, `provider_disclosure`, `validate_consent_payload`, `insert_provider_consent`, `assert_active_provider_consent`; `generation/jobs.py:accept_generation`; `generation/worker.py:run_generation_job`. Grant records bind owner, generation, approved revision ID/hash, configured provider/model/mode, opaque config digest, disclosure version/text/digest. Worker and per-call admission recheck it. | Implemented. Deterministic consent, stale-binding, restart and owner-isolation tests pass. |
| Revocation / admission ordering | `generation/provider_events.py:ProviderCallRecorder.start` locks the generation and consent grant during the transaction that commits the `started` event; `generation/provider_consent.py:revoke_provider_consent`; `generation/jobs.py:cancel_generation`. | PostgreSQL 16/RLS and concurrent consent/call tests passed in PR #155 exact-head CI. An already admitted/in-flight request cannot be recalled; this is disclosed. |
| 12-call ceiling | `ProviderCallRecorder.start` serializes on the parent generation row before counting distinct call IDs and inserting durable start evidence. Failed and unknown calls consume their start slot. | PostgreSQL 16 cap proof passed in PR #155 and post-merge main CI. Bound remains 12, unchanged. |
| Ambiguous transport / worker replay | `ai_assistant.py:OllamaProvider._request` and `OpenAICompatibleProvider._request` classify transport exceptions as `ProviderOutcomeUnknownError`; `generation/providers.py:ProviderAdapter._call` records `outcome_unknown`; `generation/worker.py:run_generation_job` settles an orphaned start without dispatching again. | Implemented for interrupted requests with a start but no terminal event; patched-I/O tests verify no resend. A second replay window was found and fixed below. |
| Authentication / RLS | Authenticated workspace routes in `generation/routes.py` use owner IDs; `generation/transactions.py:owner_transaction` binds PostgreSQL owner context. `storage/postgres_schema.py` enables and forces RLS for the generated table set. `tests/test_pr105_postgres_persistence.py` runs with a non-superuser NOBYPASSRLS role and cross-owner assertions. | Exact PR #155 and post-merge PostgreSQL 16/RLS jobs passed. Local PostgreSQL DSNs are absent, so local DB-only tests skip. |
| Secret and sensitive prompt/output handling | `ProviderCallRecorder` persists hashes, bounded usage and sanitized codes; raw prompts/output/keys are not written to event rows. Repair failure context is bounded/redacted in `generation/ai_repair.py`. Provider API key comes from process environment. | Regression-tested, but app-level digests are not signed or tamper-evident against a privileged DB operator. |
| Artifact / preview isolation | `generation/artifacts.py` validates owner namespace, manifest and content hashes; `generation/build.py:build_project` fails closed if execution is not isolated; `product_qa.py:_test_suite` uses Linux user/mount/PID/network namespaces, chroot/read-only mounts, bounded resources and a minimal environment. `generation/preview.py:PreviewSupervisor` uses an isolated network namespace, script-blocking CSP, private copies and bounded lifetime. | Deterministic fixture Chromium test passed against the generated artifact; no real-provider artifact has been built or browsed. |
| Restart persistence | SQLite v40/v41 migrations persist call events and consent; generation and artifacts are read back after reopening in fixture tests. S3/PostgreSQL staging and backup jobs passed. | Deterministic persistence verified; this does not prove a live provider result survives a crash in every workflow window. |
| Generated output parsing | `generation/plan.py:parse_plan` and `generation/ai_generator.py:parse_file_manifest` enforce schemas and downstream bounds/path/import/secret validation. | Duplicate JSON member names were accepted with Python's default last-key-wins behavior despite the Feature 012 strict-JSON contract. Fixed in the candidate with explicit regression tests below. |

### Findings and disposition

**F012-AUD-01 — Medium, confirmed replay/cost risk — fixed in candidate; CI pending.**

- **Affected:** `ai_earn/generation/worker.py:run_generation_job`; supporting evidence at `generation/providers.py:ProviderAdapter._call` and `generation/provider_events.py:ProviderCallRecorder.finish`.
- **Repro:** persist a `started` and `response_received` event for a queued generation, with no build-attempt row, then reclaim/execute its job. Provider response bodies are intentionally not persisted, so the worker cannot resume from the response. Before the fix, the worker started the provider call again. A new test reproduced this: `invoke.assert_not_called()` failed because the fake provider was called once. This is a real duplicate-dispatch risk for non-idempotent or billable endpoints, distinct from the already-fixed orphaned-start/ambiguous-timeout case.
- **Correction:** if a reclaimed job has prior provider evidence but no attempt from which to resume, settle failed without dispatch. If prior provider evidence exists alongside a failed build attempt, do not invoke provider-backed repair again after reclaim; existing deterministic bounded repair may still run. No response bodies are stored and no provider retry is added. This intentionally favors no duplicate request over transparent recovery.
- **Closure test:** `tests.test_generation_worker_dispatch.ProductGenerationWorkerTests.test_reclaimed_job_after_successful_provider_response_does_not_resend`, plus the existing ambiguous-start replay test. The regression failed against pre-fix code and passes after the fix.

**F012-AUD-02 — Medium, confirmed deployment-control gap — fixed in candidate; workflow CI pending.**

- **Affected:** `.github/workflows/cloud_staging.yml:staging-deploy` condition.
- **Evidence:** on `push` to `main`, the old workflow condition allowed the remote staging webhook to run automatically if `STAGING_DEPLOY_WEBHOOK` was configured. The post-merge main workflow job succeeded, but available tooling did not reveal whether that secret was set or whether the hook sent a request. This report does not assert that a deployment did or did not happen.
- **Correction:** remote hook now requires explicit `workflow_dispatch` and `inputs.deploy_staging: true`; normal push/PR CI and Compose smoke cannot deploy. Static regression was added to `tests.test_pr107_deployment_staging`.
- **Owner follow-up:** inspect the configured staging provider's deployment history for the main merge event. No hook was invoked by this audit.

**F012-AUD-03 — Low/Medium, confirmed strict-contract/parser ambiguity — fixed in candidate; CI pending.**

- **Affected:** `ai_earn/generation/plan.py:parse_plan` and `ai_earn/generation/ai_generator.py:parse_file_manifest`.
- **Evidence:** default `json.loads` silently accepted duplicate object keys, so e.g. a duplicate `path` or `title` member used only the final value. This does not by itself escape downstream path/manifest validation, but violates FR-004 strict parsing and makes the model output ambiguous.
- **Correction/tests:** shared duplicate-key rejecting `object_pairs_hook`, translated to safe `PlanError` / `SourceUnavailable`; added duplicate plan-key and duplicate manifest-path-key tests.

**F012-AUD-04 — Medium, external credential-principal consent gap — fixed in candidate; CI pending.**

- **Affected:** `generation/provider_consent.py:provider_config_sha256`; external `AIProviderConfig.api_key` is held in process memory.
- **Evidence:** the previous fingerprint included provider/model/mode/endpoint/policy but excluded API-key identity. Rotating the configured OpenAI-compatible key to another account therefore retained the same consent digest.
- **Correction:** the composite config fingerprint now includes only SHA-256 of a configured key; raw credentials are neither disclosed nor persisted. The fingerprint changes on key rotation.
- **Closure test:** `ProviderConsentRouteTests.test_external_key_rotation_changes_opaque_config_fingerprint` checks digest change and confirms no key text appears in the digest.

**F012-AUD-05 — Low, endpoint-disclosure ambiguity — fixed in candidate; CI pending.**

- **Affected:** `generation/provider_consent.py:_safe_endpoint`, `provider_config_sha256`, `provider_disclosure`.
- **Evidence:** query values had been hidden from disclosure while still affecting endpoint semantics and the config digest. This is not applicable to loopback Ollama, whose constructor already rejects queries, but made external endpoint destinations incomplete to the owner.
- **Correction:** provider base URLs with query parameters are now refused before disclosure/consent. This avoids hidden routing semantics and does not expose query secrets.
- **Closure test:** `ProviderConsentRouteTests.test_provider_endpoint_query_is_refused_before_disclosure` verifies fail-closed behavior without echoing the endpoint value.

**F012-AUD-06 — Medium, live-acceptance/operator workflow incomplete; open.**

- **Affected:** `specs/012-provider-backed-ai-product-factory-generation/spec.md` FR-013; `ai_earn/generation/accept.py`.
- **Evidence:** current `python -m ai_earn.generation.accept` only runs deterministic unittest scenarios and accepts `--json`; there is no `--approve-live` acceptance command. Authenticated generation routes separately require exact durable consent, but no single owner-run live acceptance report currently packages provider identity, cost disclosure, real generated artifact, automated Chromium evidence and owner review.
- **Recommended closure:** implement/document a fail-closed, owner-operated acceptance runner (or complete the dashboard journey) with explicit one-run approval and exact revision/provider bindings. Do not treat deterministic acceptance CLI output as live evidence. This candidate only prepares the plan; it does not add or run a live command.

No unresolved critical or high finding was identified in the reviewed Feature 012 path. Medium follow-ups above are still relevant before commercial release; no production/commercial completion is claimed.

## 3. Local Ollama readiness — inspected without endpoint probes

- Environment presence only (values not printed): `AI_EARN_GENERATION_PROVIDER`, `AI_EARN_GENERATION_MODEL`, `AI_EARN_GENERATION_BASE_URL`, `AI_EARN_LIVE_AI_APPROVED`, and `AI_EARN_LIVE_AI_API_KEY` are all **unset**. Root `.env`, `.env.local`, and `.env.production` are absent; `.env.example` is reference material. No secret values were read or emitted.
- `generation/provider_factory.py:generation_provider_from_env` returns `None` by default; if Ollama is explicitly selected without a model it uses the code fallback tag `llama3.1`. That fallback is **not** installed-model evidence and is not owner-selected.
- `OllamaProvider` uses `/api/chat`, plain-HTTP numeric loopback only, no API key, `stream: false`, and `num_predict: 1024`; response text is limited to 20,000 characters. Feature 012 counts each plan/source/repair call under its durable 12-start budget and requires revision-bound explicit consent even for local Ollama. No availability `info()`/`is_available()` probe is needed in the readiness route.
- A selected model's chat compatibility, quality, license, resource use, and ability to emit the bounded Python WSGI source manifest are **unverified**. Output-token and response-size ceilings remain unchanged; choose a small one-page acceptance scope rather than raising them.
- `docker-compose.staging.yml` does not configure the generation provider for the worker. In a container, `127.0.0.1` points to that container, not a host Ollama daemon. Do not change the endpoint guard to a host address or service DNS. The owner must choose a runtime where the API/worker and Ollama share an approved loopback namespace, or an equivalently isolated topology reviewed before acceptance. The cloud worker also requires owner-configured PostgreSQL and artifact-store settings. No model was listed, downloaded, or started.

## 4. Prepared bounded acceptance scenario — not run

**Owner idea:** “Create a polished, responsive one-page website for a small digital-services business. Present only owner-supplied business name, service descriptions and prices. Include a professional landing/hero, Services and clearly labeled Pricing, About and Contact sections, working in-page navigation, semantic accessible HTML, keyboard-visible focus, responsive mobile layout and reduced-motion support. Contact is informational only; do not collect or transmit data. Do not invent clients, testimonials, awards, credentials, performance metrics, customer results, business history or payment evidence.”

Additional constraints: one static page; Python standard-library WSGI app and existing generated-app test contract; no JS, external fonts/CDNs/images/APIs, analytics, cookies, accounts, payment, email/SMS, tracking, publication, deployment, or customer contact. Use explicit owner-provided facts only. If prices or legal claims are not supplied, render neutral owner-editable placeholders clearly marked “owner review required” rather than fabricating them.

| Gate | Objective acceptance |
|---|---|
| Provider identity/disclosure | Exact owner-selected installed Ollama model tag; readiness reports loopback/local, exact approved revision ID/hash, disclosure version/digest and `network_probe_performed: false`. Owner reviews model license/retention/resource use and exact disclosure. |
| Consent and budget | Explicit persisted consent for exact owner/generation/revision/config/disclosure before enqueue. Exactly two calls expected (plan, source) when successful; use max build attempts 3 (initial + up to two evidence-justified repairs), hence at most four calls in the nominal plan. Hard 12-start ceiling always applies, including failures and unknown outcomes; never replay ambiguous/completed calls automatically. |
| Successful generation | Plan and strict JSON source manifest parse; required WSGI entry and generated unittest exist; all paths, sizes, imports and secret scans pass. No claim is made if output is truncated, malformed or unsupported. |
| Isolated build | Candidate snapshot is persisted with digest before execution; compile and generated tests run only in the existing network-disabled namespace with resource bounds. If isolation cannot run, result is `not_executed`, not pass. Repair only follows actual compile/test failures, never infrastructure skips; preserve every attempt and candidate digest. |
| Network/browser | Real Chromium loads the exact persisted package in isolated preview; zero prohibited external requests, no critical console/page errors, working section links at desktop/mobile viewport, semantic/accessibility assertions pass. Preview CSP blocks scripts; no online resources or actions. Persist browser evidence bound to owner/generation/revision/package digest. Existing fixture browser evidence alone does not satisfy this gate. |
| Artifact/restart | Manifest/content digests verify after state/artifact-store reopen and worker restart; owner-only reads remain enforced; stale digest or cross-owner access refuses. No raw provider prompt/output/key is stored in event history. |
| Owner review | Owner inspects spec, prompt scope, model/config disclosure, call events, files, hashes, build/repair/browser evidence and all neutral placeholders. Review does not approve publishing; release remains separate and out of scope. |

**Disclosure/cost expectation:** approved specification, bounded generation instructions, and—only if a real build/test failure justifies repair—bounded redacted candidate/failure context go to the local Ollama process. Direct hosted API fee is not expected for a local model; compute, power, storage and any owner-initiated model download costs are possible. Model/license fees are unknown until the owner chooses a model. No exact model or specification hash exists yet; neither may be guessed or copied from fixture evidence.

## 5. Owner-only setup and acceptance command outline (do not execute now)

This is a preparation checklist, **not authorization**. The current checkout does not include a dedicated `--approve-live` runner, and this audit must stop before the provider call. The owner must first pick the runtime topology and model. For a host-local topology where the API and worker share the host's loopback and already have owner-approved PostgreSQL/artifact-store environment configured, the owner may use this configuration template in both processes:

```sh
# Owner selects an exact tag already installed and license-reviewed.
ollama list
export AI_EARN_GENERATION_PROVIDER=ollama
export AI_EARN_GENERATION_MODEL='<owner-selected exact installed model tag>'
export AI_EARN_GENERATION_BASE_URL='http://127.0.0.1:11434'
unset AI_EARN_LIVE_AI_APPROVED
unset AI_EARN_LIVE_AI_API_KEY

# Separate terminals, same approved process environment and configured backend:
python -m ai_earn.cloud_api serve
python -m ai_earn.worker
```

`ollama list` is an owner-run local command only; it was not executed here. The two service commands will fail closed unless the cloud PostgreSQL and artifact-store environment is valid. Do not put credentials in this document, URLs, shell history or chat. Do not run generic provider doctor/availability diagnostics for this gate; use the authenticated readiness route because generic `describe_generation_provider()` may probe.

Then, only after separate explicit owner authorization:

1. In the authenticated dashboard create the idea/specification, enter only owner-supplied facts, review generated fit and revision, acknowledge/approve the exact revision.
2. Open `GET /api/v1/workspace/product-specifications/{specification_id}/generation`; verify model, loopback destination, hash, `network_probe_performed: false`, call/token ceilings and complete disclosure.
3. Owner explicitly confirms that exact disclosure in the dashboard consent flow. Queue once with a fresh idempotency key; do not replay after a timeout. A timed-out request is `outcome_unknown` and requires owner inspection rather than another call.
4. Inspect `GET /api/v1/workspace/generation/{generation_id}/provider-events` and status/files endpoints. Run the exact-artifact Chromium QA, inspect preview, restart/read back state/artifacts, and complete owner review. Keep the source strictly fixture-free when recording live evidence.
5. Stop without publishing/deploying. A separate owner authorization and release gate would be required for any consequential action.

A normal deterministic validation command such as `python -m ai_earn.generation.accept --json` is explicitly **not** a live-provider acceptance command.

## 6. Candidate fixes and verification

Candidate changes on the current Arena branch:

- close the completed-response worker-replay window without storing raw model outputs or retrying;
- reject duplicate JSON keys in provider plan/source manifests;
- require explicit manual workflow dispatch for staging deployment hooks;
- bind external-provider consent fingerprints to API-key rotation without retaining key material;
- refuse provider base URLs with query parameters before disclosure or consent;
- add regression tests and keep this report/ledger evidence current.

Local evidence after the replay fix (all provider I/O was an in-process fake or patched):

- `python -m unittest tests.test_generation_provider_consent tests.test_generation_provider_events tests.test_generation_provider_wiring tests.test_generation_worker_dispatch tests.test_generation_routes tests.test_generation_browser_e2e tests.test_generation_artifacts tests.test_generation_attempt_cap tests.test_pr105_postgres_persistence tests.test_generation_plan_and_provider tests.test_generation_ai_source` — **154 run, 148 passed, 6 skipped, 0 failed**. This includes both new duplicate-key parser tests and worker completed-response replay regression. Authenticated Chromium actually ran and passed with the deterministic in-process provider fixture; it reported three persisted artifacts, build `passed`, state `ready` after restart, HTTP 200, scripts blocked, zero external requests and cross-owner 404s. It is not live-provider evidence. Six PostgreSQL-specific cases skipped because no disposable local PostgreSQL DSN is configured.
- `python -m unittest tests.test_pr107_deployment_staging` — **8 run, 7 passed, 1 skipped, 0 failed**. The skip requires PostgreSQL configuration; this test group asserts the new manual-only deploy condition. After adding external key-rotation/query endpoint guards, `python -m unittest tests.test_generation_provider_consent tests.test_generation_provider_events tests.test_generation_provider_wiring` passed **35 tests, no skips**. `python -m tools.security_check`, Python compilation and `git diff --check` passed. Ruff and Mypy are not installed locally; no result is claimed for them.
- Exact-head candidate CI on `21df7dab33b5529383366609615a32752a663dff`: Cloud/Staging run [51016631070](https://github.com/ay23-byte/Ai-earn/actions/runs/51016631070) completed successfully (Docker build/security audit and Compose staging smoke/failover/PITR checks passed; the main-only deploy hook did not run). In Python run [51016630097](https://github.com/ay23-byte/Ai-earn/actions/runs/51016630097), PostgreSQL 16/RLS including the generation-cap proof and Cloud API/S3/Worker gates have passed; Linux/Python 3.11 passed; Linux/Python 3.13 and both Windows jobs were still running at the latest check. Linux/Python 3.13 deterministic browser acceptance steps passed, but that fixture evidence is not live-provider acceptance. Prior PR #155 CI is historical baseline only.
- No full repository test discovery, live provider test, paid request, deployment, publishing, customer contact, or production certification is claimed.

**Release/readiness decision:** No critical/high finding was observed in the inspected controls. Candidate fixes now also bind external key rotation and reject hidden endpoint-query semantics; current-candidate CI remains pending. Provider-reported model attestation and full owner/browser review remain open. Local Ollama is unconfigured, its model is unknown, the deployment topology is unresolved, and no dedicated live-provider acceptance runner/report exists. Feature 012 is **not ready for live authorization** and is not commercially complete.
