# User Guide — Ai-earn (2026-12-10, Schema v36 candidate)

> **Safety Notice:** Current-main CI passed isolated Compose staging smoke/failover checks, and the readiness gate reports `ready_for_controlled_staging_soak: true`. This is a readiness decision, not proof of a remote staging deployment or sustained soak. **Live payments remain blocked (`live_blocked: true`)** until M11 human sign-off (`docs/PRODUCTION_READINESS.md`). Any sandbox or local invoice/payment record is **unverified** until settled and explicitly confirmed against external evidence.
>
> **Current-main status:** PR #122 is merged at `9872a620d9498a261b797c1b2d732b0796fcb73b`; exact-SHA CI passed all six Python jobs and all three Cloud Staging jobs. Production infrastructure is unprovisioned; the external pentest has not been performed; physical Windows/NVDA and human accessibility walkthroughs are incomplete; the real-user pilot is incomplete; and M11 is unsigned. Public launch remains not ready. See `docs/CURRENT_RELEASE_CHECKPOINT.md`; this guide does not certify a release or authorize deployment.
>
> **Candidate scope:** This working-tree guide documents schema v36, the v34 Spec Studio workflow, Prompt 6's explicitly authenticated isolated-development tool dispatch, and Prompt 7's owner-scoped manual distribution workflow. The linked main-branch checkpoint remains a historical baseline until this candidate is reviewed, merged, and separately released; do not treat this candidate as infrastructure or deployment authorization. Hosting deployment is not integrated: preview/staging/production records create manual archives only, production and rollback exports require owner confirmation, and no public DNS/HTTPS/health verification is performed. Generic business approvals remain consent-only, and live payment actions remain disabled.

## Quick start (POSIX)

```sh
python3 -m venv .venv
.venv/bin/python -m ai_earn status  # {ok:true, live_blocked:true}
mkdir -m 700 ~/.ai-earn-private
export AI_EARN_AUTH_DB=~/.ai-earn-private/auth.sqlite3
export AI_EARN_STATE_DB=~/.ai-earn-private/state.sqlite3
.venv/bin/python -m ai_earn auth register   # hidden password, save one-time code
.venv/bin/python -m ai_earn tracker init    # type YES, creates state.sqlite3 + 35 before-v*.sqlite3 (v2→v36)
.venv/bin/python -m ai_earn serve           # starts loopback dashboard on http://127.0.0.1:8765/
```

Windows: use PowerShell `ai_earn.windows_security.create_private_directory` (see `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md` for full ASUS/Windows walkthrough). The private dir must be on a fixed NTFS drive, not a reparse point; never reuse an untrusted ancestor.

## Cloud Pilot & Hybrid Mode Quick Start

When connecting to a hosted staging/pilot Cloud API (`AI_EARN_STORAGE_BACKEND=postgres`, `AI_EARN_ARTIFACT_BACKEND=s3`):
- If `AI_EARN_PILOT_MODE=invite_only`, the sign-in screen automatically checks `GET /api/v1/pilot/policy` and reveals the `invite_code` field during account registration.
- If `AI_EARN_PILOT_MODE=closed`, self-registration is disabled cleanly in the UI.
- Optional workstation Local Agent (`python -m ai_earn agent pair|run|status`) pairs via a single-use 5-minute pairing code and executes only explicitly approved local capabilities.

## Everyday use

