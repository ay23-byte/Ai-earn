# Feature Specification: Product Factory Owner Review and Exact-Bound Export

**Feature Branch**: `arena/47701250-ai-earn`
**Created**: 2026-12-11
**Status**: Local acceptance verified; exact-candidate CI and broader P1.1 gates remain open
**Input**: [`docs/PROJECT_COMPLETION_PROMPT.md`](../../docs/PROJECT_COMPLETION_PROMPT.md), P1.1 — authenticated owner review/export and failure cases.

## Scope

Continue the existing authenticated Spec Studio → exact-revision fit acknowledgment → approval/queue → dashboard build → Product QA Studio journey. Do not duplicate Feature 010 T005. After the existing UI-created owner job is built, exercise the existing generated-job Chromium evidence path against that same job/revision/package, record and read back a separate manual owner-review attestation, and download the same verified package through the authenticated owner dashboard. Add test-first negative cases for a failed browser observation, a failed owner-review write request, and an unavailable/unverified provider attempt. Each case must identify the exact job, approved revision ID/hash, and QA-bound package SHA-256 where applicable.

The UI must show the exact binding being reviewed and exported. The bound download path must reject a QA report whose revision ID/hash no longer matches the approved job binding, and must verify that the downloaded bytes still match the QA package digest. Legacy unbound downloads keep their existing behavior and must not be misrepresented as exact-bound evidence.

No live provider, app-originated external HTTP(S), publication, sale approval, production deployment, or customer/workspace data write is part of this feature. The existing isolated generated-app runner may exercise synthetic form data in its disposable temporary database; it must not reach production or persist beyond the test. The generated website may only be run by the existing isolated test runner. Test-injected failures must be named as injected test cases, never presented as real application defects or successful browser observations.

## User Scenarios & Testing

### User Story 1 — Review the exact built package and export it (Priority: P1)

An authenticated owner opens the QA Studio for a completed Product Factory job, sees the job ID, approved specification revision ID/hash, and package digest, records the required manual review, reads back that attestation for the same binding, and downloads the ZIP for that job.

**Independent Test**: Extend the existing authenticated UI-created Feature 010 journey; do not create/approve/queue a specification in Python. Use disposable owner state and the existing isolated generated-job Chromium runner. Verify the manual review POST/GET binding and the downloaded ZIP SHA-256 against the same QA report.

**Acceptance Scenarios**:

1. **Given** an owner-created, approved, built job, **when** QA Studio opens, **then** it displays the exact job ID, revision ID/hash, and package SHA-256 from the owner-scoped preview.
2. **Given** an approved criterion requiring manual review, **when** the owner submits the review, **then** the request is bound to that job/revision/hash/package, carries CSRF and an idempotency key, and a GET readback matches the submitted review.
3. **Given** the review write receives a controlled 503, **when** the UI handles it, **then** it reports failure, does not claim success or perform a success readback, and the prior persisted evidence is unchanged; a later retry can succeed against the same binding.
4. **Given** Chromium browser checks include one explicit test-injected failed observation, **when** the report is read back, **then** the exact job/revision/package gate is failed and approval is refused; successful actual observations may subsequently restore the gate, without hiding the injected case.
5. **Given** no AI generation provider is configured, **when** an authenticated owner attempts AI generation for the exact approved revision, **then** the API refuses with `generation_provider_unavailable`, creates no generation, and does not upgrade the local draft from `draft_unverified`; the linked factory job/package remain bound to that same revision.
6. **Given** a current exact-bound package, **when** the owner downloads it from job history, **then** the response is owner-authorized, its bytes match the QA package SHA-256, and its archive manifest identifies the same approved revision.
7. **Given** the QA revision ID/hash is inconsistent with the current job binding, **when** the bound download path is called, **then** it refuses rather than exporting a package as current evidence.
8. **Given** an owner requests another owner's review or package, **when** the existing owner-scoped endpoints are called, **then** they remain indistinguishable from not found.

## Requirements

### Functional Requirements

- **FR-001**: Product QA Studio MUST display the complete job ID, approved specification revision ID/hash, and QA-bound package SHA-256 before presenting the owner-review form.
- **FR-002**: The owner-review form MUST keep the existing explicit owner attestation and MUST submit only the currently displayed job/revision/hash/package binding.
- **FR-003**: The dashboard MUST report a failed owner-review request without implying persisted success; the owner may retry and the normal exact-binding GET readback MUST still be required before success is shown.
- **FR-004**: A test-injected failed browser observation MUST remain explicitly labeled as injected; the QA report MUST persist its failed status against the exact binding and MUST block approval until the real successful browser checks pass.
- **FR-005**: With no provider configured, an AI generation request MUST fail closed with the typed provider-unavailable status; the existing local-template draft MUST remain `draft_unverified` and no live provider or silent fallback may be claimed.
- **FR-006**: The authenticated export link MUST identify its job, revision, and package digest. Bound downloads MUST verify the current approved-revision ID/hash, the QA report's package digest, and the bytes returned.
- **FR-007**: Unbound legacy downloads MUST retain compatible behavior and MUST NOT be described as exact revision/package-bound.
- **FR-008**: Regressions MUST use the existing authenticated local server and disposable state, issue no app-originated external HTTP(S), and never use a live provider. Generated code, if run, MUST stay in the existing isolated read-only package namespace.

## Out of Scope

- Sale approval, marketplace publication, deployment, paid/live providers, live research, or user/customer data.
- Replacing the existing Product QA, browser-evidence, or package-download APIs.
- Claiming that owner-submitted source metadata proves Chromium provenance.
- Human keyboard, screen-reader, contrast, legal, market-demand, or operational acceptance.
- Closing exact-candidate CI or the whole P1.1 milestone.

## Success Criteria

- **SC-001**: The same UI-created job/revision is shown in QA Studio, manual-review evidence, browser evidence, and the downloaded ZIP; its package SHA-256 matches the download bytes and ZIP manifest.
- **SC-002**: An injected failed browser result is read back against the exact binding and blocks approval until a later real browser result passes.
- **SC-003**: A 503 review-write response causes no false success and leaves prior evidence unchanged; a retry performs an exact-binding readback.
- **SC-004**: The no-provider response is a typed refusal, and no record in the journey upgrades the draft to provider-verified.
- **SC-005**: Browser-side requests are local only. Any deliberately injected failure is separately reported; there are no unexpected failed requests, external requests, or page errors.

## Assumptions and Limits

- Feature 010 T005 remains the authoritative creation/fit/approval/queue/build/QA handoff and is extended, not repeated.
- Feature 009's runner is used only after it is configured with the exact UI-created owner job, its revision, and verified package.
- `generated_application_chromium` remains an owner-claimed source label; evidence text and the ledger MUST retain that limitation.
- Results on the pre-existing mixed worktree are local evidence only. Exact-candidate CI and a safe focused PR remain separate gates.
