# Product Factory Browser Evidence Binding — Local Evidence

- **Date:** 2026-12-11 UTC
- **Scope:** Synthetic per-job browser-QA write/read binding slice for mission P1.1; [`specs/008-product-factory-job-browser-evidence/`](../specs/008-product-factory-job-browser-evidence/).
- **Source identity:** Active branch `arena/47701250-ai-earn`, local `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419`; `git status --short` reported 163 mixed-worktree entries and zero staged paths. There is no candidate commit SHA or exact-candidate CI result.

## Requirement and boundary

The next P1.1 requirement was an authenticated synthetic Product Factory owner-job browser-QA evidence write/read path bound to one exact job, approved specification revision, and package digest. The regression uses a disposable owner, website job, generated package, and synthetic check values. It does not run Chromium against that Product Factory job, and synthetic observations are not evidence of real browser behavior.

No live provider or external HTTP(S) was contacted. Existing local HTTP lifecycle coverage uses loopback only. The generated-project test runner was stubbed in the new focused regression so generated application code was not executed there.

## Changes

- `POST /api/v1/workspace/factory/jobs/{job_id}/browser-qa` now requires the caller's `specification_revision_id`, `specification_revision_hash`, and `package_sha256`. The service checks the revision against the owner-scoped job binding and the digest against the server-verified package before applying observations. The authenticated owner is derived from the session; the request has no owner-ID field.
- The persisted `browser_review` now includes the exact job ID alongside revision ID/hash, package digest, acceptance hash, and timestamp. The existing `product_jobs.qa_report_json` remains the persistence store; no migration was added.
- Added owner-scoped `GET /api/v1/workspace/factory/jobs/{job_id}/browser-qa`. It returns `evidence: null` when no observation is stored. For a saved record it rechecks ownership, revision binding, QA-report consistency, and package integrity/digest, refusing unbound or stale evidence.
- The Product QA dashboard sends the binding returned by its preview model on both browser-check and owner-review writes. It performs a GET readback and checks the exact job/revision/package and submitted observation values before showing success.
- Added Feature 008 spec, plan, API contract, tasks, and this evidence report. The new work reuses existing job state and adds no runtime dependency.

## Test-first evidence

Before implementation, the new regression failed at the missing read route:

```text
PYTHONPATH=. python3 -m unittest -v tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_browser_qa_persists_exact_job_revision_and_package_binding
```

Observed failure: expected `200`, received `404` with `Product factory route not found.` After implementation, the same test verifies an empty read, missing-binding refusal, stale revision-ID, stale revision-hash, and stale package-digest refusal before evidence exists, stale-digest refusal against an existing record (no overwrite), valid exact-bound write, exact readback through a fresh `WorkspaceAPI` instance, and cross-owner 404 for both GET and POST.

## Verification

| Command | Result |
|---|---|
| `PYTHONPATH=. python3 -m unittest -v tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_browser_qa_persists_exact_job_revision_and_package_binding tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_all_formats_manifest_verify_and_http_lifecycle` | **2 tests passed, no skips** (8.585 s on final rerun after adding stale revision-ID/hash rejection). Includes the new synthetic exact-binding regression and the existing loopback HTTP lifecycle's session-authenticated POST/GET readback and cross-owner GET refusal. |
| `PYTHONPATH=. python3 -m unittest -v tests.test_frontend_spa` | **29 tests passed, no skips** (0.126 s on final rerun), including the browser-QA submit/readback binding and stale-view race regression. |
| `PYTHONPATH=. python3 -m unittest -v tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_browser_qa_persists_exact_job_revision_and_package_binding` | **1 test passed, no skips** (3.094 s isolated rerun; this regression is also included in the combined final run above). |
| `PYTHONPATH=. python3 -m unittest -v tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_browser_qa_persists_exact_job_revision_and_package_binding tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_all_formats_manifest_verify_and_http_lifecycle tests.test_pr3_product_factory.PR3ProductFactoryTests.test_allowlisted_repair_requires_approval_of_exact_diff_and_retests_package` | **3 tests passed, no skips** (12.289 s). |
| `PYTHONPATH=. python3 -m unittest -v tests.test_pr4_marketplace.PR4MarketplaceTests.test_website_publication_requires_all_six_browser_checks_including_performance` | **1 test passed, no skips** (3.582 s). |
| `PYTHONPATH=. python3 -m unittest -v tests.test_product_lifecycle.ProductLifecycleTests.test_factory_release_approval_crash_reconciles_and_replays_bound_evidence tests.test_product_lifecycle.ProductLifecycleTests.test_factory_repair_uses_durable_lifecycle_number_not_qa_history` | **2 tests passed, no skips** (6.503 s). |
| `node --check dashboard/app.js` | Passed. |
| `python3 -m py_compile ai_earn/product_factory.py ai_earn/workspace_api.py tests/test_pr3_product_factory.py tests/test_frontend_spa.py` | Passed. |
| `SPECIFY_FEATURE_DIRECTORY=specs/008-product-factory-job-browser-evidence SPECIFY_FEATURE_NO_PERSIST=1 python3 .specify/scripts/python/check_prerequisites.py --json --require-tasks --include-tasks` | Passed; Spec Kit found `contracts/` and `tasks.md` without persisting feature metadata. |
| `git diff --check` | Passed. |
| Custom whitespace scan on implementation, test, ledger/evidence, and Feature 008 files | Clean; the broader scan's only findings are the intentional Markdown hard breaks on lines 3–5 of `docs/PROJECT_COMPLETION_PROMPT.md`. |
| Ruff | Not run; Ruff was unavailable in the current environment. |

The API test constructs a disposable local Product Factory job and package, then submits fixture observations labelled as synthetic. The existing HTTP lifecycle separately verifies authenticated local loopback POST/GET integration. No actual Product Factory Chromium observations, generated-app journey, export, full failure matrix, full test suite, or external provider check was performed.

## Status and next work

- **This slice:** API/UI binding and persisted readback are implemented and locally tested on the dirty worktree.
- **P1.1:** remains **PARTIALLY_IMPLEMENTED / OPEN**. The complete authenticated owner journey—actual Chromium observations against the generated Product Factory app, approved build, preview/review, and export—remains open. Failed-browser, failed-request, broader wrong-owner/stale-package, and unverified-provider cases remain open.
- **Candidate CI / PR:** no exact-candidate CI was run, and no focused PR was opened. The mixed dirty branch is not safe to publish as a focused candidate; no files were staged, no commit or push was made, and nothing was merged.
- **Next bounded task:** collect actual browser observations through the authenticated Product Factory owner flow, then proceed separately through approved build, preview/review, export, and the remaining negative cases. Keep all live-provider and external HTTP(S) actions out of scope.
