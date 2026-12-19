# Feature Specification: Product Factory Owner Browser Evidence — Fit Disclosure Slice

**Feature Branch**: `arena/47701250-ai-earn`
**Created**: 2026-12-11
**Status**: In progress; bounded first slice of mission P1.1
**Input**: [`docs/PROJECT_COMPLETION_PROMPT.md`](../../docs/PROJECT_COMPLETION_PROMPT.md), P1.1 — authenticated Product Factory owner browser evidence.

## Scope

This increment closes the first owner-facing gap in P1.1: the authenticated Spec Studio has APIs for deterministic template-fit disclosure and exact-revision fit acknowledgment, but its UI does not call or render them. The UI also does not surface the draft's provider/provenance verification state. This slice adds a fit disclosure/review surface, explicit acknowledgment of the exact blocking set, and an authenticated Chromium/API regression.

This increment does **not** complete the full P1.1 journey. It does not build a factory job, execute generated application code in Chromium, write generated-app observations to a Product Factory job, export a package, or cover browser/request failure cases. Those remain open and must not be represented by the data-only preview renderer or the generic generated-app suite.

## User Scenarios & Testing

### User Story 1 — Review exact fit gaps before acknowledgment (Priority: P1)

An authenticated owner opens a specification in Spec Studio and can see the exact revision and hash, the deterministic template selected for that revision, every requirement's supported/partial/unsupported status, and the missing functionality for each blocking requirement. The owner can acknowledge only the exact currently disclosed blocking set after explicit confirmation.

**Why this priority**: Feature 003 already exposes the deterministic fit API and exact-hash acknowledgment gate. Hiding that information from the owner leaves the generation control unusable through the actual dashboard and fails the first step of mission P1.1.

**Independent Test**: Create a synthetic owner specification whose brief includes unsupported payment collection, open the Fit & delivery tab in real Chromium against the authenticated test server, verify the exact blocker and hash, confirm the acknowledgment checkbox, and inspect the persisted API response and subsequent GET.

**Acceptance Scenarios**:

1. **Given** an authenticated owner and a newly created specification, **When** Spec Studio loads fit, **Then** the UI shows the same revision ID/hash and template ID as the owner-scoped fit API and renders each blocking requirement's missing functionality.
2. **Given** an unacknowledged blocking fit, **When** the owner has not checked the explicit confirmation control, **Then** the acknowledgment action remains disabled and no write request is sent.
3. **Given** the owner checks confirmation, **When** the acknowledgment is submitted, **Then** the request contains exactly the blocking IDs/status/missing strings displayed for the same revision/hash and the persisted acknowledgment remains visible after a reload.
4. **Given** the owner has unsaved editor changes, **When** fit is reviewed, **Then** the displayed fit is identified as bound only to the saved revision and acknowledgment controls are hidden and disabled until a new revision is saved and re-evaluated.
5. **Given** another owner requests the fit/acknowledgment for this specification, **When** the route is called, **Then** it returns the same not-found response used for other owner-scoped resources.
6. **Given** the revision changes after fit was displayed, **When** the old revision/hash is acknowledged, **Then** the API refuses with `409 fit_revision_stale` and writes no acknowledgment.
7. **Given** the local structured template produced the draft with no live AI provider configured, **When** the owner sees draft provenance, **Then** it is explicitly marked `draft_unverified`/assumptions and never presented as provider-verified or market-verified.

### Out of scope for this increment

- The remainder of mission P1.1: an authenticated synthetic build/QA/preview/export journey with actual generated application observations bound to a Product Factory job, specification revision, and package digest.
- Negative generated-browser, failed-request, wrong-owner package, stale package, and unverified live-provider cases beyond the focused fit API checks above.
- Human accessibility, provider, production, marketplace, deployment, or release acceptance.

## Requirements

### Functional Requirements

- **FR-001**: The dashboard MUST load fit using the existing owner-scoped API for the currently rendered specification revision.
- **FR-002**: The UI MUST display the evaluated revision ID/hash, selected template, evaluation availability, each requirement's status, and exact missing text for blocking requirements.
- **FR-003**: The UI MUST require explicit owner confirmation before submitting an acknowledgment and MUST send the exact current blocking set, revision ID, and content hash returned by fit evaluation.
- **FR-004**: The UI MUST fail closed on missing, stale, malformed, or unavailable fit data; it MUST NOT infer that unavailable means fully supported or enable acknowledgment.
- **FR-005**: A read-only owner-scoped acknowledgment lookup MUST expose persisted acknowledgment for the requested/current revision so the dashboard can render it after reload.
- **FR-006**: Draft generation mode/provider/verification metadata and assumption provenance MUST be visible without asserting that an unverified provider or market claim is verified.
- **FR-007**: A real authenticated Chromium regression MUST exercise the production dashboard and local API with disposable SQLite state, synthetic input, no live provider, and no external HTTP(S) requests.
- **FR-008**: Cross-owner access MUST remain indistinguishable from not-found; acknowledgment for a superseded revision/hash MUST be refused before a write.

## Key Entities

- **Fit evaluation**: deterministic, read-only classification tied to one immutable specification revision/hash and the generator-selected template.
- **Fit acknowledgment**: owner-confirmed, persisted record of the exact blocking set for one revision/hash.
- **Draft provenance**: existing revision metadata identifying local-template or provider source and verification state; not a market validation claim.

## Success Criteria

- **SC-001**: A real-browser owner session can see the exact fit evaluation and blocking requirements for a synthetic specification.
- **SC-002**: The UI's acknowledgment POST is disabled until explicit confirmation and the API persists exactly the displayed blocking set for that revision/hash.
- **SC-003**: The persisted acknowledgment is retrievable after a browser reload; another owner sees only `404 not_found`; stale revision/hash returns `409 fit_revision_stale` with no persisted acknowledgment.
- **SC-004**: The dashboard visibly reports the local draft as unverified and attempts no external provider request.
- **SC-005**: The browser regression reports no page errors, unexpected failed local requests, or external HTTP(S) requests. The local dashboard's pre-existing optional `GET /api/v1/pilot/policy` 404 fallback is reported separately and matched one-for-one with its console 404; it is not a fit-journey endpoint.

## Assumptions and Limits

- Existing Feature 003 routes and domain validators remain authoritative; this increment adds only a read-only acknowledgment lookup.
- The current deterministic local template is synthetic drafting behavior, not a live provider integration.
- All browser tests use temporary state and pinned browser-QA development dependencies already used by the repository.
- This slice is local evidence on a dirty worktree. It cannot close exact-SHA CI, the rest of P1.1, or any external acceptance gate.
