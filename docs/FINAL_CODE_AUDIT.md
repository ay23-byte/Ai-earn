# Final Code Audit — Ai-earn

**Audit date:** 2026-12-07 (UTC)
**Repository:** `ay23-byte/Ai-earn`
**Working branch:** `arena/b4db1f98-ai-earn` (active)
**Pre-change baseline:** `59679c7226862ec38494af7b43b9bb165c1e2ac0`
**Code-fix commit:** `f6c48e5703607dec1a9c5374668bb738358b1553`
**Current PR/test candidate:** `64a97f81593a77ba8c783dca6e24f36946702c15`
**Status at that candidate snapshot:** Two reproduced defects were fixed with regression coverage; all configured GitHub CI checks passed on the tested candidate. PR #122 was open with human review absent. This targeted source audit is not an independent penetration test or final launch approval.

> **Historical evidence warning:** The branch, PR, CI, and test claims below are dated candidate evidence, not current checkout validation. See `TESTING.md` and `COMPLETION_LEDGER.md` for current local evidence and remaining gates.

## Executive summary

The stale Phase A–E audit claims were checked against the current candidate's code and tests. The Decimal/JSON, Origin normalization, pilot invite, and dashboard CSRF work represented in PR #120 is present; its focused regression tests pass.

Two additional defects were reproduced and fixed:

1. Average project value used `int(AVG(amount_paise))`, silently truncating fractional paise. It now uses exact `SUM` plus `COUNT` and integer half-up rounding to the nearest whole paise.
2. The browser CSV export concatenated snapshot-derived values without CSV quoting or spreadsheet-formula neutralization. A crafted snapshot note could become a leading-`=` cell in the downloaded CSV. The export now quotes fields, doubles embedded quotes, and prefixes formula-like strings with an apostrophe while preserving numeric values.

The reviewed dashboard `innerHTML` sinks did not reveal an unescaped API-controlled HTML execution path. Pilot and CSRF handling needed no code change. These were focused source reviews and regression tests—not a browser penetration test or a real-spreadsheet execution test. Human and external release gates remain pending or blocked.

## 1. Scope and evidence reviewed

Focused review covered:

- `ai_earn/json_utils.py`, `ai_earn/revenue_analytics.py`, `ai_earn/reporting_reconciliation.py`, and the simulated PostgreSQL Decimal tests in `tests/test_pr120_cloud_decimal_origin_ux.py`.
- Cloud API Host/Origin/CSRF guards in `ai_earn/cloud_api/app.py` and `ai_earn/cloud_api/security.py`, plus invite-only/closed-pilot coverage in `tests/test_pr119_phase7_pilot_guardrails.py` and request security coverage in `tests/test_pr106_cloud_api_s3_worker.py`.
- Dashboard dynamic rendering, CSV export, `apiJson` CSRF retry, pilot policy handling, registration/login, and error display in `dashboard/app.js`; frontend tests in `tests/test_frontend_spa.py` and PR #120 regression coverage.
- Current full unittest suite, focused analytics/frontend/finance tests, Ruff, mypy, Python compile checks, local security checks, security verification, and JavaScript syntax.

The code changes described below are isolated to the average-amount computation and browser CSV serialization. The audited baseline SHA above is unchanged; the patches are carried on the active session branch and reviewed through PR #122.

## 2. Confirmed defects and fixes

### F-01 — Fractional-paise project averages were truncated

**Severity:** Low — affects a displayed aggregate metric only; persisted ledger and transaction amounts are unchanged.
**Status:** Fixed on the candidate with regression coverage; PR #122 remains open.

**Reproduction:** with valid integer-paise rows of `10001` and `10002`, SQL `AVG(amount_paise)` is `10001.5`. The old helper returned `10001` through `int(row)`. That is a downward-biased result; displayed as INR, the nearest-paisee mean is ₹100.02, not ₹100.01.

