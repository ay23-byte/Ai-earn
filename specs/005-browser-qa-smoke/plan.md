# Implementation Plan: Headless Browser Smoke for Product QA Preview

**Spec:** `spec.md`
**Constitution:** `.specify/memory/constitution.md` `0.1.0-draft`
**Base checkout:** `arena/47701250-ai-earn` at `7d1dd9893af782807f38ec9e86204f96a21e2419` (dirty; preserve existing work)

## 1. Architecture

Add a small test-only package under `tools/browser_qa/` with pinned `puppeteer-core` and `@sparticuz/chromium` versions plus `package-lock.json`. A single Node script launches the bundled headless browser, reads production dashboard files, and builds a disposable parent document. It extracts the actual `qaPreviewDocument` and `qaHandlePreviewMessage` function source from `dashboard/app.js`, so changes to either implementation are exercised rather than mirrored in the harness. The script embeds the production renderer runtime and CSS with the CSP hashes read from the same dashboard source.

The browser harness uses a fixed, synthetic website specification. It does not create an account, start Ai-earn's local server, open a database, read provider credentials, execute generated project files, or call the browser-QA write endpoint. All page requests are intercepted; HTTP(S) requests fail the test.

## 2. Browser and safety choices

- Pin browser automation and Chromium packages exactly; install them only in the Linux CI smoke leg and when a developer explicitly runs the smoke command.
- The Chromium package's serverless launch flags include options that disable browser web security, permit insecure content, and weaken site isolation. The smoke removes `--disable-web-security`, `--allow-running-insecure-content`, `--disable-site-isolation-trials`, and `--disable-features=*`, then asserts none remain. The packaged headless binary still requires `--no-sandbox` in this environment; the test therefore loads only this repository's trusted preview renderer and synthetic data, never generated product code. This is not evidence of OS-level browser sandboxing.
- Use the production CSP and `sandbox="allow-scripts"` without `allow-same-origin`, then verify `event.origin === "null"` in Chromium.
- Do not capture or store screenshots or browser storage. Close Chromium and release temporary package extraction on every exit path where possible.

## 3. Assertions

1. Production source paths and hash constants resolve; no duplicate implementation is embedded.
2. The frame loads, sends ready/results from opaque origin, and has only the documented sandbox token and CSP directives.
3. All six checks pass against the fixture, the message handler accepts only the current iframe/source/channel, and the renderer labels its output `sandboxed_data_only`.
4. Keyboard focus advances between real rendered controls; required fields and invalid email are rejected by Chromium; the preview's synthetic submit handler prevents default and changes only the local status. The harness never triggers a native form submission, since `allow-forms` is deliberately absent.
5. The renderer negotiates 1280, 768 and 390 pixel viewports and reports no horizontal overflow.
6. Browser console/page errors, CSP violations and unexpected network requests cause a non-zero exit.
7. Results and documentation disclaim generated-app execution, live performance, contrast, assistive technology and owner-run acceptance.

## 4. CI integration

Reuse the existing Node 22 setup for the Linux/Python 3.13 accessibility leg. Install the pinned `tools/browser_qa` package with `npm ci`, then run `node tools/browser_qa/smoke.mjs`. No Windows or production workflow is changed. CI dependency installation or smoke failure must fail that leg.

## 5. Documentation/evidence

Update the completion ledger, feature matrix and README without changing historical evidence into current claims. Record the exact local branch/HEAD and source SHA-256 values for this dirty-worktree run; state explicitly that this is local evidence and not exact-SHA CI evidence. Preserve the separate pending owner browser journey, human keyboard/contrast/NVDA acceptance, commercial readiness, deployment readiness, and launch readiness.
