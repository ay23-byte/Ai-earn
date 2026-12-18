# Product QA isolated-preview browser smoke evidence

**Session date supplied:** 2026-12-11 UTC

**Sandbox clock sampled during reconciliation:** 2026-12-16T17:18:14Z (discrepancy; see `MAIN_CI_EVIDENCE.md`).

**Purpose:** Local evidence for the bounded browser-contract smoke in `specs/005-browser-qa-smoke/`. The tool output was captured during this session; this metadata does not claim a trustworthy unified wall-clock timestamp. This is not a release, owner-acceptance, or Product Factory QA pass. A separate suite now exercises two deterministic generated apps in Chromium; its scope and evidence are recorded in [`GENERATED_APP_BROWSER_QA_EVIDENCE.md`](GENERATED_APP_BROWSER_QA_EVIDENCE.md). The two suites test different boundaries and neither records per-job Product Factory QA evidence.

## Checkout identity and exactness

- Branch: `arena/47701250-ai-earn` (active).
- Base/local `HEAD`: `7d1dd9893af782807f38ec9e86204f96a21e2419`.
- Fetched `origin/main`: `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`.
- The worktree is dirty, including unrelated pre-existing changes. The smoke result applies only to the source file contents identified by the SHA-256 values below. There is **no commit SHA for this candidate** and no exact-SHA CI run for this worktree. File hashes identify the browser-smoke inputs; they do not substitute for a commit or CI attestation.

## Reproduction and local results

Install and run from the repository root:

```sh
npm ci --prefix tools/browser_qa --ignore-scripts --no-audit --no-fund
node tools/browser_qa/smoke.mjs
npm audit --prefix tools/browser_qa --audit-level=moderate
```

Observed results:

- `npm ci`: succeeded; 26 packages installed. The dependencies are test-only and no application/Python runtime dependency was added.
- `node tools/browser_qa/smoke.mjs`: **PASS**, `HeadlessChrome/158.0.8127.0`.
- `npm audit --prefix tools/browser_qa --audit-level=moderate`: **0 vulnerabilities**.
- `PYTHONPATH=. python3 -m unittest -q tests.test_frontend_spa tests.test_product_specifications tests.test_pr3_product_factory tests.test_pr4_marketplace tests.test_earn_os_engines tests.test_pr8_security_hardening tests.test_pr118_cloud_rate_limit_and_ops_hardening`: **103 tests, OK (skipped=6)** in 154.556s. The six skips require optional `fastapi/httpx`; they are not passes.
- A direct digest check confirmed the runtime bytes match the embedded Product QA hash and both local/cloud CSP allowlists.
- `git diff --check` passed after the implementation fixes. JavaScript syntax checks passed for `tools/browser_qa/smoke.mjs`, `dashboard/app.js`, and `dashboard/qa_preview_runtime.js`.

The browser smoke loads production `qaPreviewDocument` and `qaHandlePreviewMessage` source from `dashboard/app.js`, plus the production preview runtime/CSS and dashboard CSS. It uses a deterministic synthetic specification and a disposable parent page; it does not start the Ai-earn server, create an account, open a database, invoke a provider, or call any mutation API.

### Assertions that passed

- The iframe has only `sandbox="allow-scripts"`, reports opaque origin `null`, and the parent cannot read its DOM (`SecurityError`).
- The production CSP includes `default-src 'none'`, `connect-src 'none'`, `form-action 'none'`, and the current runtime/style integrity hashes.
- Untrusted title text is rendered as text; no injected image or handler executes.
- Production message source/channel handling rejects a forged parent message; genuine renderer messages arrive from origin `null`.
- The synthetic home/contact/about fixture returns exactly the six preview checks, all passing, with renderer metadata `sandboxed_data_only`.
- A real keyboard Tab transition moves focus between preview navigation controls.
- Chromium enforces required-name and email validity. The harness dispatches a **synthetic** submit event and verifies it is prevented; it does not invoke native form submission because the iframe intentionally omits `allow-forms`.
- The renderer negotiates 1280, 768, and 390 CSS-pixel viewports without horizontal overflow.
- HTTP(S) requests are intercepted and fail the smoke; none were observed. No console or page errors were observed.

