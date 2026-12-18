# Product Specification Fit Disclosure — Local Evidence

**Date:** 2026-12-11 UTC
**Scope:** First bounded slice of mission P1.1, specified in [`specs/007-product-factory-owner-browser-evidence/`](../specs/007-product-factory-owner-browser-evidence/).
**Source identity:** active branch `arena/47701250-ai-earn`, local `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419`; worktree remains mixed and dirty. No commit SHA represents this slice. GitHub was checked after the local run: there are no open PRs; the remote same-name branch remains at `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8` (merged PR #144). No push or PR was made.

## Requirement and gap

P1.1 requires authenticated owner browser evidence across a real Product Factory build, generated-app QA, preview/review, and export, with evidence bound to the exact job/revision/package. Before this slice, deterministic fit evaluation and exact-revision acknowledgment were implemented server-side, but Spec Studio did not disclose or acknowledge fit. The API also did not expose the already persisted acknowledgment for read-only UI refresh.

This increment adds the owner-scoped lookup and the Spec Studio fit/disclosure/acknowledgment surface. It is **not** completion of P1.1: there is no Product Factory job build, generated-code browser run, per-job QA write, preview/review, export, or full negative-case journey in this slice.

## Changes

- Added read-only `GET /api/v1/workspace/product-specifications/{id}/fit/acknowledgment?revision_id=...`. It delegates to the existing owner-authorized engine lookup and returns `null` for an unacknowledged revision.
- Added Spec Studio “Fit & delivery” tab with exact revision/hash and selected template, requirement-by-requirement status, exact missing functionality for blockers, and a checked-by-default-off confirmation gate. A write sends only the blocking set returned for that exact revision/hash.
- The UI fails closed for unavailable, malformed, mismatched, or non-evaluable fit; unavailable fit never renders an active acknowledgment control. It verifies any stored acknowledgment against the current exact revision/hash and blocker set.
- Exposed draft mode/provider/verification metadata and field provenance/assumptions with text-safe rendering. A local structured draft is explicitly shown as `draft_unverified`; provider metadata is not presented as market or generated-app verification.
- Added authenticated API/Chromium coverage for persisted acknowledgment after reload, cross-owner 404, stale-revision 409 with no write, and a controlled evaluator-unavailable response that leaves acknowledgment disabled and hidden.
- Clarified [`WORKTREE_INVENTORY_2026-12-11.md`](WORKTREE_INVENTORY_2026-12-11.md) as a baseline snapshot dated 2026-12-11. The 2026-12-14 audit artifact remains untouched and is labeled future-dated relative to that snapshot; the old 259-path enumeration does not include this later slice.

**Files touched by this slice:**

- API/UI/tests: `ai_earn/workspace_api.py`, `dashboard/app.html`, `dashboard/product-specifications.js`, `tests/test_product_specification_fit_browser_e2e.py`, `tools/browser_qa/product_spec_fit.mjs`.
- Feature artifacts: `specs/007-product-factory-owner-browser-evidence/spec.md`, `plan.md`, `tasks.md`, `contracts/api.md`.
- Mission/evidence: `docs/PRODUCT_SPECIFICATION_FIT_DISCLOSURE_EVIDENCE.md`, `docs/COMPLETION_LEDGER.md`, `docs/PROJECT_COMPLETION_PROMPT.md`, `docs/WORKTREE_INVENTORY_2026-12-11.md`.

## Test-first evidence and commands

Before implementation, the new API regression failed because the acknowledgment lookup returned `404 Product specification route not found`. The new browser regression also failed waiting for the absent fit/provenance surface. After implementation:

| Command | Result |
|---|---|
| `PYTHONPATH=. python3 -m unittest -v tests.test_product_specification_fit_browser_e2e` | **3 tests, OK, no skips** (22.867 s). Includes real authenticated Chromium/API happy path, unsaved-edit fail-closed UI case, fit-unavailable browser case, and owner/stale API regression. |
| `PYTHONPATH=. python3 -m unittest -v tests.test_product_fit tests.test_product_fit_acknowledgment tests.test_product_fit_gate tests.test_product_specifications` | **90 tests, OK, no skips** (77.845 s). |
| `PYTHONPATH=. python3 -m unittest -v tests.test_frontend_spa` | **29 tests, OK, no skips** (0.179 s). |
| `node --check dashboard/product-specifications.js && node --check tools/browser_qa/product_spec_fit.mjs` | Passed. |
| `python3 -m py_compile ai_earn/workspace_api.py tests/test_product_specification_fit_browser_e2e.py` | Passed. |
| `PYTHONPATH=/tmp/ai-earn-ruff-0.17.5 python3 -m ruff check ai_earn/workspace_api.py tests/test_product_specification_fit_browser_e2e.py` | Ruff 0.17.5: **All checks passed**. Ruff was installed under `/tmp` only; no runtime dependency or repository package was added. |
| `git diff --check` | Passed. |
| `SPECIFY_FEATURE_DIRECTORY=specs/007-product-factory-owner-browser-evidence SPECIFY_FEATURE_NO_PERSIST=1 python3 .specify/scripts/python/check_prerequisites.py --json --require-tasks --include-tasks` | Passed; feature docs/tasks resolved without creating `.specify/feature.json`. |

The Chromium test exercises production dashboard assets against an authenticated `EarnOSHTTPServer` backed by disposable temporary SQLite state. Synthetic data only; no live provider credentials or external HTTP(S) calls. It verifies the submitted acknowledgment exactly matches the rendered blocking set and remains retrievable after reload. An unsaved editor change hides/disables acknowledgment until restored; a controlled `FitEvaluationUnavailable` response returns `409 fit_evaluation_unavailable`, with no acknowledgment POST and disabled/hidden controls.

The existing dashboard also issues an optional `GET /api/v1/pilot/policy` call that is not implemented by the local server and is caught by production `app.js`. Its `404` response and corresponding console message are separately reported and matched one-for-one by the driver; they are not hidden or counted as fit API failures. All other local failed requests, page errors, and external HTTP(S) attempts fail the regression.

## Evidence boundary and status

- **Local implementation:** the fit-disclosure/acknowledgment slice is implemented and locally verified on the dirty worktree.
- **Overall P1.1:** remains **PARTIALLY_IMPLEMENTED / OPEN**. This evidence is not an owner-job build, generated-app browser QA, per-job browser-evidence write, export journey, or product/release acceptance.
- **Cross-platform:** this run used Python 3.11 and Linux Chromium. Python 3.13 and Windows have not been verified by this local run.
- **Candidate CI / PR (status at this P1.1 slice checkpoint):** the post-slice `git status` count was 269 paths (107 tracked modifications, 162 untracked). No full path-group remap was done. No exact-candidate CI was run for this P1.1 slice, and the local mixed worktree was not a candidate commit. Feature 006 T010/T011 were still open at that checkpoint; they were completed later on the separate 12-path candidate and PR #145, whose exact-SHA and PR-event results are recorded in [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md). No files were staged, no commit or push was made, and no PR was opened specifically for this P1.1 slice.
- **Next bounded task:** add an authenticated, synthetic owner-job browser-QA evidence write/read regression that binds observations to the exact Product Factory job, specification revision, and package digest. Keep build/export and the remaining wrong-owner/stale-package/failed-browser matrix explicitly open until separately tested.
