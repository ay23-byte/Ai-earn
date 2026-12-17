# Tasks: Generated-App Browser Validation

**Input**: [`spec.md`](spec.md), [`plan.md`](plan.md)
**Execution note**: The generated-app suite and the WSGI fix were already present as dirty worktree changes before this increment. They were inspected and tested; they were not reset or overwritten. The feature spec formalizes that bounded work, adds the missing CI gate, and records the exact-baseline regression result.

## Phase 1: Baseline and safety review

- [x] **T001** Inspect `tools/browser_qa/` and `tools/generated_app_browser_qa/` to confirm the renderer-only suite and generated-app suite are distinct; do not duplicate either.
- [x] **T002** Review generated-app scenarios, allowed browser origins, temporary state, Chromium flags, test dependencies, and limitations before adding a CI step.
- [x] **T003** Export fetched `origin/main` (`72802fe3faeb8b6bdc53132f1c9ad841a94ee070`) to a temporary directory and run the generated-app suite. Confirm the real website contact POST hangs on the baseline server instead of weakening or skipping the assertion.

## Phase 2: Fix and prove the generated HTTP journey

- [x] **T004** Verify the existing working-tree candidate's generated WSGI request-body correction in `ai_earn/app_generator/runtime/server.py`: it reads exactly `Content-Length` bytes rather than waiting for one extra byte on the live request stream. Preserve the pre-existing edit; do not overwrite it.
- [x] **T005** Copy only that server file plus the browser suite into a clean archive of the exact main baseline and rerun. Both Chromium tests pass with the targeted fix; the no-fix run fails on the contact POST.
- [x] **T006** Run the suite in the working checkout. The two browser tests pass for the website/SaaS journeys and the measured responsive defect/repair.

## Phase 3: Continuous integration and evidence

- [x] **T007** Add pinned generated-app browser dependency installation, moderate-severity npm audit, and test execution to the existing Linux/Python 3.13 + Node 22 CI leg; do not change Windows or production deployment jobs.
- [x] **T008** Verify `npm audit --prefix tools/generated_app_browser_qa --audit-level=moderate` reports zero vulnerabilities; retain the lockfile and test-only dependency boundary.
- [x] **T009** Update this spec, README/runbook, completion ledger, feature matrix, and generated-app browser evidence with test scope, local evidence, exact baseline, and limits.
- [ ] **T010** Run the full PR CI against a commit that contains this change and record the exact commit/run. The current working tree is dirty, so local passes and existing `main` workflows do not satisfy this task.
- [ ] **T011** Open a focused PR only after the active branch can be updated without discarding or mixing its pre-existing changes; do not force-push or rewrite the already merged branch history.

## Phase 4: Registry-driven template rendering coverage

- [x] **T012** Generate and serve every current `ApplicationGenerator` template, then smoke-render its homepage in Chromium. Assert the registry is the only template list, expected document title and heading, visible main content, primary navigation, successful local CSS/JS responses, and no failed/external requests or browser errors. Keep the two detailed user journeys and repair scenario intact; document that this is homepage smoke coverage only, not full per-template workflow acceptance.

## Acceptance Notes

- Current local result: three generated-app browser tests passed, including an eight-template homepage smoke; generated-browser npm audit reported zero vulnerabilities.
- Baseline experiment: the suite failed against the fetched main source before the WSGI body-length correction and passed after applying only that file to a clean archive.
- Remaining gate: T010 is not complete; no exact-SHA CI result exists for the uncommitted candidate.
- This increment does not complete the M7 authenticated Product Factory owner journey, per-job browser QA evidence, live-provider execution, human accessibility acceptance, deployment, or release readiness.
