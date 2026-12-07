# Final Code Audit — Ai-earn

**Audit date:** 2026-12-07 (UTC)
**Repository:** `ay23-byte/Ai-earn`
**Working branch:** `arena/b4db1f98-ai-earn` (active)
**Pre-change baseline:** `59679c7226862ec38494af7b43b9bb165c1e2ac0`
**Status:** One reproduced analytics rounding defect is fixed in the working tree with regression coverage. Reviewable PR and CI for the patch are pending. This targeted source audit is not an independent penetration test or final launch approval.

## Executive summary

The stale Phase A–E audit claims were checked against the current candidate's code and tests. The Decimal/JSON, Origin normalization, pilot invite, and dashboard CSRF work represented in PR #120 is present; its focused regression tests pass. A separate, reproducible arithmetic issue was found in average project value: `int(AVG(amount_paise))` discarded fractional paise instead of rounding the displayed mean to the nearest whole paise. The helper now uses exact `SUM` plus `COUNT` and integer half-up rounding, keeping SQLite and PostgreSQL aggregate semantics aligned. The new test failed on the original implementation and passes after the fix.

No changes were needed in the dashboard rendering or pilot/CSRF code during this review. The inspected dynamic HTML sinks escape API/snapshot-derived strings or use numeric formatters, and the account/registration flows use text-only error output. This was a static source review—not a browser penetration test. Human and external release gates remain pending or blocked.

## 1. Scope and evidence reviewed

Focused review covered:

- `ai_earn/json_utils.py`, `ai_earn/revenue_analytics.py`, `ai_earn/reporting_reconciliation.py`, and the simulated PostgreSQL Decimal tests in `tests/test_pr120_cloud_decimal_origin_ux.py`.
- Cloud API Host/Origin/CSRF guards in `ai_earn/cloud_api/app.py` and `ai_earn/cloud_api/security.py`, plus invite-only/closed-pilot coverage in `tests/test_pr119_phase7_pilot_guardrails.py` and request security coverage in `tests/test_pr106_cloud_api_s3_worker.py`.
- Dashboard dynamic rendering, `apiJson` CSRF retry, pilot policy handling, registration/login, and error display in `dashboard/app.js`; structural frontend tests in `tests/test_frontend_spa.py` and the PR #120 frontend regression test.
- Current full unittest suite, focused analytics/frontend/finance tests, Ruff, mypy, Python compile checks, local security checks, security verification, and JavaScript syntax.

At the time this audit was written, HEAD was still the pre-change baseline listed above, the implementation/test diff was uncommitted, and GitHub CI had not run for the patch. These are time-of-audit facts; the eventual PR head and checks must be recorded separately after publication.

## 2. Confirmed defect and local fix

### F-01 — Fractional-paise project averages were truncated

**Reproduction:** with valid integer-paise rows of `10001` and `10002`, SQL `AVG(amount_paise)` is `10001.5`. The old helper returned `10001` through `int(row)`. That is a downward-biased result; displayed as INR, the nearest-paisee mean is ₹100.02, not ₹100.01.

**Change:** `ai_earn/revenue_analytics.py::_avg_amount` now reads `SUM(amount_paise)` and `COUNT(*)`, converts aggregate values through `exact_int`, and uses integer arithmetic to round half-up to the nearest whole paise. Empty input remains zero. This avoids a SQLite floating-point `AVG` and PostgreSQL `NUMERIC`/`Decimal` `AVG`, and preserves the integer-paise response contract. The change affects only this analytics metric; it does not alter ledger entries, stored amounts, verification, or payment state.

**Regression coverage:** `AverageAmountRoundingTests` covers the half-paise tie (`10001.5 → 10002`), a below-half case (`10000⅓ → 10000`), and an empty set. It runs each scenario against SQLite and the repository's Decimal aggregate simulation. The new test was first run against the old code and failed on the tie (`10001 != 10002`); it passed after the implementation change.

**Backend limitation:** no disposable PostgreSQL DSN or local PostgreSQL server is available in this workspace. The test uses the existing Decimal-returning simulation, not a live PostgreSQL acceptance run. Remote CI must validate the PR patch before merge.

## 3. Other Decimal behavior — reproduced but not patched

`ai_earn/json_utils.py::_decimal_to_json` converts non-integral `Decimal` values to Python `float`. A direct utility-level probe confirmed loss for values not representable at that precision (for example, `Decimal('0.100000000000000000000001')` becomes JSON `0.1`, and `Decimal('9007199254740993.5')` becomes `9007199254740994.0`).

