# Tasks: Product Factory Per-Job Browser QA Evidence Binding and Readback

**Input**: [`spec.md`](spec.md), [`plan.md`](plan.md), [`contracts/api.md`](contracts/api.md)
**Execution note**: This is a synthetic API/UI evidence-binding slice of P1.1. It does not complete the full Product Factory owner browser journey.

## Phase 1: Regression first

- [x] **T001** Add an authenticated synthetic owner-job test for exact browser-QA write/read binding, fresh-service persistence, missing binding and stale revision-ID/hash/package-digest refusal, and cross-owner 404. Confirm it fails against the absent GET contract before implementing the route.

## Phase 2: Implement the bounded contract

- [x] **T002** Require revision ID/hash and package digest on the browser-QA POST; compare them to the current owner-scoped job and server-verified package before mutation.
- [x] **T003** Persist the job ID with browser-review metadata; add owner-scoped readback that refuses stale or unbound observations.
- [x] **T004** Update dashboard browser-check and owner-review writes to send the preview binding and verify exact readback before success feedback.

## Phase 3: Verify and report

- [x] **T005** Run the focused API/frontend tests, relevant existing Product Factory and SPA regressions, syntax/compile checks, Spec Kit prerequisites, and `git diff --check`; record exact outputs and worktree boundary in [`docs/PRODUCT_FACTORY_BROWSER_EVIDENCE_BINDING.md`](../../docs/PRODUCT_FACTORY_BROWSER_EVIDENCE_BINDING.md). Ruff was unavailable and is explicitly not claimed.
- [x] **T006** Update the completion ledger and mission's next-action pointer. Keep full P1.1 build/preview/review/export, real Chromium owner-job observations, and remaining negative browser/request cases open.

## Explicitly not satisfied by these tasks

- Full authenticated specification-to-build/QA/preview/review/export owner journey.
- Real Chromium observation of generated project code attached to a Product Factory job.
- Failed-browser, failed-request, stale-spec, provider-unverified, and broader cross-owner package matrix.
- Feature 006 exact-candidate CI, a safe focused PR, merge, deployment, or launch acceptance.