**Change:** `ai_earn/revenue_analytics.py::_avg_amount` now reads `SUM(amount_paise)` and `COUNT(*)`, converts aggregate values through `exact_int`, and uses integer arithmetic to round half-up to the nearest whole paise. Empty input remains zero. This avoids a SQLite floating-point `AVG` and PostgreSQL `NUMERIC`/`Decimal` `AVG`, and preserves the integer-paise response contract. It does not alter ledger entries, stored amounts, verification, or payment state.

**Regression coverage:** `AverageAmountRoundingTests` covers the half-paise tie (`10001.5 → 10002`), a below-half case (`10000⅓ → 10000`), and empty input. Each scenario runs against SQLite and the repository's Decimal aggregate simulation. The test failed against the old implementation (`10001 != 10002`) and passes after the fix.

**Backend limitation:** no disposable PostgreSQL DSN or local PostgreSQL server is available in this workspace. The test uses the existing Decimal-returning simulation, not a live PostgreSQL acceptance run. The PR's PostgreSQL CI job is additional remote evidence, not a substitute for the skipped local DSN tests.

### F-02 — Browser CSV export allowed formula injection and malformed rows

**Severity:** Medium — user-controlled snapshot text could be interpreted as a spreadsheet formula when opened/imported; a user action is required, and formula execution was not tested in a spreadsheet application.
**Status:** Fixed on the candidate with Node regression coverage; PR #122 remains open.

**Reproduction:** the browser CSV export accepted snapshot data and built rows by concatenating fields; it replaced commas in `note` but did not quote fields or neutralize spreadsheet formulas. A runtime JSDOM probe with `total_opportunities.note = '=HYPERLINK("https://attacker.example","open")'` captured an exported note cell beginning with `=HYPERLINK(...)`. Quotes/newlines in imported snapshot values were also not escaped. No actual spreadsheet application was run, so formula execution itself is not claimed.

**Change:** `dashboard/app.js::csvCell` now encloses each data field in CSV quotes, doubles embedded quotes, and prefixes formula-like strings (including leading whitespace/control characters followed by `=`, `+`, `-`, or `@`) with an apostrophe. Finite numeric values remain numeric text and are not apostrophe-prefixed. The export builder routes every row field through this helper, preventing field/delimiter/newline injection as well as formula-triggering text.

**Regression coverage:** `test_csv_download_escapes_formula_injection_and_csv_syntax` runs the actual helper from `app.js` under Node and verifies formula prefixing, whitespace/tab cases, proper quote/newline escaping, numeric preservation, and its use by the CSV builder. A post-fix JSDOM export probe confirmed the crafted value is emitted as an apostrophe-prefixed, quoted cell. The test skips if Node.js is unavailable; the repository's Ubuntu Python 3.13 workflow sets up Node 22.

## 3. Other Decimal behavior — reproduced but not patched

`ai_earn/json_utils.py::_decimal_to_json` converts non-integral `Decimal` values to Python `float`. A direct utility-level probe confirmed loss for values not representable at that precision (for example, `Decimal('0.100000000000000000000001')` becomes JSON `0.1`, and `Decimal('9007199254740993.5')` becomes `9007199254740994.0`).

This was **not** classified as a current supported-path defect: the reviewed PostgreSQL schema declares no `NUMERIC`/`DECIMAL` data columns, aggregate sums are coerced through `exact_int`, and the sole SQL `AVG` path now uses exact integer aggregation before serialization. Existing tests intentionally expect an ordinary fractional Decimal such as `12.5` to serialize as a JSON number. Changing the helper's output type or JSON encoding without a caller/API contract would be a compatibility change. Track this as a future hardening item if a supported response path starts returning arbitrary-precision fractional Decimal data; do not treat arbitrary Decimal precision as verified in current production flows.

## 4. Dashboard rendering and pilot/CSRF review

