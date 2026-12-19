# Tasks: Product Factory Generated-Job Chromium Evidence

- **Input**: [`spec.md`](spec.md), [`plan.md`](plan.md), [`contracts/api.md`](contracts/api.md)
- **Boundary**: One synthetic Product Factory generated website job and real local Chromium; not the full P1.1 journey.
- **Evidence date**: 2026-12-17 UTC. See [`docs/PRODUCT_FACTORY_GENERATED_JOB_CHROMIUM_EVIDENCE.md`](../../docs/PRODUCT_FACTORY_GENERATED_JOB_CHROMIUM_EVIDENCE.md) for commands, results, source identity, CI boundary, and remaining scope.

## Phase 1: Regression first

- [x] **T001** Add the isolated real-Chromium regression. Create a deterministic owner-approved `website_asset` job and verify the built package's actual generated app can be observed; collect browser results and require exact authenticated API write/readback. Run it red before adding the browser-origin discriminator.
  - Red evidence: the initial regression reached evidence readback and failed because `browser_review.observation_source` was absent. The early driver also exposed a wrong test-only mobile CSS expectation; Chromium reported `display: flex`, and the fixture was corrected without changing application CSS.
  - Green evidence: the final focused browser command in T006 passed with authenticated persisted readback and negative cases.

## Phase 2: Correct source attribution

- [x] **T002** Add an allow-listed `observation_source` to the browser-QA HTTP contract and persist it as an owner claim. Keep the server's binding checks authoritative and make metadata explicitly disclaim independent Chromium provenance verification.
  - Implemented the required HTTP enum (`sandboxed_data_preview`, `generated_application_chromium`, `manual_owner_review`), source/check consistency validation, persisted owner declaration, and explicit non-attestation note. API and service regressions cover missing/unknown/mismatched declarations and persisted metadata.
- [x] **T003** Update the production dashboard helper to send and verify its data-only-preview origin; mark manual review writes separately. Preserve exact binding and race guards.
  - Dashboard helper now supplies the preview/manual source as appropriate and checks it on authenticated readback; frontend regression covers the source and response metadata.

## Phase 3: Browser runner and negative assertions

- [x] **T004** Add a test-only Puppeteer driver that navigates the generated Product Factory website, validates local interactions/semantics/responsive/navigation/performance, and captures six observations. Deny external HTTP(S) and fail on page errors or unexpected local request failures.
  - Pinned test-only driver captured all six required checks from the generated `business_website`; the browser summary reported zero external and failed requests. The local contact form persisted a synthetic message in the generated app's separate temporary SQLite database.
- [x] **T005** Run the generated app and browser/API scenario under local user/network/mount/PID namespace isolation with a read-only package project and minimal application environment. Verify cross-owner GET/POST 404 and stale-package no-overwrite.
  - Chromium regression passed with `package_tree_read_only: true`; both cross-owner operations returned 404, a stale package digest returned 400, and existing evidence remained unchanged. Namespace/OS-level Chromium sandbox guarantees are not claimed.

## Phase 4: Validate and report

- [x] **T006** Run the focused browser/API/UI tests, relevant Product Factory and SPA regressions, syntax/compile, Spec Kit and diff checks. Record skips, Chromium limitations, the exact dirty source identity, GitHub state, and observation/evidence boundaries in [`docs/PRODUCT_FACTORY_GENERATED_JOB_CHROMIUM_EVIDENCE.md`](../../docs/PRODUCT_FACTORY_GENERATED_JOB_CHROMIUM_EVIDENCE.md).
  - `python3 -m unittest -v tests.test_product_factory_generated_job_browser_e2e`: 1 test passed, no skips.
  - Full focused modules `python3 -m unittest -v tests.test_pr3_product_factory tests.test_frontend_spa`: 39 tests passed, no skips; generated-service/lifecycle/deployment regressions: 5 tests passed, no skips.
  - Node syntax checks, Python compilation, Spec Kit prerequisites, and `git diff --check`: passed. Ruff unavailable; not run.
  - This is dirty local worktree evidence, not exact-SHA CI; see evidence report for GitHub refs, timestamps, Chromium limitations, and full output summary.
- [x] **T007** Update the completion ledger, Product Factory master audit follow-up, and immediate next-action pointer. Keep the full authenticated specification-to-export journey and remaining negative cases open.
  - Dated Feature 009 evidence report and this task record added; P1.1 remains open for the full owner-facing specification → approved build → preview/review → export flow and remaining failed-browser/request/provider acceptance.

## Explicitly not satisfied

- Full owner-driven specification/fit/build/preview/review/export workflow.
- Arbitrary/live-provider output or verified provider provenance.
- CI on an exact candidate, a focused PR, merge, deployment, or launch acceptance.
