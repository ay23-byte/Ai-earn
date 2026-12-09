# Product QA, Preview, and Publication Gates

Product QA is bound to the immutable specification revision used to build a factory job. A package is not approved for sale merely because it was generated or its ZIP is intact.

## Required lifecycle

1. An owner approves a specific specification revision and hash before queueing its factory job.
2. The factory runs server-side package checks. For generated websites, this includes Python AST parsing and the fixed generated-app test profile in a disposable Linux namespace/chroot with read-only project, system, and base-interpreter mounts, no network namespace access, and resource limits. If the required namespace sandbox cannot start, executable checks remain unverified and approval fails closed.
3. Website jobs remain in quality review until all six browser checks below pass. Browser evidence is recorded against the exact approved revision and package SHA-256.
4. A non-website criterion containing a human/manual-review requirement cannot pass from automated checks alone. The owner must separately attest to the verified package with a 20–200 character evidence note. This is an owner attestation, not automated verification.
5. Product Factory approval moves the exact job to `ready_to_sell`. Marketplace API publication, manual export preparation, and manual-publication confirmation fail closed unless a completed, explicitly approved factory job exists and its current approved specification binding, exact-revision QA, and QA-bound package digest all validate. Products without a factory QA job cannot be published.

## Website browser checks

The dashboard runs these checks in a restrictive, opaque-origin iframe using an integrity-pinned renderer and approved manifest data:

- `browser_console_errors` — captured preview runtime errors, unhandled rejections, CSP violations, and `console.error` calls. DevTools-only messages are not instrumented.
- `browser_interactions` — local required-field/email validation and form-state behavior; no request or persistence is permitted.
- `browser_accessibility` — preview landmarks, heading, control names, keyboard focusability, and visible-focus rule.
- `browser_responsiveness` — horizontal overflow and viewport measurements at 1280 px, 768 px, and 390 px.
- `browser_navigation` — routes represented in the approved manifest render in the preview.
- `browser_performance` — completion time for the data-only preview checks against a 1500 ms client budget.

**The preview is not the generated app.** It renders a bounded representation from the approved project manifest and specification. It does not execute generated project code, access production records, validate a live deployment, or measure network loading/Core Web Vitals. Browser accessibility checks are not a WCAG audit or assistive-technology test. Server test execution is separate from the browser preview. Generated applications retain their restrictive CSP and `X-Frame-Options: DENY` headers.

## Safe repair

AI-generated repair advice is display-only and is never executed or applied. The only automatic source change currently allow-listed is a deterministic responsive-CSS recipe for a failed responsive finding. It modifies a disposable package copy, returns the exact diff and its SHA-256, and requires explicit owner confirmation of that hash. The package is rebuilt and server QA reruns; its package digest changes, and website browser evidence must be rerun before approval. A repair does not alter or approve the product specification.

## Evidence and limitations

Browser evidence is a bounded owner-browser observation, not a screenshot-based certification. Screenshot metadata is rejected unless verified image bytes are later supported. The generated-app test sandbox is a layered OS isolation mechanism, not a hardened boundary against sophisticated hostile code and not an independent security audit. Missing external vulnerability feeds are reported as unverified when third-party dependencies are declared; no external advisory database is silently assumed.

## Focused verification

```sh
python -m unittest -v \
  tests.test_pr3_product_factory \
  tests.test_product_specifications \
  tests.test_app_generator \
  tests.test_pr4_marketplace \
  tests.test_pr8_security_hardening \
  tests.test_pr118_cloud_rate_limit_and_ops_hardening
```
