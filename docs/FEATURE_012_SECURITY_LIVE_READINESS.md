# Feature 012 — Security Closure & Live Provider Readiness

**Evidence baseline:** `main` merge commit `af96fe507ba290308cb42fa6e2837544c303dc56` (PR #154). Focused security fixes are under review in [PR #155](https://github.com/ay23-byte/Ai-earn/pull/155). On tested code SHA `a8b6e9743bf8ab037681dca1304cefc2efe57e3f`, PostgreSQL run [50782702213](https://github.com/ay23-byte/Ai-earn/actions/runs/50782702213) passed, but exact-head push rerun [50783373833](https://github.com/ay23-byte/Ai-earn/actions/runs/50783373833) on docs-only SHA `21afa9123127f9cf38bf299d85cf811ae65d0278` exposed a second flaky test expectation: `test_postgres_contention_reports_a_retryable_condition` assumed a concurrent burst always fills its cap. Under PostgreSQL unique-key contention, losers must retry in a fresh transaction and need not reserve capacity. The test now allows a bounded underfilled burst, then explicitly retries into remaining capacity and verifies the full-cap refusal. This test correction awaits exact-head CI; the concurrency and revocation security behavior is not yet closed.

## Executive status

| Gate | Status | Evidence / boundary |
|---|---|---|
| Deterministic generation + build + isolated Chromium preview | **PASSED** | PR #154 E2E on exact PR head `752e2bbae00b59f64850f3d1346d993e3b9f09f2`: fixture provider only; three artifacts, persisted `ready` after restart, Chromium HTTP 200, CSP scripts blocked, zero external requests, owner isolation 404, unauthenticated 401. Not live-provider evidence. |
| PR #154 platform / database CI | **PASSED** | Run `50742750016` completed successfully on the PR head: Linux Python 3.11/3.13, Windows Python 3.11/3.13, PostgreSQL 16/RLS, Cloud API/S3/Worker. Docker/dependency audit and disposable Compose smoke passed in run `50742749960`; main-only deployment hook skipped. PR #154 merged as `af96fe5`. |
| Independent security review | **POSTGRES TEST FIX APPLIED; EXACT-HEAD RERUN PENDING** | A rerun surfaced a flaky test assertion that expected a concurrent attempt-cap burst to fill all available slots, although unique-conflict losers may abort and explicitly retry later. The test now verifies the ceiling, retries remaining capacity in a fresh transaction, and then checks cap refusal. The corrected assertion has not yet passed PostgreSQL CI. |
| Local Ollama configuration | **NOT CONFIGURED / NOT PROBED** | No relevant process environment variables or root `.env` declarations were present. No Ollama endpoint request was made. The exact installed model is unknown. |
| Live provider acceptance | **PENDING OWNER AUTHORIZATION** | No provider call, Ollama probe, model download, or paid request was made. Deterministic fixtures remain separate. |
| Production/commercial readiness | **PENDING** | No deployment, publishing, customer contact, or production sign-off. Feature 012 is not release-approved. |

The earlier post-merge run `50727708296` had a Windows Python 3.11 test failure. Its later completed Windows Python 3.13 job passed; the first run's overall conclusion remains failure. The independent PR #154 exact-head run above passed both Windows versions, so the merged PR has green platform evidence; the original failure's root cause remains undiagnosed and its log was unavailable.

## Security audit — reviewed controls and findings

### Controls present in merged PR #154

- **Consent/revision/config:** readiness is authenticated and does not call provider availability methods; consent requires the exact current approved revision ID/hash, provider/model/mode, configuration fingerprint and disclosure version/digest. Queue replay checks persisted consent, and workers recheck binding and consent before provider-call admission. Stale/missing/revoked grants are refused.
- **Authentication and owner scope:** generation routes resolve the authenticated owner; PostgreSQL RLS is forced and tested with a NOBYPASSRLS application role. Cross-owner generation/artifact/status/preview reads return 404 in tests.
- **Provider evidence and secrets:** call starts precede I/O; event history returns request/response hashes, bounded usage and sanitized codes, not raw prompts, outputs, credentials or exception text. API credentials are read from process environment and not persisted by this generation adapter. Evidence is application-level, not a signed/externally attested provider receipt; a privileged database operator could alter rows.
- **Generated output and repair:** source manifests have path, size, import and secret checks; generated projects execute in the isolated build/preview boundary. Provider repair is gated on actual test/compile failure evidence, redacts common secret forms, changes one existing non-test Python file and is revalidated. Infrastructure/unexecuted failures do not justify AI repair.
- **Artifact and preview:** artifacts are content-hash checked and owner-namespaced; files are served as text; preview materializes a private per-generation copy and uses sandbox/CSP isolation. The real-Chromium acceptance was deterministic fixture-only.

### Confirmed gaps and focused fixes in PR #155 (open; PostgreSQL gate failed, diagnosis pending)

1. **Concurrent call-budget admission on PostgreSQL.** The merged implementation counted started calls then inserted a new start without serializing on the generation. Concurrent transactions near 12 could both see the last slot under READ COMMITTED and exceed the ceiling. The follow-up locks the owner-scoped generation row before counting; SQLite already serializes writes. Added a PostgreSQL concurrency assertion (11 existing calls, two concurrent admissions, exactly one accepted, total exactly 12) plus SQLite concurrency coverage.
2. **Revocation versus call-admission race.** Consent was checked without locking the grant row, so a concurrent revocation could race with a not-yet-recorded call start. The follow-up takes a transaction-scoped lock on the consent row during provider-call admission, ordering the durable start marker against revocation. This defines the marker as the admission boundary: a call admitted before a completed revocation may already be in flight and cannot be recalled; later starts must fail. PostgreSQL race assertion is added but awaits CI.
3. **Ambiguous transport/recovery.** Network transport exceptions were recorded as ordinary `failed`, although a timeout can occur after the request reached Ollama/OpenAI. A worker reclaim could also repeat a call with only a `started` event. The follow-up records transport uncertainty as `outcome_unknown`, reconciles interrupted starts, and settles the job without automatically resending that request. A 12-call budget remains in force; unknown starts consume a slot. Transport tests patch I/O and open no sockets; a worker replay test asserts no second provider invocation.

Local follow-up evidence: the malicious-input/artifact/preview/provider-consent/events/worker/routes/authenticated-Chromium group passed **133 tests, no skips**; its Chromium run used only the deterministic in-process fixture. The final transport-classification and existing live-provider contract tests passed a separate **22-test** group (all I/O was local fixture or patched; no Ollama endpoint was touched). Ruff, Python compilation, `git diff --check`, regular Mypy (253 source files), and the repository's two strict Mypy scopes (63 and 30 files) passed. Locally configured PostgreSQL DSNs remain unavailable, so the PostgreSQL-specific cases are skipped locally. PostgreSQL run `50782702213` passed the prior candidate, but push rerun `50783373833` failed one attempt-cap concurrency assertion (`stored=1`, `cap=2`). The assertion incorrectly required a contended burst to fill every slot; corrected code now tests the cap invariant and fresh-transaction retry. Exact-head PostgreSQL CI is required before claiming these changes verified.

### Remaining audit limitations / gates

- Dashboard checkbox/revocation UX still needs an authenticated real-browser review; the merged browser test covers API acceptance, not the full owner consent UI and final review/export journey.
- Provider-call hashes prove consistency of the application-recorded digest, not that the remote service received or generated those bytes. There is no provider-signed receipt or external tamper-evident audit sink.
- Worker restart, cancellation and call-budget behavior has deterministic coverage, but no real provider fault-injection run is authorized. Human review of disclosure wording and retention terms remains required for the selected local model.
- No external pentest or production environment sign-off is claimed.

## Local Ollama configuration — safe inspection

The app reads provider selection from process environment; `.env.example` is reference-only and is not auto-loaded. At inspection, all of `AI_EARN_GENERATION_PROVIDER`, `AI_EARN_GENERATION_MODEL`, `AI_EARN_GENERATION_BASE_URL`, `AI_EARN_LIVE_AI_APPROVED`, and `AI_EARN_LIVE_AI_API_KEY` were unset, and no matching declarations were found in root `.env` files. No values or credentials were printed. No endpoint was probed.

The existing Ollama adapter speaks Ollama `/api/chat`, sends the configured model tag, constrains Ollama to plain-HTTP numeric loopback, and requests at most 1,024 output tokens. It accepts configured model identifiers up to 128 characters; this confirms protocol/config support, **not** that a model is installed or compatible on the owner's machine. `llama3.1` is only the code's fallback model name when Ollama is selected without a model; it is not verified as installed or owner-approved. Python provider transport uses the standard library; there is no additional Python Ollama SDK requirement. The Ollama application/service and any selected model must be installed by the owner.

### Owner setup instructions (do not execute until separately authorized)

1. Owner selects and installs an Ollama model and checks its license, local resource needs, and data-retention behavior. No agent downloads a model or starts Ollama.
2. In the intended app/worker process environment set `AI_EARN_GENERATION_PROVIDER=ollama` and `AI_EARN_GENERATION_MODEL=<exact locally installed model tag>`. Optionally set `AI_EARN_GENERATION_BASE_URL=http://127.0.0.1:11434`; otherwise the adapter uses that loopback default. Do not use a hostname, remote address, URL credentials, query, or non-loopback endpoint.
3. Keep `AI_EARN_LIVE_AI_APPROVED` and `AI_EARN_LIVE_AI_API_KEY` unset for Local Ollama; they are not needed by this adapter. Do not put secrets in `.env`, shell history, URLs, or chat.
4. Start the application and worker only after owner approval. Do **not** run `describe_generation_provider()` or the generic provider doctor for readiness: those diagnostics may call `is_available()` and probe the endpoint. Use the authenticated Feature 012 readiness route, which discloses configuration without probing.
5. Review the exact revision and disclosure, then explicitly consent in the owner flow. Authorization for this run is still pending; this document does not provide it.

## Controlled acceptance scenario — prepared, not executed

**Proposed idea:** “Build a responsive public website for a small Lucknow tutoring studio that explains class offerings and teaching approach, lists schedules and contact hours, and accepts a non-sensitive enquiry form. No student accounts, student records, payments, email/SMS sending, analytics, external research, or publication.”

The owner must submit the idea, review/edit the exact generated specification, approve its fit/revision, inspect the exact model/destination/data disclosure, and separately authorize provider use. The revision ID and SHA-256 are **not yet available**: no specification was created or approved in this audit. The report must record the exact persisted revision hash immediately before consent; never use a placeholder or fixture hash as acceptance evidence.

| Planned limit / cost | Value |
|---|---|
| Provider/model | Local Ollama; exact model tag **owner-selected and unconfigured** |
| Endpoint | Loopback only; default `http://127.0.0.1:11434`; endpoint was not probed |
| Specification hash | **Pending exact owner-reviewed persisted revision** |
| Expected calls | 2 (plan + source) if the generated project passes without repair |
| Bounded normal case | Set `max_repair_attempts=3` (three total build attempts: initial plus at most two repairs): at most 4 calls (plan + source + two evidence-justified repairs) |
| Absolute system ceiling | 12 started calls per generation, including failed and outcome-unknown starts; no automatic retry after ambiguous outcome |
| Output limit | 1,024 output tokens per call; token accounting is provider-reported where available |
| Direct provider charges | No hosted API fee for local Ollama; local compute, electricity, storage and any owner-initiated model-download bandwidth/resource costs remain possible. No model/license cost is assumed. |

**Acceptance evidence criteria:** (1) exact owner-approved specification ID/hash; (2) readiness response and disclosure digest show the owner-selected model, loopback destination, scope, and 12-call/1,024-token limits; (3) explicit consent is persisted against that revision/config; (4) provider-event ledger records only hashes/bounded usage and has no raw prompt/output/secret; unknown outcome remains unknown and is not retried automatically; (5) generated tree passes path/import/size/secret validation; (6) isolated build and generated tests pass; repair runs only for actual test/compile failure, is bounded and preserves prior artifacts/attempt evidence; (7) a real Chromium QA run exercises the exact persisted artifact, with no external requests, blocked scripts, owner-only artifact access and isolated preview; (8) owner reviews final files, hashes, build/repair and provider-call evidence. A failure remains a failure; no publish/deploy/payment/customer contact is in scope.

## Authorization boundary

No endpoint probe, provider generation, model download, external paid request, deployment, publication, customer contact, payment, or merge was performed or authorized. Live provider acceptance and production readiness remain pending owner authorization and all code/CI/human gates.
