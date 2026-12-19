# Local Operator Acceptance and Recovery Drill

**Purpose:** provide repeatable, human-run acceptance evidence for the supported Windows-local workflow. This is a test procedure, not a production approval. It must use a fresh disposable checkout and synthetic account only.

**Candidate baseline:** Use a frozen, clean candidate SHA; do not use the PR #122 baseline below. The fetched `origin/main` reports schema v38; this local checkout is dirty on `arena/47701250-ai-earn` at `7d1dd9893af782807f38ec9e86204f96a21e2419`, so it is not yet a frozen drill candidate. A fresh v1 state initialization on v38 creates 37 pre-migration backups (`before-v2..before-v38`). Record the exact commit used for the drill. Run `python -m tools.windows_phase3_gate` on that exact commit to capture Windows test totals, allowed skips, and pass/fail status. Automated CI results do not complete the human-run dashboard workflow, browser/NVDA accessibility review, or backup/restore drill on a physical Windows machine; those human steps remain pending. The optional local Ollama provider is not required for core acceptance; if exercised, use a local model and synthetic prompt data only.

**Historical baseline:** `main` at the PR #122 merge commit `9872a620d9498a261b797c1b2d732b0796fcb73b`, schema v33 (`LATEST_SCHEMA_VERSION = 33`, `32` pre-migration backups `before-v2..before-v33`). This value is retained only to identify the old checkpoint.

## Safety rules

- Do not point this drill at an existing personal or customer database.
- Use a new private directory on a trusted local NTFS fixed drive. Do not use OneDrive, a network share, removable media, or a shared folder.
- Do not paste passwords, recovery codes, database contents, environment dumps, or screenshots containing personal data into an issue or chat.
- Never run destructive cleanup against a path you did not create for this drill.
- Keep the live-payment gate closed. Do not configure a real payment provider or submit a real payment.
- Stop and record a failure if a privacy, ACL, integrity, or backup check fails. Do not bypass a gate.

## 1. Record the test environment

Record only non-secret information:

| Field | Value |
|---|---|
| Candidate commit | |
| Windows edition/build | |
| Python version (3.11+) | |
| Local fixed drive / NTFS confirmed | |
| Test date and operator | |
| Result | NOT RUN / PASS / FAIL |

## 2. Create an isolated disposable environment

Open PowerShell in a fresh checkout:

```powershell
git clone https://github.com/ay23-byte/Ai-earn.git Ai-earn-acceptance
cd Ai-earn-acceptance
git checkout <candidate-commit>
python --version
python -m venv .venv

$private = Join-Path $HOME ("AiEarn-Acceptance-" + [guid]::NewGuid().ToString("N"))
.\.venv\Scripts\python.exe -c "from pathlib import Path; from ai_earn.windows_security import create_private_directory; create_private_directory(Path(r'$private'))"

$env:AI_EARN_ENV = "development"
$env:AI_EARN_LOG_LEVEL = "INFO"
$env:AI_EARN_AUTH_DB = Join-Path $private "auth.sqlite3"
$env:AI_EARN_STATE_DB = Join-Path $private "state.sqlite3"
```

Confirm the directory was created successfully and is private. If the helper refuses the path, stop and choose a different trusted local path; do not weaken ACL checks.

Register a synthetic local account and store the one-time recovery code securely outside the test directory:

```powershell
.\.venv\Scripts\python.exe -m ai_earn auth register
.\.venv\Scripts\python.exe -m ai_earn tracker init
.\.venv\Scripts\python.exe -m ai_earn health --json --with-backups
.\.venv\Scripts\python.exe -m ai_earn doctor --json
```

Expected: health is `ok:true`; doctor reports the auth and state stores healthy; the schema is current; on v38 the fresh backup chain reports 37 expected backups. Record actual output status and counts, not secrets.

