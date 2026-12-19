# Product Factory owner review and exact-bound export — local evidence

- **Evidence date:** 2026-12-11 (supplied session date)
- **Branch:** `arena/47701250-ai-earn`
- **Local `HEAD`:** `7d1dd9893af782807f38ec9e86204f96a21e2419` (dirty; no candidate commit)
- **Feature:** 011 P1.1 owner review/export continuation after Feature 010 T005
- **Primary regression:** `tests.test_product_specification_fit_browser_e2e.ProductSpecificationFitBrowserE2ETests.test_ui_created_fit_acknowledged_spec_is_approved_queued_built_and_opened_in_qa_studio`

This is local dirty-worktree evidence only. The authenticated test uses one disposable job from UI-created specification through review/export; the Python fixture supplies only a synthetic owner-scoped product prerequisite. It does not recreate the specification, fit acknowledgment, approval/queue, build, or QA Studio handoff between stages. The browser test creates the specification and performs those UI actions once, then continues with the same job/revision/package through the existing isolated generated-app runner and owner review/export driver.

## Environment and boundaries

- Linux x86_64 (`e2b.local`), Python 3.11.2, Node 22.22.3, npm 10.9.8.
- Browser tooling is pinned by `tools/browser_qa/package-lock.json`: `@sparticuz/chromium` 158.0.1 and `puppeteer-core` 26.0.0; the smoke reported `HeadlessChrome/158.0.8127.0`.
- `npm ci --ignore-scripts --no-audit --no-fund` completed successfully in `tools/browser_qa`. `npm audit --audit-level=moderate` reported **0 vulnerabilities**.
- Optional cloud-test dependencies from `requirements-cloud.txt` were installed to `/tmp/ai-earn-cloud-qa-deps` only, to enable the fake-S3 presign integration test; they were not added to the repository or application runtime.
- Browser/API actions used the authenticated local server. The browser drivers block non-local HTTP(S); both reported `external_requests: []`. `AI_EARN_GENERATION_PROVIDER` and `AI_EARN_LIVE_AI_APPROVED` remained unset/empty. No live provider, external research source, publication, sale approval, production deployment, or customer data was used.
- Generated website execution stayed in the existing isolated runner and read-only project mount. Its synthetic contact-form interaction uses the runner's disposable temporary database, which is removed with the test state; no customer data or production/workspace data was used or written.

## Exact job and bound bytes

| Identity | Result |
|---|---|
| Product | `abe78d18927ac21e72a9e85b9a58de3c` |
| Specification | `36b4b8c7e07da16b5796fc8e8fedf9e2` |
| Approved revision ID | `19c3ed45434bf18076ca964e6860c6cc` |
| Approved revision SHA-256 | `bef2a8056aaaa03e4bdb19de0648f5b2e91a09f93cef81d07c2bb768d5388908` |
| Factory job | `747ca728bb69529dc33997a9773b0a96` |
| QA-bound package SHA-256 | `a21a8e8a2d42e233745813d78dc09789f6835900892eff9ca91816ae4cef98b5` |
| Downloaded ZIP | `synthetic_tutor_membership_website-v1.0.0.zip`, 58,543 bytes |

The revision and package identifiers above are from this single disposable run; they are not a persistent customer job or an exact-SHA CI artifact.

## Acceptance evidence

### Exact generated-job browser failure and recovery

The existing isolated generated-job Chromium runner captured the successful browser checks for this exact job/revision/package. The harness then persisted a separately labeled test-injected failure for `browser_interactions`; it was read back with HTTP 200 as `failed`, with the exact job ID, revision ID/hash, and package digest. Approval was refused with HTTP 400 (`domain_validation`) and the job remained in `quality_review`. The later real local browser result was persisted against the same binding and restored `browser_gate.status=passed`; the test asserted the check status was passed again. The injected failure was labeled as a test control, not a generated-app defect.

### No-provider refusal preserves draft provenance

An authenticated generation request for the same approved specification revision returned HTTP 409 `generation_provider_unavailable`. Readback showed no generation record, `draft_unverified` provenance, and `local_template` provider. The job, revision, and package bindings remained the same. No live provider or silent fallback was used.

### Failed review write, no false success, and retry/readback

The review/export Chromium driver intercepted the first exact-job `POST /api/v1/workspace/factory/jobs/747ca728bb69529dc33997a9773b0a96/browser-qa` and returned a synthetic HTTP 503. It verified the request included CSRF and idempotency headers and the exact revision ID/hash/package digest. The UI displayed the failure, retained the form, did not show owner sign-off, and did not perform a success readback. An explicit authenticated GET confirmed the pre-existing browser evidence was unchanged. A later owner-initiated retry issued one real POST, then the dashboard helper performed its exact-binding GET readback (HTTP 200). The persisted `manual_owner_review` item included the exact job/revision/package binding. This is an owner-claimed manual review, not independent attestation.

### Bound ZIP export and stale-binding refusal