- Dynamic strings in the inspected `innerHTML` templates are escaped with `escapeHtml`; numeric counts/amounts go through `count`/`rupees`; visible account, snapshot, error, and AI-response text uses `textContent`. Record IDs inserted into request paths are URL-encoded. No unescaped API-controlled HTML execution path was reproduced in the reviewed sinks.
- `apiJson` handles only a `403` with code `csrf_rejected` and a supplied CSRF header: it fetches a new same-origin token, retries the original request once with the same request options, and then surfaces the error. Other 403 causes, such as Origin rejection, are not retried. The server independently checks Origin and double-submit CSRF values.
- `applyPilotPolicy` shows/marks the invite field when required and disables registration when policy reports a closed cohort. Server-side invite/capacity/closed-pilot tests pass. UI policy fetch failure does not bypass server-side registration checks.
- The frontend regression test checks the stale-token implementation markers; it does not exercise stale-token recovery in a real browser. No physical browser/NVDA walkthrough or dynamic XSS/pentest was performed.

## 5. Automated checks on the patched working tree

| Check | Result |
|---|---|
| `/tmp/aiearn-audit-venv/bin/python -m unittest discover -v` | **PASS:** 1,253 tests in 593.311s; 22 skipped on the current code/test tree (CI candidate `64a97f8`). |
| Focused modules: `tests.test_pr120_cloud_decimal_origin_ux`, `tests.test_frontend_spa`, `tests.test_analytics`, `tests.test_pr5_finance_reconciliation` | **PASS:** 50 tests. |
| `ruff check ai_earn tests tools` | **PASS.** |
| `mypy ai_earn` | **PASS:** 173 source files; annotation-unchecked informational notes remain. |
| `python -m compileall -q ai_earn tests tools` | **PASS.** |
| `python -m tools.security_check` and `python -m tools.security_check --audit` | **PASS.** |
| `python -m tools.security_verification --json` | **PASS:** 12/12 checks; PostgreSQL FORCE RLS coverage 76 tenant tables/4 auth tables; no secret-scan offenders; `external_pentest_completed=false`; `live_blocked=true`. |
| `node --check dashboard/app.js` and `git diff --check` | **PASS.** |

The 22 skips remain environmental gates: 17 tests require actual Windows Win32 APIs and an ACL-capable local drive; 5 PostgreSQL tests require disposable/live PostgreSQL DSNs. The local test log was captured in the session's temporary workspace and is not a repository artifact. Durable candidate-specific CI logs are available from [Python tests run #47853950119](https://github.com/ay23-byte/Ai-earn/actions/runs/47853950119).

Before the frontend CSV change, axe-core reported zero automated violations on `dashboard/index.html`, `dashboard/app.html`, and `dashboard/connected.html`; several checks were incomplete and require human review. The change is limited to CSV serialization and has no markup effect. This is not Windows/NVDA acceptance.

## 6. Findings and release boundaries

| Item | Status |
|---|---|
| Average amount truncation (F-01) | Fixed with regression coverage; in PR #122. |
| Snapshot-to-CSV formula/field injection (F-02) | Fixed with regression coverage; in PR #122. |
| Arbitrary non-integral Decimal-to-float precision | Demonstrated at utility level; not a current supported schema/response path; no compatibility-changing patch made. |
| Dashboard XSS in reviewed HTML sinks | No defect reproduced by static review; not an independent security assessment. |
| Pilot/CSRF backend enforcement | Regression tests pass; real-browser stale-token UX remains unverified. |
| Physical Windows/NVDA acceptance | **PENDING** human/operator execution. |
| PostgreSQL integration acceptance for this candidate | **PASS** on GitHub PostgreSQL 16/RLS job [146749727698](https://github.com/ay23-byte/Ai-earn/actions/runs/47853950119/job/146749727698); 5 local PostgreSQL-DSN tests remain skipped because no local DSN is configured. |
| Production infrastructure, backup/restore drill, external pentest, real-user pilot | **BLOCKED/PENDING** external evidence and authorization. |
| M11/live payments | **BLOCKED**; `live_blocked=true`; no credentials or transactions used. |

No production services were contacted or changed. PR #122's configured checks passed on exact candidate `64a97f81593a77ba8c783dca6e24f36946702c15`; no human review is recorded. Any later head requires fresh checks and the required review before merge. This report is not a production certification.
