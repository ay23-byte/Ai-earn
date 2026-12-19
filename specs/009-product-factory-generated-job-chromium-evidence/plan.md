# Implementation Plan: Product Factory Generated-Job Chromium Evidence

**Branch**: `arena/47701250-ai-earn` | **Date**: 2026-12-17 | **Spec**: [`spec.md`](spec.md)
**Input**: Mission P1.1 immediate next action; no clean candidate SHA.

## Summary

Extend the current per-job evidence binding contract so a caller explicitly distinguishes data-only-preview checks, generated-application Chromium checks, and manual review. Persist the value as an owner claim and state that the server validates the exact owner/job/revision/package context, not the provenance of the browser. Add one focused real-Chromium test against the actual website project packaged by a temporary Product Factory job.

## Technical Context

- **Language/Version**: Python 3.11+; Node 22; pinned `puppeteer-core` and `@sparticuz/chromium` under the test-only `tools/browser_qa` package.
- **Primary Dependencies**: Existing `WorkspaceAPI`, `ProductFactory`, `EarnOSHTTPServer`, Product QA namespace runner, dashboard Product QA helper, and browser-QA test package.
- **Storage**: Disposable SQLite auth/state stores, temporary owner artifact directory, temporary generated-app SQLite database.
- **Testing**: Python unittest creates the job; `unshare` runs a separate local API/app/browser scenario in user/network/mount/PID namespaces; Chromium writes and reads via the authenticated production dashboard helper.
- **Constraints**: No live provider, external HTTP(S), production service, generated project writes, ambient credentials, or arbitrary provider-generated code. Do not approve for sale or export. Keep full P1.1 open.

## Verification Plan

1. Add the missing real generated-job browser regression first; confirm it fails while the browser driver/source distinction is absent.
2. Build a deterministic `business_website` package with the existing Product QA sandbox and preserve its exact package digest/revision binding.
3. Run the generated server only from a read-only extracted package inside loopback-only `unshare` isolation; pass a minimal environment and store app data outside the project directory.
4. Use Chromium against actual home/services/contact routes, native form states and local submission, semantic/keyboard indicators, mobile layout, and navigation timing. Block and fail on external requests, browser errors, or unexpected local failures.
5. Use the production dashboard's authenticated browser-check helper for the exact job and verify its GET readback; also assert wrong-owner 404 and stale-digest no-overwrite.
6. Run the isolated Chromium regression, relevant Product Factory/API/SPA tests, JS syntax, Python compile, Spec Kit prerequisites, and whitespace/diff checks. Ruff is optional only if available.
7. Record raw local source identity and exact command/output. Do not claim exact-candidate CI, OS-level Chromium sandbox evidence, full P1.1 acceptance, or release approval.
