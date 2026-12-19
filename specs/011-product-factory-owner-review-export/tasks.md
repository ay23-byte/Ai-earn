# Tasks: Product Factory Owner Review and Exact-Bound Export

**Input**: [`spec.md`](spec.md), [`plan.md`](plan.md), mission P1.1.

## Tests first

- [x] **T001** Extend the existing authenticated UI-created job journey with a UI-edited manual-review criterion and a no-provider refusal tied to the current specification revision; assert the final factory QA report binds that revision to one package digest.
- [x] **T002** Add an exact-job generated Chromium negative case: persist one explicitly test-injected failed browser check, read it back, prove approval is refused, then record the real passing run and restore the browser gate.
- [x] **T003** Add the authenticated owner-review browser regression: inject a 503 on the first exact-binding `browser-qa` POST, assert visible failure/no false readback/no overwrite, retry, and verify exact GET readback.
- [x] **T004** Add owner dashboard ZIP export assertions for exact job/revision/package, downloaded SHA-256, ZIP integrity/manifest revision, and backend refusal when QA revision metadata is stale.

## Implementation

- [x] **T005** Display complete job/revision/package binding in Product QA Studio and the corresponding owner download action.
- [x] **T006** Validate exact bound QA revision ID/hash and package digest when exporting a bound job; keep legacy unbound export compatibility and verify returned bytes did not change after verification.

## Verification and evidence

- [x] **T007** Run the exact-UI-job browser journey, isolated generated-job browser case, owner review/export browser journey, focused Product Factory/frontend groups, syntax/compile, Spec Kit prerequisites, and whitespace checks; report skips and blockers truthfully.
- [x] **T008** Update the completion ledger, mission pointer, and evidence report; do not claim exact-SHA CI, provider verification, sale approval, or launch readiness.

## Local validation note

The authenticated Feature 010/011 UI-created journey passed **1 test with no skips** on the local Linux worktree (Python 3.11.2, Node 22.22.3, pinned Chromium 158.0.1). The focused Product Factory/specification/frontend/fake-S3 group passed **64 tests with no skips** after optional cloud dependencies were installed to a temporary target; three additional fit regressions passed without skips. Node syntax, Python compilation, Spec Kit prerequisite check, npm moderate audit, and whitespace checks passed. Full details, exact IDs, one corrected test expectation, and unresolved CI/legacy-test limitations are in [`../../docs/PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE.md`](../../docs/PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE.md). This is not hosted CI or exact-candidate verification.
