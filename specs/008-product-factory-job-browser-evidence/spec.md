# Feature Specification: Product Factory Per-Job Browser QA Evidence Binding and Readback

- **Feature Branch**: `arena/47701250-ai-earn`
- **Created**: 2026-12-11
- **Status**: Local slice implemented and tested; full P1.1 remains open
- **Input**: [`docs/PROJECT_COMPLETION_PROMPT.md`](../../docs/PROJECT_COMPLETION_PROMPT.md), mission P1.1 — authenticated Product Factory owner browser evidence.

## Scope

Add an authenticated write/read contract for Product Factory browser-QA observations. A write must carry the exact specification revision ID/hash and package SHA-256 that the owner saw before collecting observations. The server validates those values against the owner-authorized job, its immutable specification binding, and its verified package before attaching the observations to that job's persisted QA report. A read returns the observations only while the stored job/revision/package binding still matches the current owner-authorized record.

This increment reuses `product_jobs.qa_report_json`; it adds no database table or migration. The dashboard sends the binding returned by the existing Product QA preview and verifies a subsequent readback before showing success. Regression evidence uses a disposable synthetic owner/job/package and synthetic browser observations; it validates API persistence and isolation, not a real Chromium observation of that Product Factory job.

## User Story 1 — Persist and retrieve observations for the exact owner job (Priority: P1)

An authenticated owner submits browser-QA observations for a Product Factory job after collecting them against its preview. The persisted result is bound to that exact job, approved specification revision, and verified package digest. The owner can retrieve the same observations later, including after constructing a new API service instance. A different owner cannot read or write them, and stale binding values are refused without recording observations.

**Why this priority**: The current write route derives binding values only at submission time and has no dedicated evidence readback. An observation collected against an older preview could otherwise be attached to the job's later current package without the request identifying the captured revision or digest.

**Independent Test**: Build a disposable, synthetic website job with temporary SQLite and no live provider. Submit six synthetic browser observations with the exact revision ID/hash and package SHA-256. Read the persisted record through a fresh API instance and assert all identifiers and observation values. Confirm omitted binding, stale revision ID/hash or package digest, and a second owner's access are refused, leaving the owner's result unchanged.

## Acceptance Scenarios

1. **Given** an authenticated owner has a Product Factory job with server QA and a verified package, **when** they submit observations with the exact job path, approved revision ID/hash, and package digest, **then** the evidence is persisted on that job and a later owner GET returns those same binding values and observations.
2. **Given** the owner submits a missing or stale revision/package binding, **when** the write is attempted, **then** the API refuses it and no browser evidence is persisted or overwritten.
3. **Given** a different authenticated owner requests the same job's browser-QA endpoint, **when** they read or write, **then** the API returns an indistinguishable not-found response.
4. **Given** persisted evidence exists, **when** its job, approved revision, QA report, or package digest no longer agrees with the current server-verified record, **then** readback fails closed instead of presenting stale observations as current.
5. **Given** an authenticated owner requests readback before any browser evidence has been recorded, **when** the job is found, **then** the API returns `evidence: null`.

## Out of Scope

- A real Chromium owner journey that collects observations from the Product Factory UI and generated application; the new test submits clearly synthetic fixtures only.
- Full authenticated specification-to-build/QA/preview/review/export acceptance, generated-app runtime execution, or any approval/release action.
- The remaining negative matrix for actual browser failures, failed requests, wrong-owner package access outside this endpoint, and provider provenance.
- Live provider, external HTTP(S), production deployment, marketplace publication, human accessibility acceptance, or commercial validation.
- Feature 006 exact-candidate CI and PR gates; no claim of P1.1 completion.

## Requirements

- **FR-001**: `POST .../factory/jobs/{job_id}/browser-qa` MUST require the exact specification revision ID, specification revision hash, and package SHA-256 supplied by the caller, in addition to bounded checks/screenshots fields.
- **FR-002**: The write MUST derive owner identity from the authenticated session and the job ID from the route. It MUST NOT accept or trust a caller-supplied owner ID.
- **FR-003**: Before any QA mutation, the service MUST compare the supplied revision ID/hash with the job's owner-scoped immutable binding and the supplied package digest with the server-verified package digest. A mismatch MUST be refused without replacing or recording browser observations.
- **FR-004**: Persisted review metadata MUST include the exact job ID, revision ID/hash, package digest, and acceptance hash alongside the checks.
- **FR-005**: `GET .../factory/jobs/{job_id}/browser-qa` MUST be owner-scoped and MUST return either `evidence: null` or the stored observations with their binding identifiers.
- **FR-006**: Before returning stored observations, the service MUST re-check job ownership, approved revision binding, QA-report consistency, and current package digest. Unbound or stale records MUST fail closed.
- **FR-007**: The dashboard MUST submit the binding from the Product QA preview and verify that a subsequent GET reads back the exact job/revision/package and submitted observation values before reporting success.
- **FR-008**: Tests MUST use synthetic data, temporary local state, and no live provider or external HTTP(S). Their synthetic observation values MUST NOT be described as actual Chromium evidence.

## Assumptions and Limits

- `product_jobs.qa_report_json` is the existing authoritative per-job persistence boundary; no schema migration is needed.
- The package verifier remains authoritative for archive integrity and package SHA-256.
- A local synthetic API regression establishes the binding/readback contract only. It does not establish real owner-generated browser evidence or complete the P1.1 owner journey.
