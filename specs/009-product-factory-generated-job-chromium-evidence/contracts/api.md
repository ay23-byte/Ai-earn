# API Contract Extension: Browser Observation Source

This feature extends `POST /api/v1/workspace/factory/jobs/{job_id}/browser-qa` from [Feature 008](../../008-product-factory-job-browser-evidence/contracts/api.md).

## Required request field

`observation_source` is a required, bounded enum:

- `sandboxed_data_preview` — the dashboard's data-only, opaque-origin preview renderer.
- `generated_application_chromium` — owner-claimed observations from the generated website application.
- `manual_owner_review` — owner-claimed manual review evidence (including the existing `human_review_plan` check).

The selected source must agree with the submitted check type: browser checks use one of the first two values; a manual-review check uses `manual_owner_review`. Unknown or inconsistent values are rejected before persistence.

## Persisted metadata

`browser_review.observation_source` records the owner's declared source. It is not server verification. `browser_review.evidence_note` must state that the server verifies authentication, owner/job binding, approved revision ID/hash, QA report consistency, and current package SHA-256; it does not independently verify Chromium execution, inspect the browser process, or prove that a submitted observation came from the declared source.

The existing response envelope, observation fields, and stale-binding / owner-isolation behavior remain unchanged. Readback returns the declared source within `browser_review`.