- **Add financial:** `tracker open` + `data {export|delete}` (owner-scoped export 50MB redacted, deletion `DELETE <8>`) + `health [--json] [--with-backups]` + `production`` → `1` → title → INR amount (e.g., `123.45`). Stored as `potential` (unverified), amount immutable.
- **Advance financial:** `3` → ID → `YES` → `potential → quote_asserted → contract_asserted → invoice_asserted → initiated_asserted` (each requires `YES`, `confirmed=True`).
- **Withdraw financial:** `4` → ID → `YES` → `withdrawn`.
- **List financial:** `2` → pages 100 at a time, `YES` for next.
- **Add opportunity (v15):** `5` → title → source URL (http/https) → budget INR → deadline 0 or future timestamp → risk low/medium/high/unknown → skill tags. Stored as `discovered` (unverified, `budget_not_revenue`).
- **List opportunities:** `6` → optional status/risk filters → pages 50.
- **Manage opportunity:** `7` → ID → 1 vetted / 2 pursuing / 3 archived / 4 dismissed → YES (transitions `discovered→vetted→pursuing→archived/dismissed` etc).
- **Ranked opportunities:** `8` → limit (default 20) → draft heuristic (budget desc, risk low→high, deadline asc), unverified.
- **Add service (v16):** `9` → title → scope → deliverable → price INR → revisions 0-100. Stored as `draft` (unverified catalog, not verified offering). Publishing changes the local catalog status only.
- **Proposals:** `53` creates a local draft, `54` prepares an unverified AI draft, and `55` lists/manages proposals. “Record external submission” is a local status transition only; the app does not send or upload proposals. Record it only after you submit through the destination yourself.
- **Add product (v17):** `13` → title → description → version `[A-Za-z0-9._-]` → price INR. Stored as `draft` (unverified).
- **Add customer (v17):** `16` → name → contact → source. Stored as `lead` (unverified). Then `15` manage product publish/archive, `18` manage customer contacted/converted/rejected. `14`/`17` list with filters.
- **Communications (local-only):** `19` creates a message draft; `20` lists records; `21` can mark a message sent only after you have sent it outside Ai-earn and confirm the prompt. Nothing is transmitted by this tracker.
- **Ledger (v18):** `22` → 1 add (kind income/expense/refund/fee, amount INR, note 0-500), 2 list, 3 net (income - expense - refund - fee, unverified). For 11-concept:
- **Invoices (v20):** `28` → order ID → creates `draft` (invoice_number auto `INV-...`, amount snapshot). `29` list (status draft/issued/paid/overdue/void + order filter, pages 50). `30` manage → 1 issued (stores PDF stub SHA-256), 2 paid, 3 overdue, 4 void, 5 pdf (prints stub, checks hash) — all require `YES` except pdf.
- **Ledger 11-concept (v20):** `Ledger.eleven_concepts` / `DashboardMetrics.ledger_11` / `dashboard` `11-CONCEPT` — 11 buckets: proposed, quoted, contracted, invoiced_asserted, invoiced_drafts, invoices_issued (PDF stub), payment_initiated (all unverified), payment_received_verified (`not_implemented` 0), payment_settled (`synthetic`), refunds/expenses/fees (unverified), ledger_net_unverified, net_realized_synthetic = settled(synthetic) - refunds - fees - costs (not bank-verified).
- **Add followup (v19):** `23` → customer ID → due timestamp 0..4102444800 → note 0-500. Stored as `pending` (unverified). `24` list (customer/status filters, pages 50), `25` complete/cancel (1 completed, 2 cancelled, requires YES).
- **CSV (v19):** `26` import (paste lines, end with `.`, prefix 1-64 for idempotency, header name,contact,source, 1000-row/1M limit), `27` export (CSV to terminal).
- **Provider sandbox (v21):** `31` create order (amount INR, generates `order_...` sandbox), `32` list (provider/status filters), `33` webhook (paste JSON + sig, verified HMAC raw-body before parse, amount binding, idempotent event_id).
- **Connectors (v22):** `46` list (gmail/drive/github/manual, stub sandbox), `47` fetch (choose gmail/drive/github, limit 1-100, bounded normalize, throttle 10/min), `48` import via connector (choose connector + prefix 1-64, limit, `import_from_connector` idempotent, manual fallback).
- **Analytics (v22):** `42` summary (funnel+conversion+MRR+workload all-time glance), `43` funnel (by-status in window), `44` MRR monthly (ledger income buckets UTC), `45` export CSV (1M cap, header metric,period_from,period_to,value,verification,note).
- **AI assistant:** `34` lists generic tool previews, `35` records a consequential consent request, `36` lists approvals, `37` records an approved/rejected consent decision, `38` revokes a request, `39` generates an unverified draft, and `40` controls the approval stop. Choice `41` remains disabled. Generic business approvals never execute actions, and chat cannot dispatch tools. Explicit development-tool dispatch is available only through the authenticated dashboard/API when the isolated engine is configured; it writes to the v35 owner-scoped execution ledger. File deletion and repair are separate, revision-bound human decisions. Builds only run if the separate sandbox worker is configured and running.
- **List services:** `10` → optional status filter draft/published/archived → pages 50.
- **Manage service:** `11` → ID → 1 publish / 2 archive → YES (transitions `draft→published→archived` etc, `draft→archived` allowed).
- **Portfolio:** `12` → 1 add item (service ID + title + description) / 2 list items (service filter, pages 50). Items are demo only, linked via FK `service_id`.
- **Dashboard:** Run `python -m ai_earn serve` (`http://127.0.0.1:8765/`) for the live authenticated SPA dashboard, or export an offline read-only snapshot via `python -m ai_earn dashboard snapshot` (`data export` 50MB redacted owner-scoped / `data delete` `DELETE <8>` two-phase) and load it in `dashboard/connected.html`. The Spec Studio supports research, editable specifications saved as append-only API revisions, explicit approval, and queueing a factory job from the exact approved spec; queueing does not start generation. Pre-hardening v34 revisions display a warning because the legacy hash did not cover generation metadata; review it before continuing. The AI Development view explicitly dispatches only allow-listed workspace/build operations when an isolated development engine is configured; build jobs need a separately configured worker. The Website Deployment Readiness panel accepts only an exact QA-approved `website_asset` package and creates checksummed manual handoff ZIPs; it does not deploy or contact a host. Production and rollback require an extra explicit confirmation to prepare a manual export only. Provider pricing, DNS, TLS, and public health remain unchecked. Verify backup health with `python -m ai_earn health --json --with-backups` (35 `before-v*.sqlite3` backups expected for this v36 candidate).
- **Revenue CSV from the dashboard:** the current candidate quotes data fields, doubles embedded quotes, and neutralizes formula-like text from snapshots. CSV contains analytics/pipeline values, not proof of verified receipts or bank settlement. Review data before sharing; do not treat a CSV value as payment evidence.