This was **not** classified as a current supported-path defect: the reviewed PostgreSQL schema declares no `NUMERIC`/`DECIMAL` data columns, aggregate sums are coerced through `exact_int`, and the sole SQL `AVG` path was changed to exact integer aggregation before serialization. Existing tests intentionally expect an ordinary fractional Decimal such as `12.5` to serialize as a JSON number. Changing the helper's output type or JSON encoding without a caller/API contract would be a compatibility change. Track this as a future hardening item if a supported response path starts returning arbitrary-precision fractional Decimal data; do not treat arbitrary Decimal precision as verified in current production flows.

## 4. Dashboard rendering and pilot/CSRF review

- Dynamic strings in the inspected `innerHTML` templates are escaped with `escapeHtml`; numeric counts/amounts go through `count`/`rupees`; visible account, snapshot, error, and AI-response text uses `textContent`. Record IDs inserted into request paths are URL-encoded. No unescaped API-controlled HTML execution path was reproduced in the reviewed sinks.
- `apiJson` handles only a `403` with code `csrf_rejected` and a supplied CSRF header: it fetches a new same-origin token, retries the original request once with the same request options, and then surfaces the error. Other 403 causes, such as Origin rejection, are not retried. The server independently checks Origin and double-submit CSRF values.
- `applyPilotPolicy` shows/marks the invite field when required and disables registration when policy reports a closed cohort. Server-side invite/capacity/closed-pilot tests pass. UI policy fetch failure does not bypass server-side registration checks.
- The current frontend regression test checks for UX implementation markers; it does not exercise stale-token recovery in a real browser. No physical browser/NVDA walkthrough or dynamic XSS/pentest was performed.

## 5. Automated checks on the patched working tree

| Check | Result |
|---|---|
| `/tmp/aiearn-audit-venv/bin/python -m unittest discover -v` | **PASS:** 1,252 tests in 652.352s; 22 skipped. |
| Focused modules: `tests.test_pr120_cloud_decimal_origin_ux`, `tests.test_frontend_spa`, `tests.test_analytics`, `tests.test_pr5_finance_reconciliation` | **PASS:** 49 tests. |
| `ruff check ai_earn tests tools` | **PASS.** |
| `mypy ai_earn` | **PASS:** 173 source files; annotation-unchecked informational notes remain. |
| `python -m compileall -q ai_earn tests tools` | **PASS.** |
| `python -m tools.security_check` and `python -m tools.security_check --audit` | **PASS.** |
| `python -m tools.security_verification --json` | **PASS:** 12/12 checks; PostgreSQL FORCE RLS coverage 76 tenant tables/4 auth tables; no secret-scan offenders; `external_pentest_completed=false`; `live_blocked=true`. |
| `node --check dashboard/app.js` and `git diff --check` | **PASS.** |

The 22 skips remain environmental gates: 17 tests require actual Windows Win32 APIs and an ACL-capable local drive; 5 PostgreSQL tests require disposable/live PostgreSQL DSNs. The complete test log is `/tmp/aiearn-full-unittest-postfix.log` (temporary evidence, not a repository artifact).

Before this patch, axe-core reported zero automated violations on `dashboard/index.html`, `dashboard/app.html`, and `dashboard/connected.html`; several checks were incomplete and require human review. This is not Windows/NVDA acceptance and was not re-run because the patch changes only backend analytics and a Python regression test.

## 6. Findings and release boundaries

| Item | Status |
|---|---|
| Average amount truncation (F-01) | Fixed locally with regression coverage; PR review and patch-SHA CI pending. |
| Arbitrary non-integral Decimal-to-float precision | Demonstrated at utility level; not a current supported schema/response path; no compatibility-changing patch made. |
| Dashboard XSS in reviewed sinks | No defect reproduced by static review; not an independent security assessment. |
| Pilot/CSRF backend enforcement | Regression tests pass; real-browser stale-token UX remains unverified. |
| Physical Windows/NVDA acceptance | **PENDING** human/operator execution. |
| PostgreSQL acceptance for this patch | **PENDING** disposable database/CI run. |
| Production infrastructure, backup/restore drill, external pentest, real-user pilot | **BLOCKED/PENDING** external evidence and authorization. |
| M11/live payments | **BLOCKED**; `live_blocked=true`; no credentials or transactions used. |

No production services were contacted or changed. The code fix must remain behind review and passing patch-SHA CI; it is not a production certification.
