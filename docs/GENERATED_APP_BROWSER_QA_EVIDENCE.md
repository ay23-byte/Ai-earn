# Generated-App Browser QA — Local Evidence

**Session date supplied:** 2026-12-11 UTC
**Purpose:** Record the first bounded Chromium exercise of generated website/SaaS behavior separately from the sandboxed, data-only Product QA preview smoke. This is not release or owner approval.

## Evidence identity

- At the time of the initial local evidence capture, the active local branch was `arena/47701250-ai-earn` at `7d1dd9893af782807f38ec9e86204f96a21e2419`; fetched `origin/main` was `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`.
- At that evidence capture, the worktree was dirty and had no commit SHA representing the candidate. The same-name remote branch was `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8` (merged PR #144); this historical note is not authorization to force-push or overwrite that ref.
- GitHub's then-latest Python and Cloud Staging workflows reported success on `origin/main`, with raw run timestamps later than the supplied session date. Those main runs did not include the candidate browser suite or its CI steps and were not evidence for this candidate.

## Reproduction

Run from the repository root with Node 20+ and Python 3.11+:

```sh
npm ci --prefix tools/generated_app_browser_qa --ignore-scripts --no-audit --no-fund
npm test --prefix tools/generated_app_browser_qa
npm audit --prefix tools/generated_app_browser_qa --audit-level=moderate
```

Observed in the working checkout:

- Local environment: Node `v22.22.3`, npm `10.9.8`, Python `3.11.2`.
- `npm ci`: succeeded; 26 pinned packages installed.
- `npm test --prefix tools/generated_app_browser_qa`: **3 tests, OK**, no skips. The added third test renders all eight current allow-listed template homepages in Chromium.
- `npm audit --prefix tools/generated_app_browser_qa --audit-level=moderate`: **0 vulnerabilities**.
- `node --check tools/generated_app_browser_qa/browser.mjs`: passed.
- `python3 -m py_compile tools/generated_app_browser_qa/test_generated_apps.py ai_earn/app_generator/runtime/server.py`: passed.
- Ruff `0.17.5` on the changed server module and browser-test harness: passed.
- `git diff --check`: passed after this increment.

The tests run real headless Chromium against temporary generated projects and SQLite databases. They do not open the Ai-earn owner database or use provider credentials. The test harness uses urllib only to wait for each loopback server's health endpoint; user-facing app behavior is asserted in Chromium.

## Exact-baseline regression experiment

To prevent unrelated dirty generator changes from masking a failure, the suite was run against clean temporary exports of the exact fetched main commit:

1. `git archive origin/main` plus `tools/generated_app_browser_qa/`, with pinned dependencies and no other working-tree files: the responsive defect/repair test passed, but the browser contact POST test **failed**. The form remained at `Submitting securely…`; Chromium recorded the POST request but received no API response before the timeout.
2. A second clean archive of the same `origin/main` SHA, with only `ai_earn/app_generator/runtime/server.py` copied from the candidate plus the same browser suite: **both tests passed**.

The cause was the generated WSGI parser reading `Content-Length + 1` bytes from a live request stream. With a keep-alive connection, the extra read waits for data beyond the complete HTTP request body. The candidate fix reads exactly the declared `Content-Length`; the existing bounded length and short-body checks remain. This concrete browser test is the regression proof for that product fix. The clean temporary archives were removed after each run; no repository files were reset or stashed.

## What Chromium exercised

- **All eight registered generator templates:** the suite derives IDs directly from `ai_earn.app_generator.TEMPLATES`, generates and starts each project, then verifies the homepage's expected document title and heading, primary navigation, visible main content, successful local stylesheet/JavaScript responses, and absence of browser errors, failed requests, or external HTTP(S) requests. This is homepage smoke coverage, not full role, authentication, or business-workflow coverage for every template.
- `business_website`: home/services/contact navigation; generated title/content and assets; required-name and email validity; a real local contact POST and generated saved-status response; form reset; 390-pixel responsive navigation.
- `subscription_saas`: private-route redirect to sign-in; browser registration and cookie/session behavior; private workspace page; creation and visibility of a workspace record after a full page reload; responsive navigation; logout.
- Responsive repair: the test removes the generated SaaS mobile breakpoint in a temporary copy, confirms actual horizontal document/body overflow at 390 CSS pixels, applies the existing allow-listed `responsive_layout` repair, then confirms a fresh Chromium page observes no overflow and receives the repair marker.
- Instrumentation fails on browser console/page errors, failed browser requests, or HTTP(S) requests outside the current generated app's loopback origin.

## CI state

At the time this evidence was captured, the dirty local `.github/workflows/tests.yml` added pinned npm installation, a moderate-severity audit, and the generated-app test command on the existing Linux/Python 3.13 + Node 22 leg; those steps had **not run on a commit containing them**. The then-current `main` workflow success was separate and did not attest to those edits. Any later exact-CI result must be appended as a dated follow-up tied to the candidate SHA and run ID.

## Exact-candidate CI and PR follow-up — 2026-12-11 session

This is a later verification of the candidate, not part of the initial dirty-worktree capture above. Raw GitHub timestamps below are on 2026-12-17 UTC, later than the supplied session date; they are preserved rather than backdated.

- **Candidate:** `8774495c47c9d22ad53db94b6091958f4fa20797`, based on fetched `origin/main=72802fe3faeb8b6bdc53132f1c9ad841a94ee070`. Its tree differs from `origin/main` by exactly the 12 Feature 006 paths/hunks: generated-app workflow steps only, the WSGI body-length fix, the suite, spec, and evidence. No unrelated mixed-worktree changes were included. The candidate was formed with an isolated index; advancing the active branch preserved all 660 pre-existing working files/symlinks byte-for-byte. At candidate formation, the remaining worktree was mixed (104 modified, 60 untracked, 0 staged); at the subsequent documentation-verification check it was 106 modified tracked paths, 60 untracked paths, and 0 staged. In the presently resumed checkout, local `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419` while the remote PR branch remains at the candidate; the latest full-worktree status is 110 modified tracked paths, 187 untracked paths, and 0 staged. These full-worktree counts are not candidate scope.
- **Clean archive of the exact commit:** `npm ci --prefix tools/generated_app_browser_qa --ignore-scripts --no-audit --no-fund` succeeded; `npm test --prefix tools/generated_app_browser_qa` — **3 tests passed, no skips** (25.782s); `npm audit --prefix tools/generated_app_browser_qa --audit-level=moderate` — **0 vulnerabilities**. `node --check`, `py_compile`, Ruff 0.17.5 on the server and harness, and the corrected Feature 006 Markdown-link/whitespace check passed.
- **Exact-SHA Python CI:** [run 50111305759](https://github.com/ay23-byte/Ai-earn/actions/runs/50111305759), push event, head SHA exactly `8774495c47c9d22ad53db94b6091958f4fa20797`, completed **success** on 2026-12-17. All six jobs passed. The Linux/Python 3.13 job installed the pinned browser package, passed the moderate npm audit, and passed all three generated-app Chromium tests. Windows/Python 3.13 intentionally skipped the general unit-test step and passed the strict Windows Phase 3 gate; browser steps are scoped to Linux/Python 3.13.
- **Cloud Staging CI:** [run 50111305875](https://github.com/ay23-byte/Ai-earn/actions/runs/50111305875) completed **success** on the same exact SHA. Docker build/security and disposable Compose smoke jobs passed; the main-only deploy hook was skipped. This is CI-only, not a remote deployment, soak, or launch approval.
- **Focused PR:** [#145](https://github.com/ay23-byte/Ai-earn/pull/145) is open from `arena/47701250-ai-earn` to `main`, head SHA `8774495c47c9d22ad53db94b6091958f4fa20797`, with exactly 12 changed paths. It has not been merged. The PR-event Python run [50117740639](https://github.com/ay23-byte/Ai-earn/actions/runs/50117740639) uses the same head SHA and completed successfully at `2026-12-17T20:20:12Z`; all six jobs passed, including the Windows/Python 3.13 strict gate. The PR-event Cloud Staging run [50117740556](https://github.com/ay23-byte/Ai-earn/actions/runs/50117740556) passed, with the main-only deploy hook skipped. These are CI results, not deployment evidence.

## P0.3 exact-candidate full-suite follow-up — 2026-12-17 UTC observation

To reconcile contradictory historical local-suite totals without choosing an older result, a clean archive of exact candidate `8774495c47c9d22ad53db94b6091958f4fa20797` was tested with `PYTHONPATH=. python3 -m unittest discover -v` using Python 3.11.2. Result: **1,703 tests run; 1,650 passed; 53 skipped; 0 failures; exit 0** (1,252.393 seconds). The full skip-reason breakdown and the separate CI matrix evidence are recorded in [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md). This is a local Linux-sandbox archive run on the exact source tree, not a substitute for the all-green GitHub matrix.

The candidate contains schema migrations only through v38 and does not include `v39.py`, the local v39 tests, or worker-backup changes. Therefore this run does not attest schema-v39 parity or backup-first behavior. Those remain outside Feature 006/PR #145 and must not be folded into its 12-path diff.

## SHA-256 of relevant candidate files

These hashes identify the tested working-tree inputs at evidence capture. They are not a substitute for a commit SHA or CI attestation.

| File | SHA-256 |
|---|---|
| `ai_earn/app_generator/runtime/server.py` | `b0356350befaf4927cdd382170eafae1993b8f5328246a02668b8e99f027b823` |
| `tools/generated_app_browser_qa/package.json` | `17e699c11dd6e7affe6b0bfa37e562a5000bc5445d682f9d822cbec696276022` |
| `tools/generated_app_browser_qa/package-lock.json` | `070671c4c783aa84b34c60dba79c6e5203ff4d4171e65dd87b4864e840769db3` |
| `tools/generated_app_browser_qa/test_generated_apps.py` | `2634849727d27c6b5e2f31a6817a55a00fba5a8348abb5f2ef7b21ed01742ef8` |
| `tools/generated_app_browser_qa/browser.mjs` | `0c89b771764a327d1be1923a9f278df57962c0a7d2d140c005b64b31ebdee706` |
| `tools/generated_app_browser_qa/README.md` | `a88f9a40b2504fa705b023eedac4147ffbca6ce76119b154adc88d249bc6f8bf` |

## Explicit limits

- All eight templates receive homepage smoke coverage, while detailed user journeys are limited to two deterministic templates and one responsive CSS repair; all-template role/workflow behavior, arbitrary generated source, and live-provider output remain unverified.
- This is not the authenticated Ai-earn Product Factory owner journey, does not invoke the per-job browser-QA write endpoint, and does not record browser evidence against a specification/package revision.
- It does not establish OS-level browser sandboxing (`--no-sandbox` is required by the packaged Chromium in this environment), production deployment, live payments, marketplace publication, customer contact, real-user pilot, or release approval.
- No human visual/contrast review, operator keyboard acceptance, NVDA/screen-reader test, cross-browser matrix, or performance/LCP measurement is claimed.

See [`specs/006-generated-app-browser-validation/`](../specs/006-generated-app-browser-validation/) for the scope and tasks and [`tools/generated_app_browser_qa/README.md`](../tools/generated_app_browser_qa/README.md) for developer instructions. This feature-specific record does not replace the project-wide completion ledger or external acceptance gates.