## Troubleshooting with doctor

```sh
python -m ai_earn doctor          # human + JSON
python -m ai_earn doctor --json   # machine only
python -m ai_earn doctor --plan-init  # recovery steps
```

Statuses: `not_configured` (set env), `relative_path`, `invalid_path`, `permission_error` (fix 0700/0600 or Windows ACL), `missing` (restore or `tracker init`), `empty_file`, `not_a_database`, `unsupported_schema`/`incompatible_schema`, `ok`.

## Backups

- **Do not** delete `before-v*.sqlite3`. To backup: `python -c "from pathlib import Path; from ai_earn.state_storage import StateStorage; StateStorage(Path(os.environ['AI_EARN_STATE_DB'])).backup_to(Path('~/backup/state.sqlite3'), confirmed=True)"` to a **new** private path.
- Restore = copy backup **to new path**, verify with `doctor`, swap env.

## Security tips

- Use a personal OS account, not shared. Anyone with DB read/write can bypass local auth.
- Save recovery code **outside** the private dir, paper or password manager.
- Sessions expire in 30 min; `R` after login → `YES` replaces code (old invalidated).
- Rate-limited (too many → wait 15 min). Never paste passwords/codes in chat.
- Keep `AI_EARN_*_DB` on same trusted parent; never in repo.

## What is not ready

- Opportunity discovery is experimental local drafts only (v15 `opportunities`, manual/connector, unverified, draft ranking, stub AI helpers). No verified external source, no evidence scoring.
- Service catalog & portfolio are experimental local drafts only (v16 `services` draft→published→archived, `portfolio_items` demo, unverified). Product workspace & customers are experimental local drafts only (v17 `products` draft→published→archived, `customers` lead→…→converted/rejected, unverified). Communications & ledger are experimental local drafts only (v18 `communications` draft→sent→archived, `ledger_entries` income/expense/refund/fee net unverified). Followups & CSV are experimental local drafts only (v19 `followups` pending→completed/cancelled, customer CSV import/export 1M/1000-row limits, unverified). No external send/settlement, no delivery proof, no external publish/sync.
- No verified CRM, no invoicing PDF beyond stub, no verified ledger settlement, no Razorpay/Stripe live, no autonomous AI. `followups` pending→completed/cancelled and CSV (v19) are local drafts only, not verified external tasks; `invoices` v20 are local stubs with deterministic PDF `STUB|11-CONCEPT` and SHA-256 hash, not issued demands. Do not enter real customer/financial data.

See `docs/ARCHITECTURE.md`, `DATABASE.md`, `PAYMENTS.md`, `SECURITY_REVIEW.md` for limits.


## First-run onboarding

Run `python -m ai_earn onboarding` (with `AI_EARN_AUTH_DB` and
`AI_EARN_STATE_DB` set) to see a checklist computed from your actual
records — service created/published, first customer, opportunity,
proposal, planned work, invoice, recorded income, optional AI provider —
plus the single next action. It creates nothing and shows no demo data.
