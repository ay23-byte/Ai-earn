# Product Specification → Factory Build → QA Studio — Local Evidence

- **Evidence date:** 2026-12-11 (supplied session date)
- **Branch:** `arena/47701250-ai-earn`
- **Local `HEAD`:** `7d1dd9893af782807f38ec9e86204f96a21e2419` (dirty; not a candidate commit)
- **Feature task:** Feature 010 T005; P1.1 integration follow-up
- **Browser regression:** `tests.test_product_specification_fit_browser_e2e.ProductSpecificationFitBrowserE2ETests.test_ui_created_fit_acknowledged_spec_is_approved_queued_built_and_opened_in_qa_studio`

## Scope exercised

An authenticated Chromium session used temporary auth/state stores, a local dashboard server, a synthetic owner-scoped product, and the deterministic local specification template. Python created **only the product prerequisite** needed to link a specification. The test asserted the factory job list was empty before Chromium started. It did not create a specification, approve a revision, or construct a queued job in Python.

The browser then:

1. Created the `website_asset` specification through the Spec Studio form, linked to that owner product (`201`). The draft remained labeled `draft_unverified`; no live provider or research source was called.
2. Requested the fit evaluation for the created revision and disclosed **16 blocking requirements**. The owner acknowledged the displayed blocking set for the exact revision ID and SHA-256 (`201`).
3. Reloaded Spec Studio, opened that exact specification, and verified the acknowledgment persisted for the same revision/hash.
4. Used the explicit review checkbox and Spec Studio approval action (`200`), then the separate explicit queue confirmation (`201`). Approval and queue request bodies were asserted to contain the exact same revision ID/hash. The returned job was `generation_queued` / `queued`, with no package.
5. Opened the Digital Products dashboard. Dismissing Start build confirmation sent **zero** run requests and a fresh jobs read confirmed the same job remained queued/package-free. Accepting the job-specific confirmation sent exactly **one** existing authenticated run request, with CSRF and idempotency headers.
6. Opened Product QA Studio for the job returned by the Spec Studio queue call. The preview API and UI displayed that same job ID, revision ID, and full bound revision hash.

The server-side build and QA passed. The job reached `quality_review` / `completed`; QA Studio truthfully reported **`Preview browser: not_run`** and **`Overall: pending_browser`** (acceptance checks were 4/4). The isolated preview was labeled **data-only**. No generated application was executed in Chromium, no per-job browser observations were recorded, and no sale approval, publication, or export was performed.

## Recorded browser result

```json
{
  "product_id": "669aadac5d99d230a2e11fe88e8486df",
  "specification_id": "bb324b2791a2a417d3b348c796c9204a",
  "revision_id": "cb633835183ae782f1291b16ec14fb2b",
  "revision_hash": "6270e9f22be32589b73a1285ec08b51638ad6a6db744ac4eb71c032c697ab513",
  "job_id": "495e631bb9139d219c2e1ffa5ab4c186",
  "package_sha256": "e636253a0e82679c46e9383930687f640db71bc826dab10bb66e99f8dfeceae7",
  "create_status": 201,
  "acknowledgment_status": 201,
  "acknowledgment_persisted_after_reload": true,
  "approval_status": 200,
  "queue_status": 201,
  "cancelled_run_requests": 0,
  "accepted_run_requests": 1,
  "run_status": 200,
  "stage": "quality_review",
  "status": "completed",
  "server_qa_passed": true,
  "qa_status": "pending_browser",
  "browser_gate_status": "not_run",
  "preview_studio_opened": true,
  "preview_is_data_only": true,
  "qa_studio_job_id": "495e631bb9139d219c2e1ffa5ab4c186",
  "qa_studio_revision_id": "cb633835183ae782f1291b16ec14fb2b",
  "qa_studio_revision_hash": "6270e9f22be32589b73a1285ec08b51638ad6a6db744ac4eb71c032c697ab513",
  "external_requests": [],
  "failed_requests": [],
  "page_errors": [],
  "matched_optional_pilot_policy_404s": 3
}
```

The three optional `GET /api/v1/pilot/policy` 404 responses were matched one-for-one with the known fallback console errors. No other failed browser requests, unexpected page errors, or external HTTP(S) requests were observed. The browser request interceptor blocked any non-local HTTP(S) request; none was attempted.

## Verification

- `python3 -m unittest -v tests.test_product_specification_fit_browser_e2e` — **4 tests, OK, no skips** (44.618 s). This includes fit owner-isolation/stale-revision coverage, the normal authenticated fit/ack browser flow, controlled unavailable-fit fail-closed coverage, and this full Spec Studio-to-QA Studio journey.
- `node --check tools/browser_qa/product_spec_fit.mjs` — passed.
- `python3 -m py_compile tests/test_product_specification_fit_browser_e2e.py` — passed.
- `git diff --check` over the changed browser/test/task/evidence/ledger files — passed.

These results apply only to the local dirty worktree. No full-suite run, exact-candidate CI, PR, or release certification is claimed.

## Remaining boundaries at the time of this Feature 010 run

That increment closed the browser-driven creation → fit acknowledgment → exact-revision approval/queue → dashboard Start build → QA Studio join-up only. At that point, human review/export and the failed-browser/request/provider matrix were still open. Feature 009's exact-package generated-app Chromium observations remained a distinct contract; the data-only QA preview was not that evidence. No live provider, external research request, marketplace action, deployment, or publication was used or authorized.

## Feature 011 continuation — owner review/export

A later local continuation extended the same authenticated UI-created journey through the isolated generated-job Chromium failure/recovery case, no-provider refusal, a failed-then-successful owner-review write/readback, exact-bound ZIP download verification, and stale revision-binding refusal. It passed locally on the dirty worktree with the exact job/revision/package and honest `pending_review` state. Full run identifiers, checks, commands, diagnostics, and remaining limits are in [`PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE.md`](PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE.md).

The Feature 010 results above remain an earlier test snapshot; the Feature 011 continuation does not establish exact-candidate CI, sale approval, publication, launch readiness, or completion of broader owner acceptance.
