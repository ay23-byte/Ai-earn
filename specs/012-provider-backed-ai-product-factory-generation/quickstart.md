# Quickstart — Feature 012

This is a development/acceptance procedure only. It does not provision services or authorize paid/live calls.

## Offline verification (default)

1. Start with a disposable SQLite state and worker store using the existing test fixture.
2. Leave provider environment variables unset. Run the provider, generation, lifecycle and owner browser tests:

   ```sh
   python -m unittest -v tests.test_ai_provider_live tests.test_generation_plan_and_provider tests.test_generation_provider_wiring tests.test_generation_worker_dispatch tests.test_product_lifecycle
   ```

3. Verify tests and staging make zero provider calls without explicit provider configuration and consent. Use the existing `tools/browser_qa` install/lockfile process for actual generated-app Chromium tests.
4. Run lint/type/security and the repository's PostgreSQL/RLS tests using existing documented commands. Do not claim Chromium or live-provider results from a skipped/blocked environment.

## Local Ollama acceptance (operator action)

1. The operator installs/runs Ollama and selects an already available local model. No agent action downloads a model or starts a paid service.
2. Set `AI_EARN_GENERATION_PROVIDER=ollama`, `AI_EARN_GENERATION_MODEL=<operator-selected model>`, and the explicit bounded generation settings documented by the implementation. Ollama endpoints must remain plain HTTP loopback.
3. Start the service and worker with a disposable test database, create/approve a test specification, inspect the readiness disclosure, then explicitly confirm the exact revision.
4. Follow the owner procedure in [`docs/FEATURE_012_LIVE_ACCEPTANCE_READINESS.md`](../../docs/FEATURE_012_LIVE_ACCEPTANCE_READINESS.md). Inspect the exact provider-event hashes/usage, artifact manifest, build/repair history, actual Chromium browser report, and owner-review evidence.
5. Preserve evidence with exact commit SHA and mark model-run facts as provider-reported. Do not publish, deploy, spend, pay, or contact customers.

## OpenAI-compatible live acceptance (separate authorization required)

Requires a separately approved endpoint/model, secure runtime API key, `AI_EARN_LIVE_AI_APPROVED=1`, an explicit command-line approval flag, and an operator-approved hard usage/call ceiling. Default CI never sets these values. Do not place secrets in command history, repository files, URLs, or chat. If any gate/config is missing, the command must exit before making a request and report `BLOCKED`, not skip into a pass.
