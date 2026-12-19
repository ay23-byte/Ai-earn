# Implementation Plan: Start a Queued Product Factory Build from the Owner Dashboard

**Branch**: `arena/47701250-ai-earn` | **Date**: 2026-12-11 | **Spec**: [`spec.md`](spec.md)
**Mission pointer**: P1.1's next concrete gap after Feature 009: a queued, approved owner job cannot be started from dashboard job history.

## Summary

Add a confirmation-gated Start build action to the existing Product Factory job list. Use the existing authenticated `run` endpoint, serialize against repeated clicks in the UI, and render truthful server-QA / pending-browser status. Verify the action with a real authenticated Chromium session against a disposable owner-approved `website_asset` job.

## Technical Context

- **Language/Version**: Python 3.11+; browser driver uses the pinned Node 22 / Puppeteer / Chromium test-only package under `tools/browser_qa`.
- **Existing Components**: `ProductFactory.run_job`, authenticated Workspace API `POST .../factory/jobs/{id}/run`, `dashboard/app.js` job-history rendering and delegated action handler, `EarnOSHTTPServer`, and disposable SQLite test utilities.
- **Isolation**: Factory's existing server QA executes generated project tests inside the Linux user/mount/PID/network namespace with bounded resources. The browser itself interacts only with the local dashboard/API; no external HTTP(S) is allowed.
- **Constraints**: Do not change approval or run authorization semantics; do not add retries or external side effects; do not claim generated-app Chromium evidence from the dashboard's data-only preview.

## Verification Plan

1. Add the authenticated browser regression first. Verify a queued job exposes the action, a dismissed confirmation sends no POST, and an accepted confirmation starts the exact job.
2. Assert the response and persisted job state reflect server-side QA accurately, with browser QA still pending; then open the existing Product QA Studio for the same job.
3. Implement only the conditional action rendering, confirmation, run request, and result messaging in the existing dashboard.
4. Run the browser regression, full focused Product Factory/frontend suites, relevant generator/lifecycle checks, syntax/compile, Spec Kit prerequisites, and diff/whitespace checks.
5. Update the mission ledger/evidence. Keep full P1.1 and exact-candidate CI/PR status open until separately demonstrated and safely possible.
