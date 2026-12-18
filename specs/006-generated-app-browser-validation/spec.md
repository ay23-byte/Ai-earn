# Feature Specification: Generated-App Browser Validation

**Feature Branch**: `arena/47701250-ai-earn`
**Created**: 2026-12-11
**Status**: Local implementation and verification in progress; not release approval
**Input**: Continue the AI Product Factory mission by validating generated products in a real browser without repeating the existing data-only preview-renderer smoke.
**Baseline**: fetched `origin/main` at `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`; the active worktree is dirty and has no commit SHA of its own.

## User Scenarios & Testing

### User Story 1 — Exercise generated product workflows in Chromium (Priority: P1)

A developer can run a repeatable browser suite that generates fixed, allow-listed website and SaaS projects, starts each generated server against temporary local state, and completes representative user workflows in real headless Chromium.

**Why this priority**: Existing unit/HTTP tests and the separate Product QA renderer smoke do not prove that generated application pages, JavaScript, HTTP APIs, sessions, and persistence work together in a browser.

**Independent Test**: Run `npm ci --prefix tools/generated_app_browser_qa --ignore-scripts --no-audit --no-fund`, then `npm test --prefix tools/generated_app_browser_qa`; the website contact flow and SaaS sign-up/workspace flow must complete against the generated servers.

**Acceptance Scenarios**:

1. **Given** a generated business website, **When** Chromium opens Home, Services, and Contact, **Then** it observes the expected content, browser-native required/email validation, and a real local contact POST with the generated success state.
2. **Given** a generated subscription SaaS project, **When** Chromium opens a private route without a session, registers a synthetic account, adds a workspace item, reloads, and signs out, **Then** private-route redirection, session behavior, persisted item visibility, responsive navigation, and logout are observed.

### User Story 2 — Prove a browser-observed defect and bounded repair (Priority: P1)

A developer can distinguish an actual responsive defect from a passing test fixture and can verify that the existing allow-listed repair fixes the served generated project in Chromium.

**Why this priority**: A product-factory QA/repair claim must be based on the browser measuring the defect before repair and the repaired output after, not on a static assertion about CSS text alone.

**Independent Test**: Run `python3 -m unittest -v test_generated_apps` from `tools/generated_app_browser_qa`; Chromium must measure overflow at 390 CSS pixels before repair and no document/body overflow after applying the existing `responsive_layout` recipe.

**Acceptance Scenarios**:

1. **Given** the generated SaaS stylesheet with its small-screen breakpoint intentionally removed, **When** Chromium measures the served app at 390 pixels, **Then** the measured document and body widths exceed the viewport.
2. **Given** the same served project after the allow-listed responsive repair, **When** a fresh browser page measures it again, **Then** neither document nor body overflows and the received stylesheet contains the repair marker.

### User Story 3 — Fail CI on browser or dependency regressions (Priority: P1)

A pull-request workflow runs the same pinned browser suite and audits its development dependencies on the supported Linux/Python 3.13 matrix leg; unavailable tooling or a failed assertion is a failing check, not a skip.

**Why this priority**: Local browser evidence alone is not a durable regression gate and cannot establish that the checked-in code revision passed.

**Independent Test**: On a clean checkout, the Linux/Python 3.13 workflow installs Node 22 and the pinned lockfile, runs the moderate-severity npm audit, then runs the generated-app suite. Any non-zero command fails the job.

**Acceptance Scenarios**:

1. **Given** a supported Linux/Python 3.13 job, **When** browser dependencies install, **Then** CI runs the pinned audit and both generated-app Chromium tests.
2. **Given** browser dependencies are missing, browser launch fails, an unexpected request occurs, or a browser assertion fails, **When** the workflow executes, **Then** the CI step fails rather than being marked skipped or passed.

### User Story 4 — Confirm every supported template renders in a browser (Priority: P2)

A developer can see that every currently registered generated-app template serves a real homepage with its local assets before a template change is merged.

**Why this priority**: The detailed contact and SaaS journeys cover two representative applications, but the generator exposes eight templates. A registry-driven render smoke catches broken page/layout/asset wiring for every template without falsely claiming every role-specific workflow was tested.

**Independent Test**: Generate each entry in `ai_earn.app_generator.TEMPLATES`, serve it over loopback, and render the homepage in Chromium. The suite must fail if a template is omitted, its title/heading/navigation/main content is missing, either local CSS/JavaScript asset does not return 200, or browser/network diagnostics report an error.

