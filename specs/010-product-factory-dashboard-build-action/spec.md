# Feature Specification: Start a Queued Product Factory Build from the Owner Dashboard

- **Feature Branch**: `arena/47701250-ai-earn`
- **Created**: 2026-12-11
- **Status**: Locally implemented and verified on the dirty worktree; exact-candidate CI/PR remains open
- **Mission**: [`docs/PROJECT_COMPLETION_PROMPT.md`](../../docs/PROJECT_COMPLETION_PROMPT.md), P1.1 — approved build through the authenticated owner UI.

## Scope

The authenticated dashboard already lets an owner queue a build from the exact approved Product Specification revision, and the API already exposes the owner-scoped `POST /api/v1/workspace/factory/jobs/{job_id}/run` operation. The job-history list currently has no action to start a `generation_queued` job, so the owner path stops after queueing.

Add a narrowly scoped **Start build** action to the Product Factory job history for jobs whose stage is `generation_queued` and status is `queued`. Require an explicit confirmation that identifies the job and states that this runs generation and server-side QA but does not approve for sale, publish, or export. On acceptance, call the existing authenticated run endpoint and report its actual result. On cancellation, make no request. A passing server-side build should open the existing data-only Product QA preview/review surface; it must not be described as generated-app Chromium evidence or as approval for sale.

This increment does not add new API permissions, retries, execution modes, provider calls, publication, export, or a new workflow framework. It demonstrates the dashboard build action against a disposable owner-approved job. Feature 009 remains the separate evidence for real Chromium observations of a generated package.

## User Story — Start the approved queued build (Priority: P1)

An authenticated owner can start generation for a queued Product Factory job from the dashboard only after reviewing an explicit confirmation, then see the truthful server-side QA state and open the existing preview/review studio.

### Acceptance Scenarios

1. **Given** the owner has queued a job for an exact approved specification revision, **when** the job is in `generation_queued` / `queued`, **then** the dashboard offers a Start build action for that job.
2. **Given** the owner selects Start build, **when** the owner cancels the confirmation, **then** no run request is sent and the job remains queued.
3. **Given** the owner confirms the exact job, **when** the authenticated dashboard sends the existing run request, **then** the server checks the current approved revision binding, builds the package, and runs its existing isolated QA profile.
4. **Given** server-side QA succeeds, **when** the dashboard refreshes job history, **then** it reports the actual stage and pending browser-QA/review state and offers the existing Product QA Studio without claiming approval, Chromium execution, publication, or export.
5. **Given** the job is already generating, in review, failed, or has a package, **when** job history renders, **then** it does not expose the one-shot Start build action.

## Requirements

- **FR-001**: The dashboard MUST render Start build only for `stage === "generation_queued"`, `status === "queued"`, and `has_package !== true`.
- **FR-002**: Starting a build MUST require explicit confirmation naming the job and distinguishing build/server QA from sale approval, publication, and export.
- **FR-003**: Cancelling confirmation MUST make no run POST and MUST leave the job unchanged.
- **FR-004**: Confirmation MUST use the existing same-origin, CSRF-protected, idempotency-keyed `POST /api/v1/workspace/factory/jobs/{job_id}/run` route; the backend remains authoritative for owner and current revision checks.
- **FR-005**: The UI MUST disable the clicked action during the request, refresh job history, and describe results based on the returned stage and QA report without claiming broader evidence.
- **FR-006**: The browser regression MUST use temporary authenticated state and a synthetic approved job, verify cancel-before-run and confirmed build, open the existing Product QA Studio, and block all external HTTP(S).
- **FR-007**: If the supported isolated server QA cannot run on the host, the test MUST report a reasoned skip/unverified condition, never a successful build.

## Out of Scope

- Creating or editing the specification, fit acknowledgement, approval, or job queue in this increment; those remain existing owner-facing steps and Feature 007/008 contracts.
- Generated-app Chromium evidence; Feature 009 covers that bounded path.
- Completing the remaining preview/review/manual-review/export workflow or failed-browser/request/provider matrix.
- Automatic retries, changing approved inputs, product-sale approval, external publication, deployment, payment, or live providers.

## Verification Boundary

This feature demonstrates one authenticated dashboard-initiated build for an already approved and queued synthetic job, plus truthful transition to preview/review. It does not establish the complete P1.1 owner journey, arbitrary generated output, independent Chromium provenance, exact-candidate CI, or operational acceptance.
