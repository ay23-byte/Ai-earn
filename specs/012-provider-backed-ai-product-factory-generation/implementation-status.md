# Feature 012 implementation status

## Current status — live-acceptance command implemented; live provider remains blocked

**Overall status:** `PARTIALLY_IMPLEMENTED`. **No live-provider acceptance has occurred.**

PR #156 merged to `main` at `3d559b4e16fbc69ba678809a5bbf10ac11bcbce0`, and its post-merge CI passed. The owner-operated acceptance command, scenario-driven Chromium check and durable report are implemented and tested against a loopback stand-in. The requirement matrix, owner procedure, limits and exact evidence are in [`docs/FEATURE_012_LIVE_ACCEPTANCE_READINESS.md`](../../docs/FEATURE_012_LIVE_ACCEPTANCE_READINESS.md).

## Historical status — PR #156 candidate (superseded)

**Overall status:** `PARTIALLY_IMPLEMENTED`; deterministic acceptance is passed, but Feature 012 is not commercially complete or live-provider accepted.

PR [#155](https://github.com/ay23-byte/Ai-earn/pull/155) is merged to main at `695c7d2ad14b4ed7d68c5d068cc906fa31b0b880`; tested PR head `6d67c02085bb90897f5c935a947b85b07a30a46c`. Exact-head Python run `50857236859` passed 6/6 jobs; Cloud/Staging run `50857236853` passed Docker build and Compose smoke (2/2 jobs). Post-merge main Python and Cloud/Staging runs `50975987384` and `50975987408` also completed successfully. These CI results do not constitute real-provider acceptance.

A fresh independent audit is in [`docs/FEATURE_012_POST_PR155_AUDIT.md`](../../docs/FEATURE_012_POST_PR155_AUDIT.md). The current PR #156 candidate addresses replay after a durable successful provider response but before the build-attempt row, implicit main-push staging deploy hooks, duplicate JSON keys, external API-key rotation consent binding, and hidden endpoint query semantics. On exact candidate SHA `21df7dab33b5529383366609615a32752a663dff`, Cloud/Staging run [51016631070](https://github.com/ay23-byte/Ai-earn/actions/runs/51016631070) passed. Python run [51016630097](https://github.com/ay23-byte/Ai-earn/actions/runs/51016630097) passed Linux/Python 3.11, PostgreSQL 16/RLS, and Cloud API/S3/Worker gates; Linux/Python 3.13 and both Windows jobs were still running at last check. Provider-reported model identity and the absence of a dedicated Feature 012 live-acceptance runner remain documented concerns.

Ollama provider/model/base URL settings are unset in the inspected process, root `.env` files are absent, and no endpoint or model-list probe was made. Code has a `llama3.1` fallback only; the installed model and compatibility are unknown. Local Ollama requires API and worker processes to share the approved loopback namespace; the staging Compose worker does not wire this provider configuration. Live generation remains pending separate owner authorization, and commercial/production readiness remains pending.

**Historical PR #152 candidate snapshot:** branch `arena/5ccc5ae3-ai-earn`, code commit `b646e832c0bb872c81eca0219c58f8c7167d0e64`, follow-up evidence commit `e8bb5bed187fc6eb3199661992d040bee040b22e`. PR #152 has since merged at `36a5d97`. The exact-PR checks then observed on head `e8bb5be` included PostgreSQL 16 integration/RLS, Cloud API/S3/Worker, Docker build/dependency audit, and Compose staging smoke; four Python matrix jobs were pending at that time and the main-only staging deployment hook was skipped. Those historical checks do not verify the new v41 consent increment.

**Historical PR #152 candidate snapshot:** branch `arena/5ccc5ae3-ai-earn`, code commit `b646e832c0bb872c81eca0219c58f8c7167d0e64`, follow-up evidence commit `e8bb5bed187fc6eb3199661992d040bee040b22e`. PR #152 has since merged at `36a5d97`. The exact-PR checks then observed on head `e8bb5be` included PostgreSQL 16 integration/RLS, Cloud API/S3/Worker, Docker build/dependency audit, and Compose staging smoke; four Python matrix jobs were pending at that time and the main-only staging deployment hook was skipped. Those historical checks do not verify the new v41 consent increment.

## Historical PR #152 implementation (merged; evidence from the pre-consent increment)

- SQLite schema v40 provider-call evidence table; backup-first migration, structural checks, generated PostgreSQL DDL/RLS parity and owner-scoped history endpoint.
- Provider adapter writes a durable `started` event before provider I/O and a response/failure event afterward. Prompts and response bodies are hashed and not stored; usage/correlation fields are bounded. Unfinished calls on a settled generation read as `outcome_unknown`.
- A hard 12-distinct-call-per-generation evidence guard; the test proves started-but-unsettled calls consume the budget.
- Provider-backed repair for actual isolated test/compile failures only. It receives capped/redacted failure context and a bounded source file, can replace one existing non-test Python file, uses strict JSON, preserves the file set, passes project validation and the existing repair permission gate, snapshots the candidate before rerunning, and does not silently fall back to a deterministic recipe.
- Phase-5 schema parity expectations moved from v39/90/88 to v40/91/89. Contract and regression tests retain Feature 004’s base route inventory while explicitly documenting the provider evidence extension.

## Locally observed verification

- A combined focused suite spanning generation routes/provider wiring/durability/worker, provider wire/evidence tests, bounded repair, lifecycle, AI tool controls, v38-v40 migrations, PostgreSQL schema parity, release bundle, and phase-5 closure passed **130 tests in 195.3 seconds** (no skips).
- An additional 100-test focused run covered provider wire/evidence, actual-failure provider repair, output redaction, call-budget exhaustion, route isolation, migrations, parity, generated-app schema parity, release bundle and phase-5 closure: **100 passed in 152.3 seconds**.
- A schema-version follow-up suite passed **64 tests, 1 skipped** in 145.3 seconds. The sole skip is the existing E2E test because FastAPI/httpx are not installed; it was not reported as passed.
- Feature 012's code and regression tests were added to both the phase-5 required-artifact gate and critical release bundle (160 artifacts). The phase-5 gate passes with all **132** required artifacts present and schema parity v40 / 91 state tables / 89 RLS tables.
- `python -m compileall` for changed Python modules and `git diff --check` passed. Ruff/Mypy are not installed in this checkout; no result is claimed for either.
- No actual configured provider service, real generated-product Chromium journey, owner lifecycle-consent flow, Windows CI, PostgreSQL server/RLS integration, deployment, or live-provider acceptance was executed here. Mock/loopback tests do not count as live acceptance.

## Still open / explicit blockers

- External provider consent is not yet separately captured and durably bound to provider/config disclosure and exact revision; exact-revision acknowledgement and explicit generation initiation exist, but do not substitute for the specified disclosure-consent contract.
- The Feature 012 owner-confirmed lifecycle-to-generated-artifact Chromium bridge, authenticated browser evidence write/readback bound to lifecycle/revision/package digest, and website + application live-provider acceptance remain unimplemented/unverified.
- Extend hard budget/timeout/output acceptance against worker restart, ambiguous timeout, concurrent/stale leases and provider wire limits; add explicit refusal/candidate digest reconciliation tests.
- Execute authorized live-provider acceptance only after the owner configures provider/model/endpoint/retention/call-output limits and separately approves the external call. Until then mark `BLOCKED / UNVERIFIED LIVE`; do not claim provider-backed browser success.
