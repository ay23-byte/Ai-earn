# Feature Specification: Headless Browser Smoke for Product QA Preview

**Branch:** `arena/47701250-ai-earn` (active)
**Base checkout commit:** `7d1dd9893af782807f38ec9e86204f96a21e2419`
**Current fetched `origin/main` at planning:** `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`
**Status:** Focused test-infrastructure increment; not production or product-release approval.
**Constitution:** `.specify/memory/constitution.md` `0.1.0-draft`

## 1. Problem and verified baseline

Product Factory already has six website browser checks, but those checks run inside an authenticated owner's browser and render a **sandboxed, data-only preview** derived from approved specification metadata. The renderer does not execute the generated website package. Unit tests cover report merging and the dashboard's message-race behavior, but there is no repeatable real-browser regression test for the iframe, CSP, browser message boundary, viewport negotiation, keyboard focus, or form interaction.

This increment adds a deterministic headless Chromium smoke for that existing renderer. It is explicitly a **renderer/browser-contract test**, not proof that a generated product works, is accessible to assistive technology, or is commercially viable.

## 2. User outcome

A developer can run one documented command in a disposable checkout and get a fail-closed browser result for the Product QA preview's existing browser contract. Linux CI runs the same command on one supported matrix leg. Failed browser assertions fail the gate; an unavailable browser dependency is not converted to a passing result.

## 3. Scope

- Use pinned, test-only Node dependencies and a checked-in lockfile; add no Python runtime dependency and no application runtime dependency.
- Launch a real headless Chromium binary and load the **production** `qaPreviewDocument` and `qaHandlePreviewMessage` functions from `dashboard/app.js`, `dashboard/qa_preview_runtime.js`, and `dashboard/qa_preview.css` in a local disposable browser page.
- Exercise the opaque-origin `sandbox="allow-scripts"` iframe, the six current preview checks, desktop/tablet/mobile viewport negotiation, native form validation and submit behavior, and keyboard focus movement.
- Observe browser console/page errors and all page network requests. The test fails on unexpected requests or browser errors; it makes no network calls and records no QA evidence to a Product Factory job.
- Run the smoke in CI on Linux/Python 3.13, alongside the existing Node accessibility audit.
- Keep evidence and UI copy explicit that this renderer is a data-only proxy. Human browser and screen-reader acceptance remains separate.

## 4. Requirements

- **BR-001 — Real browser:** the smoke MUST launch headless Chromium, not jsdom or a mocked DOM. Browser startup failure MUST fail the command.
- **BR-002 — Production source:** the test MUST load the current preview-document function, message handler, runtime, and stylesheet from the repository rather than reimplementing their behavior in a test fixture.
- **BR-003 — Containment:** the iframe MUST have scripts enabled only as required for the fixed renderer, MUST NOT have `allow-same-origin`, and MUST report the opaque origin (`null`). The parent MUST be unable to read the iframe DOM. The harness MUST remove Chromium package arguments that disable web security, allow insecure content, or disable site isolation (including `--disable-features` overrides), and assert those arguments are absent. The current CSP must retain `default-src 'none'`, `connect-src 'none'`, and `form-action 'none'`. The package's required `--no-sandbox` launch flag remains an OS-level limitation and MUST NOT be described as OS sandboxing.
- **BR-004 — Message origin:** the real renderer messages MUST arrive from the sandboxed frame with `event.origin === "null"`; forged/incorrect-source messages MUST not mutate preview state.
- **BR-005 — Six-check contract:** a deterministic fixture with home, contact and secondary routes MUST return exactly the six documented checks, with honest `sandboxed_data_only` renderer metadata. A failed check, missing check or malformed result MUST fail the smoke.
- **BR-006 — Browser interaction:** the smoke MUST exercise a real keyboard focus transition and the contact form's required/email validity. It MUST verify the preview's submit handler prevents its synthetic submit event; it MUST NOT invoke a native form submission because the iframe intentionally omits `allow-forms`.
- **BR-007 — Responsive layout:** the renderer MUST complete real 1280, 768 and 390 CSS-pixel iframe viewport measurements without horizontal overflow.
- **BR-008 — No external effects:** request interception MUST fail on any HTTP(S) request; the fixture MUST not call provider, marketplace, payment, deployment or Product Factory mutation APIs.
- **BR-009 — Honest limits:** evidence MUST say this does not execute or validate generated project code, does not measure live-network performance/LCP or color contrast, and does not replace NVDA/keyboard/accessibility acceptance by an operator.
- **BR-010 — CI and dependency boundary:** pinned packages are development/test-only, with CI scoped to the supported Linux runner; local runtime remains Python-stdlib-only.

## 5. Acceptance scenarios

1. **Happy path:** launch Chromium, render the actual opaque-origin Product QA iframe, and receive exactly six passing checks for the deterministic fixture.
2. **CSP or message regression:** if the production script/style hash, sandbox attribute, origin check, or required CSP directive is broken, the command exits non-zero.
3. **Behavior regression:** if navigation, form validation, keyboard focus, or a viewport measurement fails, the command exits non-zero and prints the finding.
4. **Network attempt:** any page-level HTTP(S) request is blocked and causes the command to fail; no request is silently ignored.
5. **Dependency/runtime unavailable:** missing browser binaries, missing pinned packages, browser launch failure, or a CI smoke failure is a failed gate, not a skipped/pass result.
6. **Boundary truth:** output labels the tested renderer as `sandboxed_data_only`; no report is attached to an owner job, and the smoke cannot mark product QA or a release ready.

## 6. Explicit non-goals

- Running the generated website package or its JavaScript in Chromium.
- An authenticated end-to-end dashboard journey against a real user database.
- A per-product owner browser-QA record or any change to the current approval gate.
- Cross-browser/platform coverage, a full visual-regression suite, screenshots, live provider calls, marketplace access, deployment, payments or user contact.
- Color-contrast certification, physical Windows testing, NVDA/screen-reader acceptance, or public-launch readiness.
- Feature 004 M2 unified lifecycle.
