# Product Factory Generated-Job Chromium Evidence — Local Increment

- **Date:** 2026-12-17 UTC
- **Feature:** [`specs/009-product-factory-generated-job-chromium-evidence/`](../specs/009-product-factory-generated-job-chromium-evidence/)
- **Mission status:** P1.1 remains **PARTIALLY_IMPLEMENTED / OPEN**.
- **Source identity:** Local branch `arena/47701250-ai-earn`, `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419`; the mixed worktree remains dirty and has no candidate commit SHA. The remote same-name branch is at `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8`; no PR is currently open. This result is local dirty-worktree evidence, not exact-SHA CI.

## Scope demonstrated

One disposable owner-approved `website_asset` Product Factory job was generated with the existing server-side QA sandbox. The regression extracted the exact package bytes after digest verification, mounted the generated project tree read-only inside a Linux user/network/mount/PID namespace, started its generated `business_website` server with a separate temporary SQLite database and a minimal environment, and used real local headless Chromium against that running app.

Chromium opened Home, Services, About, and Contact; checked the actual contact form's empty/invalid/valid states; submitted a synthetic contact message through the generated app's local API; verified the saved row in the separate app database; checked landmarks, labels, keyboard skip-link and mobile navigation, responsive widths, and `PerformanceNavigationTiming`; and recorded all six required observations. The same browser session then opened the production Product QA Studio and submitted/read back the observations through its production helper for the exact job, approved revision, and package.

This is not the full dashboard-led specification-to-export journey. The test uses the repository's approved-specification helper and job queue to create its disposable fixture; it does not approve the job for sale or perform an export.

## Test-first implementation

The fixed harness first demonstrated the missing contract: before the source field existed, Chromium had successfully exercised the generated app, but the regression failed because the persisted `browser_review.observation_source` was `undefined` rather than `generated_application_chromium`. The initial harness also caught and corrected a test-only CSS expectation (`display: flex`, not `inline-flex`) for the generated mobile menu; no application CSS change was made for that assertion.

The implementation then:

- requires an allow-listed `observation_source` on authenticated HTTP writes: `sandboxed_data_preview`, `generated_application_chromium`, or `manual_owner_review`;
- validates source/check-type consistency server-side and persists the declaration separately as `browser_review.observation_source`;
- states in `evidence_note` that the source is an owner claim and that the service validates owner/job/revision/report/package binding, not Chromium execution or provenance;
- updates the production dashboard helper to send and verify the source on preview/manual writes; and
- tests actual generated-application observations through that same production helper.

Internal service-only calls may omit a source declaration; their persisted review note explicitly remains unattributed. The HTTP API does not accept that omission.

## Exact observed run

Command:

```text
python3 -m unittest -v tests.test_product_factory_generated_job_browser_e2e
```

Result: **1 test passed, no skips**, 17.659 seconds. The test emitted this bounded evidence summary:

```json
{"check_ids":["browser_accessibility","browser_console_errors","browser_interactions","browser_navigation","browser_performance","browser_responsiveness"],"external_requests":0,"failed_requests":0,"job_id":"8fc973f9f2bd4e0603010826f30142b6","local_contact_message_persisted":true,"observation_source":"generated_application_chromium","package_sha256":"04582ace26f5bdd4ddf5f3ff19d00a9078486c4bd366d43849f49a480fec7fa4","package_tree_read_only":true,"specification_revision_hash":"c9a1899b013b7c418ae2b9b8e41452439aa50e29f5b6d594c2f54153091bbbd4","specification_revision_id":"94e05f3b6bf61415683a730e9dd8f7fb","stale_package_status":400,"template_id":"business_website","wrong_owner_statuses":[404,404]}
```

Assertions also confirmed that wrong-owner GET and POST return the same generic 404 error, stale-package POST fails specifically on the changed package digest, and the owner's exact persisted evidence remains byte-for-byte-equivalent at the JSON structure after that refused overwrite. Readback verified the job ID, revision ID/hash, package digest, all six check results, and owner-claimed source.

The browser QA source is **not** a cryptographic attestation: a caller can declare an origin. Chromium was launched with the pinned test package and its required `--no-sandbox` setting; this result does not prove an OS-level Chromium sandbox. The generated project itself was confined by the isolated network/mount namespace and read-only project bind mount; the app environment did not inherit Ai-earn sessions, provider credentials, or host proxy settings. The driver blocked and monitored non-local HTTP(S); no external or failed browser requests occurred.