## 3. Run automated Windows checks

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_windows_security tests.test_windows_auth tests.test_phase_a_complete_integration -v
.\.venv\Scripts\python.exe -m tools.windows_phase3_gate
.\.venv\Scripts\python.exe -m tools.windows_candidate_smoke
```

Expected: Windows-specific tests and `test_phase_a_complete_integration` (local HTTP E2E) execute rather than being skipped; `tools.windows_phase3_gate` exits `0` with `WINDOWS PHASE 3 TESTS PASSED`; the terminal smoke completes registration, login, recovery and a second login using synthetic credentials. Record totals, skips and failures exactly. If the smoke tool is absent from the candidate, record NOT AVAILABLE rather than substituting an unreviewed script.

## 4. Exercise the live local dashboard

Start the authenticated server in the same PowerShell process environment:

```powershell
.\.venv\Scripts\python.exe -m ai_earn serve
```

Open `http://127.0.0.1:8765/` in a browser. Verify:

- [ ] The page loads only from loopback; no LAN/public address is used.
- [ ] Sign-in succeeds with the synthetic account; sign-out invalidates the session.
- [ ] Refreshing the page preserves an authenticated session only while its session remains valid.
- [ ] Dashboard metrics and resource lists load from the local account database, not fabricated demo values.
- [ ] Create a synthetic customer; reopen it and confirm the same owner can see it.
- [ ] Add a customer note and requirement; refresh and confirm both persist.
- [ ] Create a service and proposal; exercise allowed state transitions only.
- [ ] For an accepted customer-linked proposal, create and view its order; duplicate conversion is rejected.
- [ ] Create and issue a local invoice; verify this is only an invoice record/PDF, not evidence of payment.
- [ ] Create a synthetic expense; refresh and confirm it persists in the Expenses workspace and remains owner-scoped.
- [ ] Create a sandbox payment linked to an issued invoice/order using the live selectors; verify its status and unverified flag.
- [ ] Confirm sandbox/provider-backed records cannot be marked verified through the dashboard or workspace API. Never initiate real payments.
- [ ] Confirm manual payment records can only be explicitly verified after the record is settled, and only after the operator checks external evidence outside this application.
- [ ] Sign out and verify protected API requests no longer return account records.

Stop the server with Ctrl+C. Do not use a tunnel, reverse proxy, LAN bind, or public internet exposure.

## 5. Keyboard and accessibility review

Use a real browser, not only the jsdom/axe automated checks:

- [ ] Navigate all controls using keyboard only; focus is visible and follows a logical order.
- [ ] Skip link moves focus to main content.
- [ ] Forms have programmatic labels and required fields are announced.
- [ ] Status, loading, empty and error messages are announced appropriately.
- [ ] At 320px, 768px and 1024px widths, no essential control is clipped or unreachable.
- [ ] Check text and control contrast in both light and dark themes with browser accessibility tooling.
- [ ] Complete a screen-reader pass with NVDA on Windows for sign-in, customer details, forms, status changes and error states.

Record browser, screen reader/version, viewport sizes, issues and evidence. A passing automated axe/jsdom result is not a substitute for this review.

## 6. Disposable backup, encryption, and restore drill

Keep the synthetic environment. Do not overwrite either active database. Create a new destination that does not already exist:

```powershell
$restoreCopy = Join-Path $private "state-restore-drill.sqlite3"
$encCopy = "$restoreCopy.enc"
$decryptedRestore = Join-Path $private "state-restored-decrypted.sqlite3"
$drillKey = [byte[]](1..32)

.\.venv\Scripts\python.exe -c "from pathlib import Path; import os; from ai_earn.backup import create_backup, encrypt_backup, decrypt_backup, verify_backup; src = Path(os.environ['AI_EARN_STATE_DB']); dst = Path(r'$restoreCopy'); dec = Path(r'$decryptedRestore'); key = bytes(range(1, 33)); create_backup(src, dst, confirmed=True); enc = encrypt_backup(dst, key=key, confirmed=True); decrypt_backup(enc, dec, key=key, confirmed=True); print(verify_backup(dec))"

$originalState = $env:AI_EARN_STATE_DB
$env:AI_EARN_STATE_DB = $decryptedRestore
.\.venv\Scripts\python.exe -m ai_earn health --json
.\.venv\Scripts\python.exe -m ai_earn doctor --json
$env:AI_EARN_STATE_DB = $originalState
```

