# Implementation Plan: Product Factory Per-Job Browser QA Evidence Binding and Readback

**Branch**: `arena/47701250-ai-earn` | **Date**: 2026-12-11 | **Spec**: [`spec.md`](spec.md)
**Input**: Mission P1.1; mixed dirty worktree with no candidate commit SHA.

## Summary

Make the existing authenticated per-job browser-QA write identify the revision and package digest against which checks were collected, add an owner-scoped GET for persisted observations, and have the dashboard verify readback. Continue storing the evidence in the existing `product_jobs.qa_report_json` field; do not add a migration or new persistence subsystem.

## Technical Context

- **Language/Version**: Python 3.11+; dashboard vanilla JavaScript.
- **Primary Dependencies**: Existing `WorkspaceAPI`, `ProductFactory`, Product QA validator, and dashboard SPA.
- **Storage**: Existing disposable SQLite auth/state databases and local artifact store used by tests.
- **Testing**: Test-first API regression using synthetic observations; focused Product Factory and frontend tests; syntax/compile/lint and `git diff --check`.
- **Target Platform**: Local Python test environment; no new runtime dependency.
- **Project Type**: Existing authenticated Product Factory API/UI.
- **Constraints**: No live provider, external HTTP(S), production service, or generated-app browser claim. Keep unrelated dirty changes untouched.

## Constitution Check

- Resolve owner from the authenticated token and look up the job with the existing owner-scoped authorization transaction.
- Bind evidence to the exact job ID, immutable specification revision ID/hash, and package SHA-256; never trust a caller-provided owner ID.
- Verify package integrity before writing or returning current evidence, and fail closed on stale or malformed bindings.
- Treat submitted checks as untrusted bounded data. The regression's checks are synthetic fixtures, not browser observations from a real journey.
- Keep the remaining Product Factory P1.1 build/preview/review/export and negative-case matrix open.

## Architecture

1. Extend `POST /api/v1/workspace/factory/jobs/{job_id}/browser-qa` to require `specification_revision_id`, `specification_revision_hash`, and `package_sha256`.
2. Extend `ProductFactory.record_browser_qa` to compare the request binding with the authorized job, current specification binding, and verified package before updating the report. Persist `job_id` with the existing review metadata.
3. Add `GET /api/v1/workspace/factory/jobs/{job_id}/browser-qa`, returning `evidence: null` or a validated owner-scoped evidence object. Reject evidence whose job/revision/package/readback integrity is stale.
4. Update the dashboard write paths for preview checks and owner review to send the preview binding and perform an exact GET readback before success feedback.
5. Add a regression that creates a synthetic approved job and package in temporary state, submits synthetic check results, reads through a new API instance, and verifies missing/stale binding plus cross-owner refusals.

## Verification Plan

- Add the API regression first and capture its failure against the missing GET route.
- Verify exact readback of job ID, revision ID/hash, package SHA-256, and every submitted synthetic observation.
- Verify missing binding and stale revision ID, revision hash, or package digest return a client error without persisting evidence; verify a stale-digest replacement does not overwrite saved evidence and a different owner receives 404 on both read and write.
- Run the focused API test, frontend readback/race test, existing Product Factory and dashboard regressions, JavaScript syntax, Python compile, Ruff where available, and `git diff --check`.
- Record local dirty-worktree evidence only. This does not establish a real Chromium Product Factory job journey, approved preview/review/export, exact-candidate CI, or full P1.1 acceptance.
