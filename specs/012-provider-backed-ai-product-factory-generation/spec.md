# Feature Specification: Provider-Backed AI Product Factory Journey

**Feature ID:** 012 — next after merged Features 010–011  
**Status:** Approved by the requesting owner for implementation; live-provider acceptance remains opt-in and externally gated  
**Date:** 2026-12-19  
**Branch:** `arena/5ccc5ae3-ai-earn` (active Arena branch; do not switch branches)  
**Scope:** Bridge existing real provider generation, durable Product Factory lifecycle, isolated build/repair, generated-product browser QA, and owner review. Do not recreate the existing generator, worker, lifecycle, artifact store, or browser harness.

## 1. Problem and evidence-based outcome

The repository already contains real Ollama and OpenAI-compatible providers, a structured plan/source generator, strict project validation, a durable generation worker, isolated build tests, bounded repair, versioned/hash-checked artifacts, a running isolated preview, and the durable owner-scoped lifecycle through preview and release approval. Features 010–011 add dashboard build and exact-bound owner-review/export journeys. Local real-Chromium tests already exercise deterministic generated applications and Product Factory owner journeys.

The remaining gap is the **provider-backed evidence chain**, not a replacement factory:

1. `ProviderAdapter._call()` currently discards provider usage and response metadata; durable generation history cannot show what provider calls actually occurred or bind them to the approved revision and resulting artifact.
2. The generation worker's repair path currently uses only the deterministic allow-listed CSS recipe; it does not ask the configured provider to repair a failed generated project using bounded build/test failure evidence.
3. Real Chromium evidence exists for local-template Product Factory jobs, but no automated owner journey binds a genuinely provider-generated artifact to browser observations and subsequent owner review.
4. No live-provider acceptance run is recorded. Configured provider support, loopback wire tests, mocked providers, and template output are not evidence that the full live workflow has run.

**Outcome:** An owner can explicitly authorize generation against an exact approved specification revision using configured Ollama or OpenAI-compatible provider settings. The durable system records redacted call/usage evidence and artifact lineage, tests and boundedly repairs the actual generated application, runs Chromium against that same generated artifact, and presents the exact evidence for owner review. Existing approval, tenant-isolation, sandbox, cancellation, lease-recovery, artifact-integrity, and no-consequential-action controls remain authoritative.

## 2. Existing implementation to reuse (no duplication)

- Provider/configuration and live-call guard: `ai_earn/ai_assistant.py`, `ai_earn/generation/provider_factory.py`, `ai_earn/generation/providers.py`.
- Structured plan/source generation and validation: `ai_earn/generation/plan.py`, `ai_earn/generation/ai_generator.py`, `ai_earn/generation/validation.py`.
- Durable jobs, cancellation, retries, worker lease/heartbeat/recovery: `ai_earn/generation/jobs.py`, `ai_earn/generation/worker.py`, `ai_earn/worker/cloud_worker.py`.
- Build, current deterministic bounded repair, immutable attempt/artifact snapshots: `ai_earn/generation/build.py`, `ai_earn/generation/repair.py`, `ai_earn/generation/attempts.py`, `ai_earn/generation/artifacts.py`.
- Product lifecycle and exact-revision approval/recovery: `ai_earn/product_lifecycle.py` and schema v39.
- Product QA, isolated preview, Chromium harness, owner review/export: `ai_earn/product_qa.py`, `ai_earn/generation/preview.py`, `tools/browser_qa/`, Features 009–011.
- P1.2 prepared/accepted artifact-effect receipt and write-once digest reconciliation are merged on main by PR #151. Delivery is at-least-once, not exactly-once.

## 3. Scope

### In scope

- Preserve and exercise the existing Ollama and OpenAI-compatible adapters; no silent provider/template/stub fallback.
- Explicit owner confirmation before a configured external/live provider call; show provider, model/config label, data disclosure, bounded call/repair limits, and configured mode. Local Ollama remains explicit and loopback-only.
- Durable, owner-scoped provider-call event evidence: generation/revision binding, stage (plan/source/repair), configured provider/model/mode, request/response digests, validated usage when reported, safe correlation metadata, outcome, and timestamps. Never store credentials, raw prompts, raw model output, or sensitive failure logs in this evidence.
- Enforce bounded provider call, timeout, response size, output-token/usage, and retry/repair budgets; ambiguous timeouts remain outcome-unknown and are not treated as proof that no provider work occurred.
- Provider-backed bounded repair using the actual failed build/test evidence and current generated files. Revalidate the complete candidate; forbid weakening/deleting tests, dependency changes, permission/network widening, unsafe paths, or host execution. Persist every repair candidate/version and rerun affected tests before any state advances.
- Bind generated files, test/build outcomes, repair history, provider evidence, package digest, real Chromium observations, and owner review to the same owner, generation, lifecycle, approved revision, and artifact digest.
- Website and application outputs supported by the existing validated project format; acceptance must exercise at least one website-shaped and one application-shaped product, with local Ollama or configured OpenAI-compatible provider as selected by runtime config.
- Real headless Chromium browser QA against the generated app actually produced for the test journey—not a template, static preview fixture, or claimed source label. Observe load, navigation, responsive layout, basic interaction, console/page errors, and failed/external requests. Browser evidence remains technical evidence, not sale approval.
- An opt-in live acceptance command that is disabled by default, refuses unless explicit live approval and provider configuration are present, applies a hard configured call/output ceiling, and records redacted exact-SHA evidence. CI/staging use deterministic providers and make zero external AI calls.