### Integrity-hash correction found by the focused tests

Shortening the accessibility evidence string in `dashboard/qa_preview_runtime.js` changed that file's SHA-256. The harness initially passed its internal hash check, but the focused local-server test then caught a stale application-level CSP entry. The preview-runtime digest was synchronized in `dashboard/app.js`, `ai_earn/local_server.py`, and `ai_earn/cloud_api/security.py`. The focused group was rerun after the correction and all runnable tests passed. The six cloud API cases requiring optional FastAPI/httpx remained skipped.

The current preview-runtime integrity value is:

```text
sha256-Eqz7QHpUCXn5aLzXnGgUzT1hrvBFm9lTM++WD+ddRIg=
```

The preview stylesheet integrity value remains:

```text
sha256-ExLjijXKEdYrz92TpOmCa6bGTMSAQJz3rqzpEm4u34c=
```

## Relevant source-file SHA-256

These hashes identify the relevant file contents at the time of the successful run; changing a file changes the evidence scope.

| File | SHA-256 |
|---|---|
| `dashboard/app.js` | `d6923c7a1c9c0a716296c7d31c0e5d8274b383b04a5aff0f52fb8d0e8c717be5` |
| `dashboard/app.css` | `56eb9cb87f2bf3212c598e788357d0ec165d4a424d03568982f6b00646d41b49` |
| `dashboard/qa_preview_runtime.js` | `12acfb407a540979f968bcd79c6814cd3d61aef0459bd95333ef960fe75d4488` |
| `dashboard/qa_preview.css` | `1312e38a35ca11d62bcfdd93a4e9826ba6c64cc480409cf7aeace9126e2edf87` |
| `ai_earn/local_server.py` | `1d7a6708996012e42ed3225b049a73fd1bc69daa9f9d5c4219e4bf79fb6a13fd` |
| `ai_earn/cloud_api/security.py` | `f4454d905ec04d878c430931366f3f131cacdae61dd2046035eba52997c18f9d` |
| `tools/browser_qa/smoke.mjs` | `b30e0fcea32d744551fcf555fb7fec8511807c4f6985f2477e6799b85b99b897` |
| `tools/browser_qa/package-lock.json` | `f5f434035ed97fb50374e39f57d19947824106bb6f1c42a3c77bfbb2863186cb` |
| `.github/workflows/tests.yml` | `1d07643f515007cccc0e8017dcd4cada25cb5f60de891d3f8168ecfad6184122` |

## CI and main evidence boundary

The CI workflow adds this smoke to Linux/Python 3.13 after pinned package installation. That new step has **not** run against this dirty worktree and has no exact commit SHA. Fetched `origin/main` and `git ls-remote` agree at `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`; the latest exact-SHA Python run remains incomplete on Windows, so `main` is not verified green. The controlling session date is 2026-12-11, but the sandbox clock reported 2026-12-16 and GitHub reports PR/Actions records dated Dec 13–16. The discrepancy is unresolved; see [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md) for the exact commit ancestry, run/job results, and interpretation. Those remote runs do not include or validate the local smoke changes.

## Explicit limits

This smoke does **not** test generated website/project code, authenticated dashboard or owner journeys, Product Factory job/report persistence, live network behavior or LCP, color contrast, human keyboard review, NVDA/screen readers, cross-browser behavior, production readiness, or release authorization. The package requires Chromium `--no-sandbox` in this environment; web-security, insecure-content, and site-isolation-disabling package arguments are removed, but the run is **not** evidence of OS-level browser sandboxing. Human acceptance and the M7 A–H owner journey remain open.
