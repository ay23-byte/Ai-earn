# Product Factory Dashboard Build Action — Local Evidence

- **Evidence date:** 2026-12-11 (supplied session date)
- **Feature:** [`specs/010-product-factory-dashboard-build-action/`](../specs/010-product-factory-dashboard-build-action/)
- **Branch:** `arena/47701250-ai-earn`
- **Local `HEAD`:** `7d1dd9893af782807f38ec9e86204f96a21e2419` (dirty; this is not a candidate commit)

## Scope demonstrated

An authenticated Chromium session exercised the actual dashboard and local Workspace API against temporary SQLite/auth state and one disposable owner-approved, already-queued `website_asset` job. The UI offered Start build for that job, requested explicit confirmation, and sent no run POST when the confirmation was dismissed. A subsequent owner-scoped jobs read confirmed the same job remained `generation_queued` / `queued` with no package. After accepting confirmation, the dashboard sent exactly one same-origin POST to the existing authenticated `/run` route with CSRF and idempotency headers and an empty JSON body. The action was disabled before dispatch and disappeared after the job left the queued state.

The existing Product Factory runner built the package and its server-side QA passed. The owner dashboard reported the actual review state and opened the existing Product QA Studio for the same job and specification revision. The QA report was `pending_review`; its preview-browser gate was `not_run`. The Studio labeled its preview **data-only** and displayed the exact revision identifier plus the first 16 characters of the SHA-256 bound to that revision. This was not generated-project Chromium execution, sale approval, publication, or export.

## Recorded browser result

The final local run emitted:

```json
{"accepted_run_requests":1,"browser_gate_status":"not_run","cancelled_run_requests":0,"external_requests":[],"job_id":"d661beef0c9f67cfa81735a0d847f440","optional_policy_fallbacks":1,"package_sha256":"6b402b7074c7e506622b83441ddfa543a1ae86b7d296269647bbea4b36f55c26","page_errors":[],"preview_is_data_only":true,"preview_studio_opened":true,"qa_status":"pending_review","queued_after_cancel":{"has_package":false,"http_status":200,"stage":"generation_queued","status":"queued"},"revision_hash":"c9a1899b013b7c418ae2b9b8e41452439aa50e29f5b6d594c2f54153091bbbd4","revision_id":"d2a9b1248e159353acc597469be040da","run_status":200,"server_qa_passed":true,"stage":"quality_review","status":"completed"}
```

The one optional `GET /api/v1/pilot/policy` 404 fallback was accounted for explicitly. The test also asserted no failed browser requests, unexpected console errors, page errors, or external HTTP(S) requests. Temporary auth/state/package data was isolated to the test fixture.

## Verification commands

- `python3 -m unittest -v tests.test_product_factory_owner_build_browser_e2e tests.test_pr3_product_factory tests.test_frontend_spa` — **40 tests, OK, no skips**.
- `python3 -m unittest -v tests.test_app_generator tests.test_product_lifecycle` — **22 tests, OK, no skips**.
- `python3 -m unittest -v tests.test_product_specification_fit_browser_e2e tests.test_product_factory_generated_job_browser_e2e` — **4 tests, OK, no skips**.
- `node --check dashboard/app.js` and `node --check tools/browser_qa/product_factory_owner_build.mjs` — passed.
- `python3 -m py_compile tests/test_product_factory_owner_build_browser_e2e.py tests/test_pr3_product_factory.py ai_earn/workspace_api.py ai_earn/product_factory.py` — passed.
- Spec Kit implementation prerequisites (`check_prerequisites.py --json --require-tasks --include-tasks`, with Feature 010's explicit directory/no-persist environment) — passed; the Feature 010 `checklists/` directory is absent.
- `git diff --check` — passed. `tools/browser_qa/node_modules/` is ignored by its nested `.gitignore` and is now excluded from the Docker build context via `.dockerignore`.

These are local dirty-worktree checks, not exact-SHA CI. Ruff was not run. Full unittest discovery was not run in this increment.

## Boundaries and next work

This isolated build regression starts from a synthetic job created by test helpers; it does not itself exercise Spec Studio's browser-driven creation, fit acknowledgment, owner approval, and queue actions. It stops at Product QA Studio: it does not execute the generated application in Chromium, write new per-job browser observations, complete human review/export, or cover the remaining failed-browser/request/provider matrix. The `observation_source` field is not evidence in this test and must not be described as Chromium provenance.

The separate Feature 010 T005 integration regression now connects the browser-created linked specification, fit acknowledgment, exact-revision approval/queue, dashboard Start build, and same-job/revision QA Studio readback. See [`PRODUCT_SPEC_FACTORY_BROWSER_JOURNEY_EVIDENCE.md`](PRODUCT_SPEC_FACTORY_BROWSER_JOURNEY_EVIDENCE.md) for that run and its distinct `pending_browser` / `not_run` QA state. P1.1 remains open for human review/export and the remaining negative cases. Exact-candidate CI and a focused PR remain blocked until a safe candidate can be formed from the mixed dirty worktree; no PR was opened.
