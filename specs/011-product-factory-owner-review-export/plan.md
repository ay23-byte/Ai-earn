# Implementation Plan: Product Factory Owner Review and Exact-Bound Export

**Branch**: `arena/47701250-ai-earn` | **Date**: 2026-12-11 | **Spec**: [`spec.md`](spec.md)
**Mission pointer**: P1.1 continuation after Feature 010 T005; no T005 recreation.

## Summary

Extend the existing authenticated UI-created job journey with a separate post-build owner-review/export leg. Add visible exact job/revision/package identity to Product QA Studio and the download action, preserve strict write/readback behavior on failed owner-review requests, and ensure bound ZIP downloads validate the current approved revision and bytes against the QA digest. Test injected browser failure and provider-unavailable behavior against the same owner-created job without live services.

## Technical Context

- **Runtime**: Existing Python local server, vanilla-JavaScript dashboard, SQLite test state, and pinned test-only Node/Puppeteer/Chromium.
- **Existing surfaces**: `ProductFactory._bound_job_context`, `record_browser_qa` / `read_browser_qa`, `WorkspaceAPI.factory_package_zip`, `dashboard/app.js` Product QA Studio/job history, Feature 010 T005 browser journey, and Feature 009 isolated generated-job browser runner.
- **Storage and identity**: Existing owner auth/state/artifact stores. The job's immutable approved revision ID/hash and QA package SHA-256 are authoritative; no new database table or provider is introduced.
- **Network boundary**: Local dashboard/API and loopback generated application only. Block all other HTTP(S); no public fetch, live provider, or user data.
- **Isolation**: If generated project code executes, use the existing disposable network/mount/PID namespace and read-only verified package tree. The failed browser case is a labeled test injection, not a claim of an actual generated-app defect.

## Constitution Check

- Reuse owner-scoped APIs, immutable spec revisions, the existing QA binding, and the existing isolated runner.
- Preserve fail-closed browser/write/provider behavior; report mocked/injected results as such.
- Do not claim provider verification, sale approval, publication, or deployment from a successful build, review, or ZIP download.
- Add tests before implementation and update the ledger with exact local commands and limitations.
- Preserve the mixed worktree; no blanket commit, force-push, or PR while no safe candidate exists.

## Implementation Sequence

1. Add red regressions to the existing T005 journey and QA browser driver: include a UI-added manual-review criterion, injected failed browser observation/approval refusal, failed review-write/no-overwrite, unavailable provider, exact review readback, exact ZIP export, and stale QA-binding download refusal.
2. Run the focused tests and capture the expected failures before changing runtime code.
3. Implement visible complete binding in QA Studio/export; make the bound download verify current revision ID/hash and package digest while retaining legacy behavior.
4. Run the UI-created journey, exact-job generated Chromium runner, review/export browser driver, Product Factory/frontend tests, syntax/compile, Spec Kit prerequisites, and diff checks.
5. Update tasks, ledger, and mission pointer with real results; leave exact-candidate CI and PR open unless a safe candidate can be established without disturbing the mixed worktree.