QA Studio displayed the job ID, full revision ID/hash, and package digest. The exact-job Verify ZIP action returned HTTP 200 and the success toast. The authenticated download response returned HTTP 200 with `application/zip`; response-body SHA-256 and the file downloaded through the visible owner link both equaled the QA-bound package digest. Python verified ZIP integrity, unique archive paths, the exact revision ID/hash in `MANIFEST.json`, the manifest file set, and every listed file checksum. Independently tampering the stored QA revision ID and revision hash each caused the authenticated download route to refuse with HTTP 400 `domain_validation` and a revision-binding error; the original report was restored after each subcase.

The legacy unbound path remains conditional in the export context: when a job has no specification binding, revision-ID/hash matching is not imposed, while archive verification and the returned-byte digest comparison remain in place. This P1.1 browser run exercises the bound path; it is not a separate migration-fixture test for an old unbound job.

### Truthful final QA state

The final readback reported `server_passed=true` and `browser_gate.status=passed`, while the manual acceptance gate remained incomplete (`acceptance_gate.passed=false`). Overall QA remained `pending_review` and the job remained `quality_review`. The test explicitly asserts this; no sale approval, publication, or launch-readiness claim is made.

## Commands and results

- `npm ci --ignore-scripts --no-audit --no-fund` (from `tools/browser_qa`) — **passed**.
- `node tools/browser_qa/smoke.mjs` — **passed**, Chromium `HeadlessChrome/158.0.8127.0`; this is the data-only renderer smoke, separate from generated-app job evidence.
- `python3 -m unittest -v tests.test_product_specification_fit_browser_e2e.ProductSpecificationFitBrowserE2ETests.test_ui_created_fit_acknowledged_spec_is_approved_queued_built_and_opened_in_qa_studio` — **1 test passed, no skips** (60.373 s). It covers UI-created exact revision → build/QA Studio → isolated generated-job browser failure/recovery → provider refusal → 503 owner-review retry/readback → bound ZIP download and stale-revision refusal.
- `python3 -m unittest -v tests.test_product_specification_fit_browser_e2e.ProductSpecificationFitBrowserE2ETests.test_fit_ack_lookup_is_owner_scoped_and_stale_acknowledgment_is_refused tests.test_product_specification_fit_browser_e2e.ProductSpecificationFitBrowserE2ETests.test_authenticated_spec_studio_discloses_and_acknowledges_exact_fit_in_chromium tests.test_product_specification_fit_browser_e2e.ProductSpecificationFitBrowserE2ETests.test_unavailable_fit_fails_closed_in_authenticated_spec_studio_chromium` — **3 tests passed, no skips** (25.750 s).
- `PYTHONPATH=/tmp/ai-earn-cloud-qa-deps python3 -m unittest -q tests.test_pr3_product_factory tests.test_product_specifications tests.test_frontend_spa tests.test_pr106_cloud_api_s3_worker.TestCloudAPIFastAPI.test_cloud_api_end_to_end_s3_presign_worker_and_cross_tenant_isolation` — **64 tests passed, no skips** (60.337 s). The S3 presign path used its in-memory fake store; no S3 service was contacted.
- `npm audit --audit-level=moderate` (from `tools/browser_qa`) — **0 vulnerabilities**.
- `node --check` for `dashboard/app.js` and all three Product Factory browser drivers, and `python3 -m py_compile` for `ai_earn/product_factory.py`, `ai_earn/product_qa.py`, `ai_earn/workspace_api.py`, the touched Python tests, and the isolated job runner — **passed after the final code edits**.
- `SPECIFY_FEATURE_DIRECTORY=specs/011-product-factory-owner-review-export SPECIFY_FEATURE_NO_PERSIST=1 bash .specify/scripts/bash/check-prerequisites.sh` — **exit 0**; optional `research.md`, `data-model.md`, `contracts/`, and `quickstart.md` remain absent and were not required for this feature.
- `git diff --check` and explicit trailing-whitespace checks on the updated/untracked task, test, driver, and evidence files — **passed after documentation edits**.

A preliminary focused run without optional FastAPI/httpx dependencies reported one skip for the cloud/S3 integration. After installing the pinned optional cloud requirements to the temporary target above, the focused group was rerun with that integration enabled and had no skips.

The previous 20-second review/export timeout did not reproduce with the current direct QA-Studio opening and response/download driver. The first local rerun instead reached the final QA assertions and exposed an incorrect test expectation (`qa_report.passed=true`) despite intentionally incomplete manual acceptance. The driver was corrected to assert server QA and browser gate passed while the overall report stays `pending_review`; the successful run above passed. The passing run also logged two local-server `BrokenPipeError` response writes even though the browser driver recorded no unexpected failed requests or page errors; their cause was not established and they are not represented as an application pass/fail observation.

## Remaining limits

- This is a local dirty-worktree run on Python 3.11, not the hosted GitHub Linux/Python 3.13 workflow and not exact-candidate CI.
- No full unittest/static matrix, exact-SHA CI, pull request, or release certification was run.
- Human accessibility/content/legal review, market demand, commercial readiness, all-template role/workflow coverage, and production operations remain separate acceptance gates.
- Product QA remains `pending_review`; this run does not authorize sale, publication, deployment, or any external provider action.
