# Ai-earn

Ai-earn is a **local-first freelance workflow and small-business management application**. It helps an operator organize manually sourced opportunities, package services, prepare proposals, manage customers and projects, track delivery, prepare local invoice/PDF records, and maintain local finance records.

It is an earning-workflow tool, not an income guarantee, autonomous client-acquisition service, hosted SaaS, or live payment gateway.

> **Repository/release status (observed):** This active branch is `arena/47701250-ai-earn` at local `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419` with a dirty worktree. Fetched `origin/main` matches `git ls-remote` at `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`; the latest exact-SHA Python and Cloud Staging workflows are reported successful ([Python](https://github.com/ay23-byte/Ai-earn/actions/runs/49848037353), [Cloud Staging CI](https://github.com/ay23-byte/Ai-earn/actions/runs/49848037326)). Some matrix-conditional steps were skipped, and passing staging CI is not evidence of a remote deployment. GitHub's run/merge timestamps postdate the supplied 2026-12-11 session date; the unresolved chronology discrepancy is recorded in [`docs/MAIN_CI_EVIDENCE.md`](docs/MAIN_CI_EVIDENCE.md), so do not backdate those observations. Two distinct local Chromium suites now pass in the dirty worktree: the data-only Product QA preview renderer smoke and a generated-app suite that smoke-renders all eight allow-listed template homepages, exercises detailed workflows for two templates, and verifies one browser-measured responsive repair. Neither has an exact-SHA CI result for this worktree, and neither records Product Factory owner-job QA evidence. No production deployment, live payment, marketplace write, real customer contact, or external pentest is evidenced. Public launch remains unverified and `live_blocked: true`; see [`docs/TESTING.md`](docs/TESTING.md), [`docs/BROWSER_QA_SMOKE_EVIDENCE.md`](docs/BROWSER_QA_SMOKE_EVIDENCE.md), [`docs/GENERATED_APP_BROWSER_QA_EVIDENCE.md`](docs/GENERATED_APP_BROWSER_QA_EVIDENCE.md), and [`docs/COMPLETION_LEDGER.md`](docs/COMPLETION_LEDGER.md).

## Current capabilities

- **Opportunities & Opportunity Intelligence:** manual and SSRF-validated public-source intake (`github_public`, `rss_feed`, `remoteok_api`), skill-fit radar ranking, prompt-injection sanitization, vetting and pursuit workflow.
- **Services, portfolio & proposals:** service catalog, pricing/scope, customer-linked proposal drafting and review, and locally tracked manual submission/client-decision statuses. Ai-earn does not send proposals or verify client outcomes.
- **CRM & projects:** owner-scoped customer records, notes and requirements, customer-linked projects, project task lifecycle and execution history.
- **Digital Product Research, Spec Studio & Product Factory:** 9-factor research scoring with SSRF-safe source checks and public GitHub competitor signals; owner-scoped typed product specifications with provenance, explicit completeness validation, append-only revision history, and exact-revision approval; approved specs can queue (but not automatically run) deterministic stdlib factory jobs that produce QA-checked ZIP packages across all 5 formats (`pdf_ebook`, `spreadsheet_xlsx`, `notion_template`, `python_tool`, `website_asset`).
- **Marketplace Distribution, Sales Sync & Marketing Studio:** truthful API draft/active status for Shopify/Etsy (including Etsy digital-file upload), manual export pack workflow (`manual_publication_required` until confirmed), v36 listing approvals bound to the current Product Factory QA package, idempotent sales/order/fee/refund reconciliation (`gumroad`, `lemonsqueezy`, `shopify`, `etsy`), and editable marketing asset drafts.
- **Controlled website distribution (manual-only):** preview/staging/production history, revision/package-bound manual export ZIPs, environment-variable *names* only, owner cost estimates, local archive health checks, and approval-gated production/rollback handoffs. No hosting provider is integrated; DNS, HTTPS, provider pricing, public health, provisioning, and remote deployment are not verified or performed.
- **Orders, invoices & finance:** convert accepted customer-linked proposals into orders; create local invoice/PDF records; ledger, expense/fee/partial-refund/chargeback/FX-difference tracking, tolerance-aware bank CSV statement reconciliation, and strict separation between pipeline estimates, unverified sales/payments, and operator-verified settled cash.
- **AI assistance & isolated development tools:** local stub/Ollama drafts are unverified and chat cannot invoke tools. When a private `DevelopmentEngine` is configured, an authenticated caller can explicitly dispatch its fixed, owner-scoped project/file/build tools; schema v35 records development-tool idempotency, status, result/error, timeout, cancellation, and audit history. A separately configured isolated worker is required to run queued compile/lint/test jobs. Deletion/repair changes require a distinct human decision bound to the stored change set. Generic business-tool approvals remain consent-only; business, production, and payment execution remain disabled.
- **Dashboard and workspace API:** authenticated local workspace endpoints and 18-section SPA UI (including Spec Studio for research, editable revisions, explicit approval, and approved-spec job queueing; build execution remains separate), plus the read-only snapshot workflow retained as an offline fallback.
- **Security and recovery:** local authentication, owner-scoped data access, audit/idempotency records, private database paths, schema v38 integrity checks on fetched `main` (the dirty active branch adds local v39 lifecycle migrations, without exact-SHA CI), owner-scoped manual deployment exports, backup and recovery tooling.

The feature set is evolving. Local task completion does not prove that an external deliverable was sent or accepted. A local invoice or synced marketplace order does not prove bank settlement (`payment_records.verified` remains `0` until explicitly reconciled).

## Important safety boundaries

- **Live payments remain blocked.** Sandbox/test events are not real payment evidence or bank settlement.
- Never mark income verified from a screenshot, client-side success page, manual claim, or sandbox webhook.
- Do not store card data or expose the local app or SQLite files directly to the public internet.
- Use disposable test data until you have completed operator acceptance and obtained an independent security review.
- Keep backups; do not delete, overwrite, or reset an existing database as a troubleshooting shortcut.
- Ai-earn does not guarantee earnings or independently obtain paying clients.

See [the current release checkpoint](docs/CURRENT_RELEASE_CHECKPOINT.md), [Phase 4 acceptance report](docs/PHASE_4_ACCEPTANCE_REPORT.md), [production-readiness gate](docs/PRODUCTION_READINESS.md), [security review](docs/SECURITY_REVIEW.md), and [payments boundary](docs/PAYMENTS.md).

## Supported local setup (Windows-first)

Use a **new, private directory** for disposable data. Do not point these commands at an existing personal database unless you have reviewed the migration and backup procedures.

~~~powershell
git clone https://github.com/ay23-byte/Ai-earn.git
cd Ai-earn
python -m venv .venv

# Create a new private directory on a trusted local NTFS drive.
$private = Join-Path $HOME "AiEarn-Private-Test"
.\.venv\Scripts\python.exe -c "from pathlib import Path; from ai_earn.windows_security import create_private_directory; create_private_directory(Path(r'$private'))"

# Keep both database files inside that private directory.
$env:AI_EARN_ENV = "development"
$env:AI_EARN_LOG_LEVEL = "INFO"
$env:AI_EARN_AUTH_DB = Join-Path $private "auth.sqlite3"
$env:AI_EARN_STATE_DB = Join-Path $private "state.sqlite3"

# Register a disposable account. Save the one-time recovery code privately.
.\.venv\Scripts\python.exe -m ai_earn auth register

# Initialize only the new state database. Type YES when prompted.
.\.venv\Scripts\python.exe -m ai_earn tracker init

# Verify the private stores and migration backups.
.\.venv\Scripts\python.exe -m ai_earn health --json --with-backups
.\.venv\Scripts\python.exe -m ai_earn doctor --json

# Open the local tracker.
.\.venv\Scripts\python.exe -m ai_earn tracker open
~~~

## Launch the live local dashboard

After the auth and state databases have been initialized, start the authenticated
loopback application server in a separate PowerShell window:

~~~powershell
# Reuse the same AI_EARN_* environment variables set above.
.\.venv\Scripts\python.exe -m ai_earn serve
~~~

Open [http://127.0.0.1:8765/](http://127.0.0.1:8765/) and sign in with the
local account. The browser uses an HttpOnly session cookie and CSRF protection;
the server binds to loopback only. Workspace records and dashboard metrics load
from the local database. Stop the server with Ctrl+C. Do not expose this server
through a tunnel, reverse proxy, LAN bind, or public internet.

The JSON snapshot workflow remains available as an offline, read-only fallback
when the local application server is not running. The snapshot is not a live
connection.

The helper refuses unsafe or pre-existing private directories. If setup fails, stop and inspect the files; do not delete them or retry initialization blindly. The detailed runbook, including dashboard startup and recovery, is in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) and [docs/BACKUP_AND_RECOVERY.md](docs/BACKUP_AND_RECOVERY.md).

Runtime application code uses the Python standard library. Development quality tools are pinned separately in requirements-dev.txt.

## Developer verification

The CI workflow tests Python 3.11 and 3.13 on Ubuntu and Windows. It runs Ruff, mypy (including strict checks on selected modules), compilation, repository security checks, dependency audit policy checks, health/doctor probes, and the full unittest suite.

### Real Chromium browser QA (test-only)

These suites exercise separate boundaries and are not Product Factory owner-job evidence:

- The existing `tools/browser_qa` smoke tests the sandboxed, data-only Product QA preview renderer; it does not run generated project code.
- `tools/generated_app_browser_qa` renders the homepage of all eight current allow-listed templates in real Chromium, completes synthetic browser workflows for `business_website` and `subscription_saas`, and proves a browser-measured responsive defect is fixed by the existing allow-listed repair. It does not test live-provider output, full workflows/role behavior across all templates, the owner-approval/API lifecycle, or production deployment.

Run the generated-app suite with Node 20+ and Python 3.11+:

~~~sh
npm ci --prefix tools/generated_app_browser_qa --ignore-scripts --no-audit --no-fund
npm test --prefix tools/generated_app_browser_qa
npm audit --prefix tools/generated_app_browser_qa --audit-level=moderate
~~~

The Python workflow is configured to run install, audit, and these browser tests on Linux/Python 3.13 with Node 22. A local pass is not a substitute for that exact-commit CI result or human accessibility acceptance.

Run the same core checks locally:

~~~powershell
python -m pip install -r requirements-dev.txt
python -m ruff check ai_earn tests tools
python -m mypy
python -m mypy --strict ai_earn/financial_math.py ai_earn/migrations ai_earn/postgres_adapter.py ai_earn/structured_logging.py ai_earn/connectors
python -m compileall -q ai_earn tests tools
python -m tools.security_check
python -m unittest discover -v
git diff --check
~~~

The Windows CI matrix is important for ACL-specific behavior, but it does not replace a smoke test on the operator's own Windows device. Record the exact commit, platform, test totals, skips and failures when reporting verification; do not copy historical test counts.

## Project documentation

- [Project completion master prompt](docs/PROJECT_COMPLETION_PROMPT.md)
- [Current release checkpoint](docs/CURRENT_RELEASE_CHECKPOINT.md)
- [Deployment runbook](docs/DEPLOYMENT.md)
- [Backup and recovery](docs/BACKUP_AND_RECOVERY.md)
- [Production readiness and live-payment gate](docs/PRODUCTION_READINESS.md)
- [Security review and threat boundaries](docs/SECURITY_REVIEW.md)
- [Windows testing](docs/WINDOWS_TESTING.md)
- [User guide](docs/USER_GUIDE.md)
- [Phase history](docs/PHASE_STATUS.md) — historical record; older entries may describe earlier capabilities and are not the current feature inventory.