Expected: the backup call succeeds without overwriting; encrypted round-trip + `verify_backup` return `status: ok`; health and doctor validate the restored state database. Confirm the original state path is restored in the shell.

## 7. Earn OS End-to-End API Acceptance Sequence (15-Step Disposable Verification)

With `.\.venv\Scripts\python.exe -m ai_earn serve` running against the disposable DBs, run an automated local loopback smoke script (synthetic data only) or UI walkthrough verifying all 15 steps:
1. Private directory ACL & health/doctor baseline (candidate schema; v38 expects 37 migration backups `before-v2..before-v38`).
2. Loopback `GET /api/v1/csrf` + `POST /api/v1/auth/login` + security header checks (`X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Permissions-Policy`).
3. Update owner skill profile (`POST /api/v1/workspace/intel/profile`) and register public source (`POST /api/v1/workspace/intel/sources`).
4. Sync source / create manual opportunity (`POST /api/v1/workspace/opportunities`) and verify Radar ranking (`GET /api/v1/workspace/intel/radar`).
5. Analyze opportunity (`POST /api/v1/workspace/intel/opportunities/{id}/analyze`) and prepare draft proposal (`prepare-draft`, `status='draft'`).
6. Create product research report (`POST /api/v1/workspace/product-research`) and verify live evidence / confidence score (`stale_evidence` flag).
7. Create product (`POST /api/v1/workspace/products`), queue & run factory build (`POST /api/v1/workspace/factory/jobs`, `/run`), verify QA pass + `MANIFEST.json` + download ZIP (`/download`), and approve (`/approve`).
8. Create marketplace listing draft (`POST /api/v1/workspace/marketplace/listings`), approve/export (`publish` -> `manual_publication_required` when unconfigured, or read-back verified when configured), and confirm manual URL (`confirm-manual`).
9. Generate & update marketing pack (`POST /api/v1/workspace/marketing/pack`, `PATCH /api/v1/workspace/marketing/assets/{id}`).
10. Record or sync marketplace order (`POST /api/v1/workspace/payments`) and confirm `verified=0` before bank reconciliation.
11. Upload disposable CSV statement (`POST /api/v1/workspace/settlement/reconcile`) and explicitly confirm settlement (`POST /api/v1/workspace/settlement/{id}/confirm`).
12. Inspect 11-dimension financial reconciliation report (`GET /api/v1/workspace/reconciliation`) and earnings intelligence (`GET /api/v1/workspace/earnings-intel`) for separated gross, fees, refunds, taxes, expenses, and realized profit.
13. Dispatch read/draft and consequential agent roles (`GET`/`POST /api/v1/workspace/agents*`), verify approval requirement, test `cancel` and bounded `retry`.
14. Trigger `emergency-stop` (`POST /api/v1/workspace/agents/emergency-stop`) and confirm blocked cycle/run, then clear stop.
15. Sign out (`POST /api/v1/auth/logout`) and verify protected routes return `401`.

If any command fails, preserve the disposable files for diagnosis and stop. Do not delete the original database or attempt repair in place.

## 8. Evidence record

| Check | Result (PASS / FAIL / NOT RUN) | Evidence / issue reference |
|---|---|---|
| Private directory and ACL checks | | |
| Registration / login / recovery smoke | | |
| Windows-specific test suite | | |
| Full unittest suite | | |
| Health + doctor | | |
| Live dashboard sign-in / sign-out | | |
| CRM notes and requirements persistence | | |
| Proposal → order → invoice workflow | | |
| Expense create / list / persistence | | |
| Payment linking and unverified sandbox boundary | | |
| Loopback-only server verified | | |
| Keyboard / contrast / screen-reader review | | |
| Backup to new path + restored-copy health | | |
| Payment safety boundary confirmed | | |

**Operator conclusion:** NOT ACCEPTED until every required row has a recorded result and all failures are resolved or explicitly accepted by the accountable owner.

**Important:** passing this local drill does not constitute an independent penetration test, hosted SaaS readiness, live-payment authorization, legal/accounting compliance, or a guarantee of income. Independent security review and explicit human release sign-off remain separate gates.
