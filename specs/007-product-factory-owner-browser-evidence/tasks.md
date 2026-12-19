# Tasks: Product Factory Owner Browser Evidence — Fit Disclosure Slice

**Input**: [`spec.md`](spec.md), [`plan.md`](plan.md), [`contracts/api.md`](contracts/api.md)
**Execution note**: This is the first bounded slice of mission P1.1, not completion of the full owner build/browser QA/export journey.

## Phase 1: Confirm the gap

- [x] **T001** Inspect current Product Specification UI, fit API, acknowledgment persistence, and shared dirty dashboard/browser files. Preserve the shared dirty files; identify that the fit routes exist but Spec Studio has no fit disclosure/acknowledgment UI.

## Phase 2: Add regression tests first

- [x] **T002** Add API tests for the read-only fit-ack lookup, cross-owner 404, and stale-revision acknowledgment refusal in `tests/test_product_specification_fit_browser_e2e.py`.
- [x] **T003** Add a real authenticated Chromium test using temporary SQLite and the pinned browser-QA package. Verify exact fit/hash, disabled-until-confirmed acknowledgment, unsaved-edit fail-closed behavior, persisted result after reload, unverified draft label, and no unexpected failed requests/page errors/external requests; explicitly report the pre-existing optional pilot-policy 404 fallback.

## Phase 3: Implement the bounded slice

- [x] **T004** Add the owner-scoped read-only `GET .../fit/acknowledgment` route in `ai_earn/workspace_api.py` and contract test it.
- [x] **T005** Add the Fit & delivery pane in `dashboard/app.html`; load/render the current fit and persisted acknowledgment and gate the write on explicit confirmation in `dashboard/product-specifications.js`.
- [x] **T006** Render generation/provenance verification state without implying a live provider or verified demand; keep user-supplied content text-safe.

## Phase 4: Validate and report

- [x] **T007** Run focused API/specification/fit/browser tests, Python compile, Node syntax checks, and `git diff --check`; record exact command, totals, skips, and dirty-worktree boundary in [`docs/PRODUCT_SPECIFICATION_FIT_DISCLOSURE_EVIDENCE.md`](../../docs/PRODUCT_SPECIFICATION_FIT_DISCLOSURE_EVIDENCE.md).
- [x] **T008** Update the mission ledger/spec task evidence. Keep the remainder of P1.1 (actual owner build, generated-app browser observations bound to package, preview/review, export and negative browser/request cases) open. Evidence: [`docs/PRODUCT_SPECIFICATION_FIT_DISCLOSURE_EVIDENCE.md`](../../docs/PRODUCT_SPECIFICATION_FIT_DISCLOSURE_EVIDENCE.md).

## Explicitly not satisfied by these tasks

- Feature 006 T010/T011 exact-candidate CI and PR gates.
- Product Factory build/QA/preview/export or recording generated-app observations to the per-job browser-QA endpoint.
- Live provider, human accessibility acceptance, deployment, release, or commercial validation.