## Focused verification

| Command | Result |
|---|---|
| `python3 -m unittest -v tests.test_product_factory_generated_job_browser_e2e` | **1 passed, no skips**; actual generated-job Chromium + authenticated helper/write/readback and negative cases. |
| `python3 -m unittest -v tests.test_pr3_product_factory tests.test_frontend_spa` | **39 passed, no skips** (29.093s); full focused modules cover source allowlist/mismatch, exact persistence, preview-helper race/source, Product Factory HTTP lifecycle, and frontend regressions. The existing corrupt-ZIP test emitted a `zipfile` duplicate-name warning and passed. |
| `python3 -m unittest -v tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_browser_qa_persists_exact_job_revision_and_package_binding tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_all_formats_manifest_verify_and_http_lifecycle tests.test_frontend_spa` | **31 passed, no skips**; earlier focused selection with the same binding and lifecycle cases. |
| `python3 -m unittest -v tests.test_earn_os_engines.EarnOSEnginesTests.test_phase_e_all_five_product_generators_qa_and_zip_packaging tests.test_pr4_marketplace.PR4MarketplaceTests.test_website_publication_requires_all_six_browser_checks_including_performance tests.test_product_lifecycle.ProductLifecycleTests.test_factory_release_approval_crash_reconciles_and_replays_bound_evidence tests.test_product_lifecycle.ProductLifecycleTests.test_factory_repair_uses_durable_lifecycle_number_not_qa_history tests.test_deployment_engine.DeploymentEngineTests.test_workspace_api_routes_create_list_and_download_manual_release` | **5 passed, no skips**; direct service callers, approval/lifecycle, and deployment regressions remain valid. |
| `node --check dashboard/app.js`, `node --check tools/browser_qa/product_factory_job_chromium.mjs` | Passed. |
| `python3 -m py_compile ai_earn/product_factory.py ai_earn/workspace_api.py tests/test_product_factory_generated_job_browser_e2e.py tests/test_pr3_product_factory.py tests/test_frontend_spa.py tools/browser_qa/product_factory_job_runner.py` | Passed. |
| `SPECIFY_FEATURE_DIRECTORY=specs/009-product-factory-generated-job-chromium-evidence SPECIFY_FEATURE=arena/47701250-ai-earn SPECIFY_FEATURE_NO_PERSIST=1 python3 .specify/scripts/python/check_prerequisites.py --json --require-spec --require-tasks --include-tasks` | Passed; required spec/plan/tasks paths resolve and no feature metadata was persisted. |
| `git diff --check` plus a whitespace/newline audit of the new Markdown/spec files | Passed. |
| Ruff | **Not run**; `ruff` is unavailable in this environment. |

The test fixture is synthetic, but the reported browser observations are from the real generated Product Factory package running in Chromium; they are not synthetic preview checks or provider output. The API independently verifies resource binding only. No live provider, external HTTP(S), publication, sale approval, customer communication, deployment, payment, or production action occurred.

## GitHub and candidate boundary

A paginated Actions query found successful Python and Cloud Staging workflows on the current base `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419` (runs [48620796765](https://github.com/ay23-byte/Ai-earn/actions/runs/48620796765) and [48620796422](https://github.com/ay23-byte/Ai-earn/actions/runs/48620796422), 2026-12-10). Those checks predate this uncommitted implementation and do **not** validate it. Latest retrieved `main` runs are [49848037353](https://github.com/ay23-byte/Ai-earn/actions/runs/49848037353) and [49848037326](https://github.com/ay23-byte/Ai-earn/actions/runs/49848037326) on `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`; the same-name remote branch's recent successful runs are on `81efe371...`. They also do not validate this worktree. GitHub returned no open PRs.

No commit, push, or PR was made. The local branch is behind the same-name remote branch and the worktree contains broad unrelated dirty changes. Creating a candidate safely would require resolving those pre-existing changes without resetting, rebasing, switching branches, or blanket-committing them; that is outside this bounded evidence slice.

## Remaining P1.1 work

P1.1 remains open. This increment does not cover the complete authenticated owner journey from dashboard specification authoring/editing and fit acknowledgment through build/review/export, nor failed-browser/request, stale-revision, provider-unverified, or human accessibility acceptance. Continue that journey in separate test-first increments; preserve the no-live-provider/no-external-action boundary and do not call the full Product Factory or project complete.