### Out of scope

- Replacing `ProductFactory`, Feature 004 generation, Feature 009 Chromium tooling, Feature 010 dashboard build, Feature 011 owner review/export, or P1.2 recovery.
- Automatic provider selection/fallback, open-ended agents/tools, arbitrary dependencies, provider-controlled network access, or provider-generated host commands.
- Paid service provisioning, production deployment, publication, payments, customer contact, destructive operations, or any action without separate owner approval.
- Claiming production readiness, factual/legal/IP/accessibility compliance, sales, earnings, or exactly-once provider calls/effects.

## 4. User stories

### US1 — Authorize and inspect a real provider run (P1)

As an owner, I can see exactly which configured provider/model and bounded data/call policy will be used, approve the exact revision and external-call disclosure, and inspect sanitized evidence of every provider call.

### US2 — Build and repair provider-authored website/application projects (P1)

As an owner, I can receive validated source authored by the selected real provider, have it built in the existing isolated runner, and allow a small number of evidence-based provider repair attempts without weakening checks or hiding failed attempts.

### US3 — Verify the same generated artifact in a real browser (P1)

As an owner, I can inspect real Chromium observations against the exact generated artifact, see build/runtime/navigation/responsive/interaction failures, and read back evidence bound to the matching generation and specification revision.

### US4 — Recover and review safely (P1)

As an owner, I can restart/retry/cancel/recover the durable job without losing attempt history or artifact versions, and separately review/approve release preparation only after exact-bound passing evidence. AI cannot publish/deploy/spend/contact customers/pay.

## 5. Functional requirements

- **FR-001 Explicit configuration and consent:** No provider call occurs from page load, specification save, disclosure/readiness, or test setup. The authenticated readiness response shows the exact owner-approved revision, configured provider/model/runtime mode, processing destination/data scope, disclosure digest, 12-call ceiling, and 1,024-output-token ceiling without probing the provider. External OpenAI-compatible and loopback-only Ollama requests require explicit owner confirmation bound to the exact generation, provider/config fingerprint, revision ID/hash, and disclosure version/digest. Consent is durably persisted before enqueue, rechecked before each provider request (including after restart), and may be revoked explicitly or by cancellation. Runtime live approval and credentials remain separate and must still be enforced.
- **FR-002 Exact binding:** Provider work is bound to owner, lifecycle, specification, approved revision ID/hash, product family, generation ID, and idempotency key. Stale or cross-owner bindings fail before dispatch.
- **FR-003 No downgrade:** Missing/unavailable/disabled providers, invalid configuration, timeouts, rate limits, malformed output, and budget exhaustion yield explicit non-success outcomes. Never replace a failed real provider call with template, stub, cache, or fabricated evidence.
- **FR-004 Structured output:** Use the current plan and file-manifest schemas. Enforce strict JSON parsing including duplicate-key rejection, file/path/size/import/dependency limits, and website/application acceptance. Provider output remains untrusted and unverified.
- **FR-005 Bounded calls:** Apply a hard per-run provider-call ceiling, provider request timeout, response byte/character limits, model output-token ceiling where supported, and at most the configured repair count. Count plan, source, and repair calls. Retry only explicitly safe transport failures; an ambiguous timeout is outcome-unknown and consumes its budget.
- **FR-006 Durable provider evidence:** Record a durable call-start event before sending and a terminal response/failure/unknown event afterward. Persist no key, auth header, raw prompt, raw response, or unredacted logs. Usage and provider/request IDs are marked provider-reported or unavailable, never independently verified. Evidence is owner-readable and RLS-protected.
- **FR-007 Provider-authored repair:** When an isolated build/test actually fails, send only bounded, redacted failure evidence and the current validated candidate to the configured provider. The response must be a complete bounded candidate or an explicit patch accepted by a closed contract. Revalidate it, retain immutable attempt/version digests, and rerun the relevant tests. If no safe repair is available, preserve the failure and stop at the cap. No test weakening or unjustified skips.
- **FR-008 Build and artifact integrity:** Execute only in the existing isolated runner; unavailable isolation is `not_executed`/unverified. Persist write-once versions and SHA-256 manifests. Reconciliation after duplicate delivery checks digests and refuses conflicts; no exactly-once claim.
- **FR-009 Real generated-app browser QA:** Run pinned local Chromium against the actual generated project version in an isolated temporary runtime. Verify app load, reachable navigation, responsive viewport behavior, at least one safe interaction, console/page failures, request failures, and external-request blocking. Bind observations to exact owner/generation/lifecycle/revision/package digest. Do not accept a source label as proof of execution.
- **FR-010 Distinct evidence states:** Preserve separate provider, validation, build, repair, browser-QA, preview, owner-review, and release-preparation states. Provider success or test fixture success cannot imply product verification, owner approval, or sale readiness.
- **FR-011 Durable owner-scoped lifecycle:** Reuse lifecycle state/recovery. Every transition is durable and idempotent; worker restart, expired lease, cancellation, and stale fencing preserve event order and artifact versions. PostgreSQL RLS and SQLite ownership checks cover new evidence.
- **FR-012 Review and approval:** Owner can retrieve exact call evidence, attempt/repair history, QA/browser report, and package digest. Release preparation approval remains separate and explicit. No external consequential action occurs.
- **FR-013 Live acceptance:** Standard tests/CI/staging make zero external provider calls. A manual acceptance command requires an explicit `--approve-live` flag plus exact provider/model configuration and environment guard, refuses paid OpenAI calls unless a separate operator-approved cap/config is present, and produces redacted evidence. No command provisions credentials or changes production settings.

