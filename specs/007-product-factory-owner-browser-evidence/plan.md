# Implementation Plan: Product Factory Owner Browser Evidence — Fit Disclosure Slice

**Branch**: `arena/47701250-ai-earn` | **Date**: 2026-12-11 | **Spec**: [`spec.md`](spec.md)
**Input**: Mission P1.1; active worktree is mixed/dirty and no commit SHA represents the candidate.

## Summary

Expose existing deterministic fit evaluation and acknowledgment through authenticated Spec Studio without replacing its API, fit evaluator, or immutable revision model. Add a read-only GET for the already-persisted acknowledgment, render exact revision-bound fit and unverified draft provenance in the existing vanilla-JavaScript UI, and prove the journey through a real Chromium session against the existing disposable local server.

## Technical Context

**Language/Version**: Python 3.11+; browser runner uses Node 22 in the existing Linux CI leg.
**Primary Dependencies**: Existing `WorkspaceAPI`, `ProductSpecificationEngine`, dashboard SPA, `tools/browser_qa` pinned Puppeteer/Chromium package.
**Storage**: Existing disposable SQLite auth/state databases; acknowledgment remains in `product_specification_events`.
**Testing**: New unittest API/browser module; Node syntax check; focused existing product-specification/fit tests; `git diff --check`.
**Target Platform**: Local Python 3.11+ and Linux browser-QA environment; no new runtime dependency.
**Project Type**: Existing local-first web application; no parallel UI or API architecture.
**Constraints**: No live provider, user data, generated-code execution, external HTTP(S), production service, or provider credential. Do not modify shared browser smoke or dashboard main bundle for this bounded slice.
**Scale/Scope**: One read-only lookup route, one Spec Studio tab, one authenticated synthetic-data browser flow, and focused authorization/stale-hash regressions.

## Constitution Check

- Reuse the existing authenticated `WorkspaceAPI`, authorization transaction, immutable specification revisions, and current fit evaluator.
- Treat draft/provider output as unverified; do not claim fit proves demand or that an AI provider was verified.
- Keep owner authorization server-side and bind acknowledgment to exact revision/hash and exact blocking requirements.
- Browser tests use disposable local state and must fail on page errors, unexpected failed requests, or external requests. The existing optional `/api/v1/pilot/policy` 404 fallback is reported separately, not hidden.
- No generated app code is executed in this increment; the separate real owner-job browser evidence requirement remains open.

## Architecture

1. Add `GET /api/v1/workspace/product-specifications/{id}/fit/acknowledgment?revision_id=...` to the existing specification dispatch. It delegates to `ProductSpecificationEngine.fit_acknowledgment`, uses the existing owner transaction, and performs no writes.
2. Add a Fit & delivery tab to `dashboard/app.html` and load the current fit/acknowledgment in `dashboard/product-specifications.js` whenever a specification revision is rendered.
3. Render all dynamic fit and provenance data as text/safely escaped content. Acknowledge only after a checked confirmation and only using the exact blocker list returned for the same current revision/hash.
4. Add a standalone Python test that creates temporary auth/state stores and a local `EarnOSHTTPServer`; use the existing browser-QA package through a separate Node driver so existing P1.4 edits to `tools/browser_qa/smoke.mjs` and `tests/test_pr7_dashboard_e2e.py` remain untouched.
5. Keep the test limited to fit disclosure and acknowledgment. Do not treat this as the missing P1.1 owner build/QA/export journey.

## Files

```text
ai_earn/workspace_api.py                                  # Read-only fit-ack lookup route
 dashboard/app.html                                       # Fit & delivery tab/pane
 dashboard/product-specifications.js                     # Fit/provenance rendering and explicit acknowledgment
 tests/test_product_specification_fit_browser_e2e.py     # Disposable authenticated server/API/browser regression
 tools/browser_qa/product_spec_fit.mjs                   # Separate Chromium driver; no edits to smoke.mjs
 specs/007-product-factory-owner-browser-evidence/        # This bounded Spec Kit feature
```

## Verification Plan

- First add API and browser regressions and demonstrate they fail before implementation.
- Verify wrong-owner GET returns 404 and stale revision/hash acknowledgment returns `409 fit_revision_stale` with no persisted record.
- Run the real Chromium test against the production dashboard assets and temporary local server; assert exact fit payload/hash, disabled-until-confirmed UI, persisted acknowledgment after reload, unverified draft provenance, zero unexpected failed requests/page errors/external requests, and explicit reporting of the unrelated optional pilot-policy 404 fallback.
- Run focused fit/specification tests, Node syntax check, Python compilation, and `git diff --check`.
- Record local dirty-worktree evidence only. Do not mark Feature 006 T010/T011 complete or claim P1.1 complete.
