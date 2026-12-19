# Feature Specification: Product Factory Generated-Job Chromium Evidence

- **Feature Branch**: `arena/47701250-ai-earn`
- **Created**: 2026-12-17
- **Status**: Implemented and locally verified; overall P1.1 remains open
- **Input**: [`docs/PROJECT_COMPLETION_PROMPT.md`](../../docs/PROJECT_COMPLETION_PROMPT.md), P1.1 next action — collect Chromium observations from the generated Product Factory job and bind them through the authenticated owner path.

## Scope

Add one local, test-first real-Chromium regression for a generated `website_asset` Product Factory job. The test creates a disposable owner, approved specification, and factory job; runs the existing Product QA sandbox; extracts the exact verified package; runs the generated app only inside a disposable Linux user/network/mount/PID namespace with the package tree read-only, loopback-only access, and a minimal environment; and uses Chromium to observe the generated app's home/services/contact flow, form validation and local submit, semantics/keyboard, responsive layout, and measured load timing.

The same authenticated Chromium session opens that job in the production Product QA dashboard, submits those captured observations through the production dashboard write helper with the exact revision/package binding, and verifies the persisted GET readback. A second owner is refused. The submitted `observation_source` is explicitly owner-claimed: the API verifies owner/job/revision/package binding but cannot independently attest that a browser ran. Test-runner output supplies the real local Chromium evidence; the stored label is not a cryptographic attestation.

This is one evidence-capture slice, not the full P1.1 specification-to-export owner journey. No product is approved for sale or exported by this test.

## User Story — Record real browser observations against a generated owner job (Priority: P1)

An authenticated owner can associate actual Chromium observations from a generated Product Factory website with the exact job, approved specification revision, and verified package, retrieve the same observations later, and prevent another owner from seeing or writing them.

### Acceptance Scenarios

1. **Given** a temporary owner has an approved `website_asset` specification and successfully generated package, **when** the generated app is started inside the isolated local test namespace, **then** Chromium can navigate the emitted routes, submit a synthetic contact message to the local app, and capture all six bounded browser checks without external requests or browser errors.
2. **Given** those checks were collected from the generated package, **when** the authenticated browser opens the production Product QA Studio and submits them through its production helper, **then** the write includes the exact job/revision/package binding and `observation_source: generated_application_chromium`, and a GET returns the same checks and binding.
3. **Given** the owner successfully recorded observations, **when** another authenticated owner attempts GET or POST, **then** both receive indistinguishable 404 responses and the first owner's saved evidence remains unchanged.
4. **Given** evidence is already saved, **when** the owner attempts an overwrite with a stale package digest, **then** the API refuses the write and preserves the original checks.
5. **Given** the evidence is persisted, **when** an owner reads its review metadata, **then** the source is clearly owner-claimed and the API does not claim to have independently verified Chromium provenance.

## Requirements

- **FR-001**: The regression MUST generate the runnable website from a disposable owner-approved Product Factory specification and use the verified package bytes associated with that exact job.
- **FR-002**: Generated application code MUST run only inside a local user/network/mount/PID namespace, with no external network, a read-only project tree, a separate temporary application database, and no inherited credentials or provider secrets. If the required isolation or Chromium tooling is unavailable, the test MUST report a reasoned skip/unverified result, never a pass.
- **FR-003**: Chromium MUST observe the generated app itself—not the data-only preview renderer—and record six bounded checks: console/errors, interactions/form states, accessibility/keyboard semantics, responsiveness, navigation, and measured performance.
- **FR-004**: The browser MUST submit the captured checks through the authenticated production dashboard helper and read them back from the owner-scoped per-job API with the exact job, revision ID/hash, and package digest.
- **FR-005**: HTTP write requests MUST state an allow-listed `observation_source`. The API stores this as an owner claim and MUST say that source/provenance is not independently verified; it MUST NOT label generated-app checks as data-only preview checks.
- **FR-006**: The test MUST verify cross-owner GET/POST 404 and stale-package no-overwrite behavior using the same disposable fixture; no live provider or external HTTP(S) may be contacted.
- **FR-007**: Test results and documentation MUST distinguish actual Chromium observations from synthetic input data, the owner-claimed origin marker, server-side Product QA sandbox results, and external/candidate acceptance.

## Out of Scope

- The complete authenticated A–H journey from creating/editing a specification in the dashboard through fit acknowledgment, build approval, preview/review, and export.
- Failed-browser, failed-request, stale-specification, provider-unverified, broad all-template/role matrix, and human accessibility review.
- Browser execution in production, deployment, publication, external APIs, credentials, or release approval.
- Exact-candidate CI or a PR while the branch/worktree cannot safely form a focused candidate.

## Verification Boundary

This test can demonstrate that one deterministic generated project was run and observed by local Chromium and that the authenticated API persisted the same observations against an exact package/revision/job. It does not prove the API can cryptographically verify a browser, establish OS-level Chromium sandbox guarantees, validate arbitrary provider output, or close the rest of P1.1.