**Acceptance Scenarios**:

1. **Given** every template in the registry, **When** Chromium opens the generated homepage, **Then** the expected title and heading, primary navigation, visible main content, and both local assets are observed.
2. **Given** a new template is added to the registry, **When** the suite runs, **Then** that template is smoke-rendered automatically without editing a separate list of IDs.

## Edge Cases

- Chromium or Node is missing: the suite fails with an actionable message; there is no skip path.
- The generated server exits or does not answer health: the harness fails with bounded startup diagnostics and closes the process.
- A browser request leaves the generated app's loopback origin, a request fails, or a browser console/page error occurs: the test fails.
- The responsive defect fixture no longer overflows before repair: the test fails because its defect precondition was not reproduced.
- The repair recipe changes, is rejected by the allow-list, or leaves overflow: the test fails.
- Server, temporary SQLite data, and generated project files are disposable and cleaned after each test; no existing user database is opened.

## Requirements

### Functional Requirements

- **FR-001**: The suite MUST launch real headless Chromium against actual generated project servers; DOM mocks or static renderer-only fixtures are insufficient.
- **FR-002**: The website journey MUST exercise real browser navigation, native required/email validation, and the generated app's local contact POST and response.
- **FR-003**: The SaaS journey MUST exercise private-route protection, synthetic registration/session handling, a persisted workspace record across a full reload, responsive navigation, and logout.
- **FR-004**: The repair scenario MUST observe real horizontal overflow before applying the existing allow-listed responsive repair and verify its effect in a fresh browser observation.
- **FR-005**: Browser console/page errors, failed browser requests, and HTTP(S) requests outside the current generated app origin MUST fail the suite.
- **FR-006**: Generated projects and SQLite state MUST use temporary test directories; no user credentials, provider keys, production data, marketplace, payment, or deployment endpoint may be used.
- **FR-007**: The package MUST use pinned test-only Node dependencies and a committed lockfile; it MUST add no runtime Python/application dependency.
- **FR-008**: The supported Linux/Python 3.13 CI leg MUST install, audit, and run the same package, and any failure MUST fail that leg.
- **FR-009**: Documentation and reports MUST distinguish these deterministic template tests from live-provider output, generated arbitrary code, Product Factory job evidence, owner approval, production release, and accessibility certification.
- **FR-010**: In addition to the targeted user journeys, the suite MUST render the homepage of every template registered in `ai_earn.app_generator.TEMPLATES` in real Chromium and assert the expected title/heading, primary navigation, visible main content, successful local stylesheet and JavaScript responses, and absence of browser/network errors. Newly registered templates MUST join this smoke without a second hand-maintained template list.

### Key Entities

- **Generated test project**: temporary output from one allow-listed `ApplicationGenerator` template, served over loopback for a single test.
- **Browser finding**: an assertion and measurement observed by Chromium against the running generated project; it is test output, not Product Factory QA evidence.
- **Repair change**: one existing allow-listed `responsive_layout` change applied to temporary generated CSS; it is not owner approval or a release artifact.

## Success Criteria

### Measurable Outcomes

- **SC-001**: The two detailed deterministic generated-app Chromium tests pass locally: website/SaaS journeys and a browser-measured responsive defect/repair.
- **SC-002**: All three tests in the pinned suite run in the designated Linux/Python 3.13 CI leg, with dependency-audit or browser failures failing the job.
- **SC-003**: The suite sends no external HTTP(S) requests, produces no browser console/page errors, and leaves no generated project/database outside temporary directories.
- **SC-004**: Evidence identifies the exact tested code inputs or commit and does not claim Product Factory job completion, arbitrary AI-generated product verification, owner sign-off, or production readiness.
- **SC-005**: Every template present in the generator registry renders a real homepage in Chromium with its local CSS/JavaScript successfully loaded; a template removed from the smoke or a browser/network failure fails the test.

## Assumptions

- Chromium and Node 22 are available only in the designated CI leg and when developers explicitly install the test package.
- The suite uses repository-owned fixed specifications and deterministic allow-listed templates; it does not need provider credentials.
- The local generated app test server is bound to 127.0.0.1 and is never exposed publicly.
- The separately scoped `specs/005-browser-qa-smoke/` remains a data-only Product QA preview renderer contract test; this feature does not replace or broaden it.
