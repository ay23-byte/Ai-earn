# Implementation Plan: Generated-App Browser Validation

**Branch**: `arena/47701250-ai-earn` | **Date**: 2026-12-11 | **Spec**: [`spec.md`](spec.md)
**Base**: fetched `origin/main` at `72802fe3faeb8b6bdc53132f1c9ad841a94ee070` (active worktree dirty)

## Summary

Promote the already-present, test-only generated-app Chromium harness into a reproducible CI gate, without duplicating `tools/browser_qa` (which tests the separate data-only Product QA preview renderer). The suite covers a business-website contact journey, a subscription-SaaS account/workspace journey, and a browser-measured mobile-overflow defect followed by an existing allow-listed repair.

During exact-baseline validation, the contact POST hung on the fetched `origin/main` source: the generated WSGI server read `Content-Length + 1` bytes from a live request stream and waited for a byte beyond the complete body. The minimal product fix is to read exactly the declared body length. The generated-app Chromium journey failed before that change and passed after applying only `ai_earn/app_generator/runtime/server.py` to a clean archive of the exact baseline, alongside the suite. This regression and its limits are captured in the evidence note.

## Technical Context

**Language/Version**: Python 3.13 CI leg; test harness uses Python 3.11+; Node.js 22; headless Chromium.

**Primary Dependencies**: Existing `ApplicationGenerator` and allow-listed repair function; pinned test-only `puppeteer-core` and `@sparticuz/chromium` in `tools/generated_app_browser_qa/package-lock.json`.

**Storage**: Temporary project directories and temporary SQLite files only.

**Testing**: `npm test --prefix tools/generated_app_browser_qa`; `npm audit --prefix tools/generated_app_browser_qa --audit-level=moderate`; `node --check` for the runner; `python3 -m py_compile` for the harness; clean-baseline reproduction with and without the targeted WSGI body-length fix.

**Target Platform**: Linux CI (Python 3.13 and Node 22); local supported Python 3.11+ with Node 20+.

**Project Type**: Test-only browser harness plus one minimal generated-server request-body fix; no new application runtime dependencies.

**Performance Goals**: Complete the two browser tests in under one minute on the supported CI runner; observed local suite duration was under 20 seconds.

**Constraints**: Loopback-only generated test servers; block browser HTTP(S) requests to any other origin; no `--disable-web-security`, no user/production data, no live provider calls, no owner QA record mutation. `--no-sandbox` is required by the packaged Chromium in this environment and is not OS sandbox evidence.

**Scale/Scope**: Detailed workflows cover two of eight deterministic allow-listed templates; the registry-driven smoke renders all eight homepages, and one responsive repair scenario is measured in Chromium. This is not full role/workflow coverage for every template, a universal generated-output, Product Factory lifecycle, release, or accessibility gate.

## Constitution Check

- **Coherent system**: Reuses `ApplicationGenerator`, its emitted WSGI app, and the existing allow-listed repair; does not introduce a parallel product implementation.
- **Truthful evidence**: A browser pass means only the asserted deterministic template journeys worked; it cannot set a Product Factory job to ready or imply commercial viability.
- **Approval boundary**: No publish, deploy, payment, external communication, or owner approval is invoked.
- **Security/privacy**: Synthetic inputs and disposable SQLite only; browser requests are restricted to each local generated app; no credentials or provider keys are loaded by the test.
- **AI boundary**: No AI provider is invoked; test projects are deterministic allow-listed templates.
- **Operations/compatibility**: One-line request-body read correction respects WSGI `Content-Length`; all Node dependencies remain test-only; CI is limited to the existing Linux/Python 3.13 Node 22 leg.

## Architecture

1. Keep the existing `tools/browser_qa/` renderer smoke unchanged and separate.
2. Use `tools/generated_app_browser_qa/test_generated_apps.py` to generate temporary website and SaaS projects, start their actual local WSGI servers, and invoke the Node browser runner.
3. Use `tools/generated_app_browser_qa/browser.mjs` with bundled Chromium to observe the actual app HTTP/DOM behavior. Each page tracks console errors, page errors, failed requests and requests outside the app origin.
4. For the regression scenario, remove the generated mobile breakpoint in a temporary copy; verify overflow in Chromium; call the existing `responsive_layout` repair; write only the permitted generated CSS file; verify the repaired behavior in a fresh browser context.
5. Correct the generated WSGI server to read exactly the declared body length so a browser POST with a live keep-alive connection is not held open waiting for an extra byte.
6. Reuse the workflow's Node 22 installation and run install, npm audit, and the Python-launched Chromium suite only on Linux/Python 3.13.

## Project Structure

```text
ai_earn/app_generator/runtime/server.py            # Exact Content-Length read
tools/ (existing test-only tooling directory)
tools/generated_app_browser_qa/
├── package.json                                    # Pinned test-only scripts/deps
├── package-lock.json
├── browser.mjs                                     # Chromium workflows and fail-closed instrumentation
├── test_generated_apps.py                         # Temporary project/server orchestration
└── README.md                                       # Run instructions and scope limits
.github/workflows/tests.yml                         # Linux/Python 3.13 install, audit, test steps
specs/006-generated-app-browser-validation/
├── spec.md
├── plan.md
└── tasks.md
```

## Failure Handling and Safety

- A missing Node binary, missing dependency, Chromium startup failure, non-responsive local server, browser error, failed request, external origin request, or assertion failure is a test failure.
- The Python test harness uses urllib only to poll the local health endpoint; behavior assertions are made through Chromium against the running app.
- Browser interception aborts non-app HTTP(S) requests and records the attempt as a failure. The generated app servers bind to loopback and receive synthetic test-only data.
- Temporary project state is cleaned after each scenario. The suite does not open an Ai-earn owner database, invoke browser-qa API writes, call live services, or publish/deploy.
- Do not remove or weaken a browser assertion to make a regression pass; fix the generated application or report the failing case.

## Verification Plan

- First reproduce against a clean `git archive origin/main` copy with the suite and dependencies; observe that the generated website contact POST remains in `Submitting securely…` because the WSGI server waits on `length + 1`.
- Copy only the exact `server.py` fix into a second clean archive of the same SHA, add the suite, install the pinned package, and run both tests. Both passed locally after this single source-file patch.
- Run the suite in the working checkout, npm audit, Node syntax check, Python compilation, and `git diff --check` after changes.
- Exact-SHA CI on a newly committed Feature 006 candidate was required and is now recorded: Python push run `50111305759` and PR-event run `50117740639` passed all six jobs on candidate `8774495c47c9d22ad53db94b6091958f4fa20797`; Cloud Staging PR run `50117740556` passed with its main-only deploy hook skipped. These runs attest only the candidate's 12 Feature 006 paths, not unrelated changes in the resumed mixed worktree.

## Documentation and Evidence

The completion ledger, feature matrix, README, generated-app QA runbook, and this feature's task list record the exact fetched baseline, local branch/HEAD, source and lockfile hashes, before/after baseline result, local run/audit outputs, exact candidate SHA, and successful push/PR-event CI. The local full-suite total and skip breakdown are tracked separately in the P0.3 evidence. PR #145 remains open/unmerged; exact-candidate results do not attest the mixed resumed worktree.
