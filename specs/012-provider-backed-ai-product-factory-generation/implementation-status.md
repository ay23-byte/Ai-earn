# Feature 012 implementation status

**Candidate:** active branch `arena/5ccc5ae3-ai-earn`, code commit `b646e832c0bb872c81eca0219c58f8c7167d0e64`, PR [#152](https://github.com/ay23-byte/Ai-earn/pull/152) open against `main`. The follow-up evidence note is committed as `e8bb5bed187fc6eb3199661992d040bee040b22e`. Exact-PR checks observed on head `e8bb5be`: PostgreSQL 16 integration/RLS, Cloud API/S3/Worker, Docker build/dependency audit, and Compose staging smoke passed; the four Python matrix jobs were pending at last check, and the main-only staging deployment hook was skipped.

## Completed locally in this increment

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
