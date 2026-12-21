# Feature 012 implementation status

## Current status — PR #154 merged; live provider remains blocked

**Overall status:** `PARTIALLY_IMPLEMENTED`; deterministic acceptance is passed, but Feature 012 is not security-closed, live-provider accepted, or production-ready.

PR [#154](https://github.com/ay23-byte/Ai-earn/pull/154) merged to `main` as `af96fe507ba290308cb42fa6e2837544c303dc56` from tested head `752e2bbae00b59f64850f3d1346d993e3b9f09f2`. Its exact-head workflow passed Linux and Windows Python 3.11/3.13, PostgreSQL 16/RLS, and Cloud API/S3/Worker; deterministic authenticated Chromium build/preview remains fixture-only. The previous `50727708296` run's Windows 3.11 failure is historical and unresolved, while its later Windows 3.13 job and the independent PR exact-head Windows jobs passed.

The independent audit prepared focused fixes for PostgreSQL concurrent 12-call budget admission, consent-revocation/call-start ordering, and ambiguous transport/worker replay handling. They are in [PR #155](https://github.com/ay23-byte/Ai-earn/pull/155). Diagnostic run `50781907487` exposed a test-only assertion mismatch in the revocation-race test: `ProviderCallRecorder.start()` returns its call ID, not the event-kind string. The assertion now checks call-ID format and the DB check verifies the `started` event. Corrected exact-head PostgreSQL 16/RLS and call-cap proof passed on `a8b6e9743bf8ab037681dca1304cefc2efe57e3f` in run `50782702213`; remaining Linux/Windows CI and overall security closure remain pending. Local tests passed, but the added PostgreSQL concurrency/revocation regressions are not verified. Do not mark security closure passed before those gates. Ollama process config is absent; the endpoint was not probed and no model installation was verified. Live provider acceptance is pending explicit owner authorization; production readiness remains pending.

Evidence and the controlled, unexecuted acceptance plan: [`docs/FEATURE_012_SECURITY_LIVE_READINESS.md`](../../docs/FEATURE_012_SECURITY_LIVE_READINESS.md). See also [`docs/FEATURE_012_CONSENT_ACCEPTANCE_REPORT.md`](../../docs/FEATURE_012_CONSENT_ACCEPTANCE_REPORT.md).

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