## 6. Acceptance criteria

1. **No-call default:** tests, staging, spec saves, and unauthorised requests produce zero provider requests; standard tests assert this.
2. **Consent and binding:** missing consent, stale revision, missing fit acknowledgement/spec approval, wrong owner, or provider-config mismatch refuses before provider dispatch.
3. **Real wire provider contract:** configured Ollama and OpenAI-compatible adapters perform actual HTTP calls when explicitly enabled; response usage/identity are truthfully captured; transport, timeout, malformed, oversized, and rate-limit failures are durable and never downgrade to template/stub.
4. **Provider-derived project:** for both website and application acceptance inputs, the provider response changes generated output or its response/artifact lineage digest; output passes strict manifest validation and is not a template-only package.
5. **Isolated build and bounded repair:** initial build/test failure is preserved; repair prompt contains only the bounded failure evidence; repair cannot change tests/dependencies/permissions/network policy; each candidate has its own digest; affected tests rerun; cap exhaustion stays failed/unverified.
6. **Browser proof:** real Chromium launches the exact persisted provider-generated artifact, completes the specified observations, blocks external HTTP(S), catches injected actual runtime/navigation failures, and persists/readbacks evidence bound to the same package/revision. No mocked browser result is accepted as a pass.
7. **Recovery:** fault injection across provider response, artifact persistence, lease expiry, browser evidence persistence, worker restart, cancellation, and stale completion shows durable recoverable states and no digest overwrite. Delivery is reported as at-least-once.
8. **Owner review:** owner can inspect all evidence and explicitly approve release preparation; wrong-owner access is 404. No publish/deploy/payment/customer-contact path is called.
9. **Cross-platform/security:** relevant Linux/Windows Python 3.11/3.13, PostgreSQL/RLS, Cloud API/S3/Worker, Docker/staging, lint/type/security and exact-SHA checks pass; environment-dependent sandbox/Chromium limits are reported, never promoted to success.
10. **Live acceptance boundary:** only a separately authorized and configured real-provider run can satisfy the live-provider criterion. If no provider is configured/authorized, report that criterion as BLOCKED; mocks, local templates, loopback transport tests, and provider-reported metadata are not substitutes.

## 7. Non-functional, security, and approval constraints

- Preserve tenant isolation, PostgreSQL RLS, secure storage, SSRF checks, strict TLS for public endpoints, loopback-only local Ollama, CSRF, idempotency, emergency stop, and existing host-execution boundaries.
- Minimize provider data; show what leaves the service; retain digests and bounded metadata rather than raw prompts/output. Failure evidence must be redacted and size-capped before sending to repair.
- Default off for live providers. No API keys in repository, state, URLs, logs, test fixtures, generated archives, or chat.
- Work on the active Arena branch only. Implementation should be delivered in focused, reviewable increments; do not merge any PR without owner authorization.
- Do not pay, provision, deploy, publish, contact customers, or activate payments.

## 8. Verification and honest limits

Evidence layers must be named accurately: unit/contract fake provider, real loopback HTTP contract server, configured local Ollama, configured OpenAI-compatible live endpoint, actual generated-app Chromium, CI platform matrix, disposable PostgreSQL/MinIO staging. One layer never impersonates another. The completion ledger records exact SHA and observed output; pending or unavailable checks remain pending/blocked.

No live provider or external paid-service call is authorized by writing this specification. The live acceptance scenario is an explicit operator action and remains incomplete until separately configured and authorized.
