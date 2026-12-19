# Tasks: Start a Queued Product Factory Build from the Owner Dashboard

- **Input**: [`spec.md`](spec.md), [`plan.md`](plan.md)
- **Boundary**: Feature 010's isolated action test starts from an already-approved queued fixture; follow-up T005 connects UI-driven Spec Studio writes to that action. The broader P1.1 lifecycle is still incomplete.

## Phase 1: Regression first

- [x] **T001** Add a real authenticated Chromium regression for a queued disposable `website_asset` job. Assert Start build is shown for the exact job, cancellation sends no run request and preserves the queued state, confirmation sends the existing authenticated run request, the control disables and disappears after the transition, QA state is truthful, external HTTP(S) is blocked, and the resulting job opens Product QA Studio. The regression failed before the action was implemented; the final browser test passed with no skip.

## Phase 2: Dashboard action

- [x] **T002** Render Start build only for `generation_queued` / `queued` / no-package jobs; require an explicit confirmation; call the existing CSRF/idempotency-protected run endpoint; disable while running; refresh and report actual server-QA/browser-review state.

## Phase 3: Validate and report

- [x] **T003** Run the browser test, focused Product Factory/frontend suites, relevant generator/lifecycle checks, Node syntax, Python compilation, Spec Kit prerequisites, and diff/whitespace checks. The owner-build/Product Factory/frontend group passed 40 tests, the generator/lifecycle group 22 tests, and the previous P1.1 browser regressions 4 tests; all had no skips. Record exact totals, skip conditions, and evidence boundary in [`docs/PRODUCT_FACTORY_DASHBOARD_BUILD_ACTION_EVIDENCE.md`](../../docs/PRODUCT_FACTORY_DASHBOARD_BUILD_ACTION_EVIDENCE.md).
- [x] **T004** Update the completion ledger and P1.1 next-action pointer. Keep full owner specification/fit/build/preview/review/export, remaining failure cases, exact-candidate CI, and PR gates open. See [`docs/COMPLETION_LEDGER.md`](../../docs/COMPLETION_LEDGER.md) and [`docs/PROJECT_COMPLETION_PROMPT.md`](../../docs/PROJECT_COMPLETION_PROMPT.md).

## Phase 4: Connect the owner-facing journey

- [x] **T005** Add a real authenticated Chromium regression from a UI-created, owner-product-linked specification through exact fit acknowledgment, approval, queueing, dashboard Start build, and the same job/revision in Product QA Studio. Python may create only the disposable product precondition; it must not create or approve a specification or queue a job. Assert the exact revision ID/hash at fit, approval, queue, and QA preview; cancellation remains a no-op; build and QA wording matches the server's returned state; block external HTTP(S) and use no live provider. Verified locally by `tests.test_product_specification_fit_browser_e2e.ProductSpecificationFitBrowserE2ETests.test_ui_created_fit_acknowledged_spec_is_approved_queued_built_and_opened_in_qa_studio`. Full P1.1 review/export, negative-case matrix, and exact-candidate CI remain open. Evidence: [`docs/PRODUCT_SPEC_FACTORY_BROWSER_JOURNEY_EVIDENCE.md`](../../docs/PRODUCT_SPEC_FACTORY_BROWSER_JOURNEY_EVIDENCE.md).
