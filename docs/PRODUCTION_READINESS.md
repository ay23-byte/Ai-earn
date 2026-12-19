# Production Readiness Checklist — Live Payments (Phase 11)

> **Evidence reconciliation:** The checklist remains the manual authorization gate for live payments, but its baseline and “current main after PR #122” section below are historical. Fetched `origin/main` is `17163c5a737122764967e16ffc7684bde0467fa7` (schema v38); this local checkout is dirty and is documented in `TESTING.md`/`COMPLETION_LEDGER.md`. No local gate or test authorizes live payments, deployment, or public launch; keep `live_blocked: true` until all current manual and external requirements are independently satisfied.

**Status:** `production_ready` reflects offline foundation readiness (`true` when all 11 automated checks PASS); **live remains blocked** (`live_blocked: true`, `live_ready: false until M11`). No live transactions have been enabled. This checklist must be **fully signed** before any live payment enablement. Live mode is blocked in code (`ProviderConfig` `mode=live` raises) and requires explicit human approval (M11) plus all automated verifications below. Do not process live money, store cards, or trust client success screens.

Passing this M11 checklist is necessary but not sufficient for Target 3 public commercial launch. Independent security assessment, provisioned production infrastructure, documented product/accessibility acceptance, approved payment configuration, and operational-readiness evidence are tracked separately in `docs/TARGET_3_PUBLIC_COMMERCIAL_LAUNCH.md`.

**Audited baseline:** `main` post-PR #114 (`fe8a2a79f16216277496c1b65b5e15319b3a5075`) + Phase 5/6 PRs #103–#115 (`ai_earn/storage`, `ai_earn/cloud_api`, `ai_earn/worker`, `ai_earn/agent`, `ai_earn/observability.py`, `tools/launch_readiness.py`, `tools/release_bundle.py`), state schema v33 (`LATEST_SCHEMA_VERSION = 33`, 32 pre-migration backups `before-v2..before-v33`). These hybrid storage, Cloud API/Worker, Local Agent, staging, observability, security-verification, and release-bundle changes do not weaken payment controls or satisfy a manual sign-off. This is a documentation baseline update, not a fresh independent security audit.
**Checklist reviewed:** 2026-12-03

### Historical pre-merge candidate snapshot — 2026-12-07 (preserved; superseded below)

This checklist's baseline metadata predates the current follow-up candidate. PR [#122](https://github.com/ay23-byte/Ai-earn/pull/122) is open at tested head `64a97f81593a77ba8c783dca6e24f36946702c15`; all configured GitHub CI checks, including Windows 3.11/3.13, passed, but no human review decision is recorded. The read-only `production_readiness.evaluate()` run reports the offline software checklist **11/11 PASS**, but `manual_approval_present=false`, `live_blocked=true`, and `live_ready=false`. The separate production deploy gate reports `infra_provisioned=false` and `env_ready=false`. No live-payment approval is granted by this note; retain all four unsigned human approval fields and the code-level live-payment block.

### Historical main status after PR #122 merge (superseded)

At that historical checkpoint, `main` was `9872a620d9498a261b797c1b2d732b0796fcb73b`. Exact-SHA CI passed all six Python jobs and all three Cloud Staging jobs. CI Compose smoke/failover passed; the deploy-hook job could exit successfully when its optional secret was unset, and its log was unavailable during that audit. Therefore a remote staging deployment and sustained soak were **not verified**. The then-local launch-readiness gate reported `ready_for_controlled_staging_soak: true` but `ready_for_public_launch: false`; its load benchmark was skipped.

The read-only `production_readiness.evaluate()` offline checklist reported **11/11 automated checks PASS**, but `manual_approval_present=false`, `live_blocked=true`, and `live_ready=false`. The separate production deploy gate reported `infra_provisioned=false` and `env_ready=false`. External pentest: **not performed**. Physical Windows/NVDA and human browser accessibility walkthrough: **incomplete**. Real-user pilot: **incomplete**. M11 human sign-off: **not signed**. Keep all four human approval fields unsigned and preserve the code-level live-payment block. These are historical facts from that snapshot, not a current deployment report; the dated checklist and PR summaries below remain unchanged.

PRs #62–#86 completed invoice/ledger, CRM detail, linked-record selector, local Ollama draft-provider, and release-checkpoint increments; Phase 4 PRs #96–#101 and PR 8 added opportunity-to-proposal pre-send approval, product factory QA/error hardening, marketplace read-back verification + live test-store harness, partial refunds/chargebacks/FX differences/tolerance CSV settlement reconciliation, scheduler pause/resume/status controls + retry classification, dashboard parity + E2E tests, and security hardening; Phase 5 PRs #103–#109 added storage abstraction, PostgreSQL v33 + `FORCE ROW LEVEL SECURITY` persistence, FastAPI Cloud API + S3ArtifactStore + CloudWorker, Docker/Compose staging + PITR drill, Optional Local Agent (`ai_earn agent`), and production operations/recovery rehearsal (`docs/PHASE_5_ACCEPTANCE_REPORT.md`). None of these changes satisfy any manual sign-off gate. Payment records must remain unverified unless an operator explicitly verifies a manually recorded payment after it is settled and CSV-matched; sandbox and provider-backed records must never be promoted to verified income by a local UI action.
**Gate:** M11 (see `PAYMENTS.md`). This document IS the production readiness checklist.

## Checklist — all 11 must pass before live enablement

| # | Item | Verification (automated where noted) | Evidence | Owner | Signed |
|---|------|--------------------------------------|----------|-------|--------|
| 1 | **Complete security review.** | Automated: `docs/SECURITY_REVIEW.md` exists, non-empty, contains current threat scope, and `ai_earn/production_readiness.check_security_review()` passes. Manual: independent reviewer signs date + scope. | `docs/SECURITY_REVIEW.md`, `check_security_review()` | Security | ☐ |
| 2 | **Complete webhook verification tests.** | Automated: `tests/test_payment_providers.py` + `production_readiness.check_webhook_verification()` — Razorpay `X-Razorpay-Signature = HMAC-SHA256(raw_body, secret)` hex before JSON parse, Stripe `Stripe-Signature: t=..,v1=HMAC-SHA256(t.raw_body, secret)` with 300 s, constant-time compare, raw-body before parse, amount/provider_order_id binding, replay rejection. Run `python -m unittest tests.test_payment_providers -v` + `tests/test_production_readiness.py::Webhook`. | `tests/test_payment_providers.py`, `check_webhook_verification()` | Payments | ☐ |
| 3 | **Verify reconciliation.** | Automated: `check_reconciliation()` — create order → authorized → captured → settled, then `PaymentProviders.reconcile()` verifies audit replay, amount binding, `local_only`, no card columns, event counts match audit. Run `python -m unittest tests.test_payment_providers.TestReconciliation` + `test_production_readiness`. | `payment_providers.reconcile()`, `check_reconciliation()` | Payments | ☐ |
| 4 | **Verify duplicate event handling.** | Automated: `check_duplicate_handling()` — same `event_id`+`body_hash`+`operation_key` idempotent returns same status; same `event_id` with different body/amount/operation_key fails closed (`Conflicting webhook event`); out-of-order `created→settled` rejected. Tests: `test_payment_providers` duplicate/idempotency + `test_production_readiness`. | `payment_provider_events` unique `event_id`, `check_duplicate_handling()` | Payments | ☐ |
| 5 | **Verify refunds.** | Automated: `check_refunds()` — `captured`/`settled`→`refunded` allowed, `created`/`failed`→`refunded` denied, amount>order denied, owner-isolated, idempotent via `operation_key`, audited. Refunds are sandbox `refunded` until bank-verified. Tests: `tests/test_payment_providers` refund + `check_refunds()`. | `handle_refund()`, `handle_webhook` `refunded`, `check_refunds()` | Payments | ☐ |
| 6 | **Verify failed payments.** | Automated: `check_failed_payments()` — `created→failed`, `authorized→failed`, `captured→failed` allowed; `settled`→`failed` denied; failed is terminal except to `failed` idempotency. No client success inferred. Tests: `test_payment_providers` failed transitions + `check_failed_payments()`. | `TRANSITIONS` `failed`, `check_failed_payments()` | Payments | ☐ |
| 7 | **Verify settlement records.** | Automated: `check_settlement_records()` — `captured→settled` only, `get_settlement_status()` returns `settled` only when `settled` event exists (never inferred), owner-isolated, events logged. Tests: `test_payment_providers` settlement + `check_settlement_records()`. | `get_settlement_status()`, `handle_webhook` `settled`, `check_settlement_records()` | Payments | ☐ |
| 8 | **Verify audit trails.** | Automated: `check_audit_trails()` — every order has `provider_order_created` + exactly one audit row per `state_operations` entry; `_owned` replays `state_audit` and rejects inconsistent history; `state_audit` + `state_operations` counts match; `check_integrity` passes. No `DELETE`/`UPDATE` of audit in services. | `state_audit`, `state_operations`, `_check_audit_operation_balance`, `check_audit_trails()` | Data | ☐ |
| 9 | **Verify backups.** | Automated: `check_backups()` — `StateStorage` migration creates `before-v2..before-v{LATEST}` (`LATEST_SCHEMA_VERSION - 1`) via `backup_to` to a new private path, never `REPLACE`; `health --with-backups` / `check_with_backups` reports `ok` with `count==expected`. The mixed local v39 tree expects 38 backups; the exact Feature 006 v38 candidate expects 37. The v39/worker focused tests are local-only (11 passed, no skips); a coordinated disposable restore drill remains open (see `BACKUP_AND_RECOVERY.md`). Tests: `test_state_migration_v39`, `test_sqlite_worker_backup`, `test_health.with_backups`, `check_backups()`. | `state_storage.backup_to`, `health.check_with_backups`, `check_backups()` | Ops | ☐ |
| 10 | **Verify error recovery.** | Automated: `check_error_recovery()` — `_check_sandbox_payment_integrity`/`_check_operation_results`/`_check_audit_operation_balance`, `StateRecoveryComparison.compare_snapshot` reports per-table differences, `os._exit` partial-write rollback tests, `backup_to` to new path never overwrites, `doctor --plan-init` read-only plan. Tests: `test_state_crash_recovery`, `test_state_recovery_comparison`, `test_recovery_drill`, `check_error_recovery()`. | `state_storage`, `state_recovery_comparison`, `doctor`, `check_error_recovery()` | Ops | ☐ |
| 11 | **Verify configuration separation.** | Automated: `check_configuration_separation()` — `ProviderConfig` `(provider,mode)` separate (sandbox vs live never share `webhook_secret`), live blocked without `docs/PRODUCTION_READINESS.md` sign-off, env vars `AI_EARN_ENV`/`AI_EARN_AUTH_DB`/`AI_EARN_STATE_DB` validated without logging, `.env` not loaded, secrets 32..128 bytes, never in repo/tests/logs/`dashboard_metrics`, no card storage (`PRAGMA table_info` has no `card`), provider/mode isolated in `handle_webhook`. Tests: `test_config`, `test_payment_providers.test_live_blocked`, `test_production_readiness`. | `ProviderConfig`, `config.Settings`, `check_configuration_separation()` | Security | ☐ |

## Manual Sign-off (required)

Live transactions remain **blocked** until **all 11** above are `PASS` **and** this section is signed:

- **Security reviewer:** ________________  Date: __________  Result: PASS / FAIL
- **Payments reviewer:** ________________  Date: __________  Result: PASS / FAIL
- **Ops reviewer:** ________________      Date: __________  Result: PASS / FAIL
- **Final approver (explicit M11):** ________________  Date: __________  Result: PASS / FAIL

Signing requires: independent verification of each evidence command above on a **disposable** private database (never reuse live DB), plus `python -m compileall -q ai_earn tests` OK, `python -m unittest discover` OK (Do not use a hard-coded historical test total; capture the current run's totals and skips for each OS/Python matrix leg), `git diff --check` clean, secret scan (`BEGIN PRIVATE KEY`, `sk-`) clean, and `ai_earn.production_readiness.evaluate()` reports `production_ready: true` offline (11 PASS) with `live_blocked: true` / `live_ready: false` until M11 form is stored out-of-repo and code gate is explicitly updated with the approval commit.

## How to verify (disposable)

```sh
python -m compileall -q ai_earn tests
python -m unittest discover -v  # record the exact current total, pass count and skips from this run; do not reuse historical totals
python -m ai_earn health --json --with-backups
python -m ai_earn doctor --json
# automated checklist (read-only, no network, no card, no live):
python -c "from ai_earn.production_readiness import evaluate; import json,os; print(json.dumps(evaluate(os.environ), indent=2))"
python -m unittest tests.test_production_readiness -v
python -m unittest tests.test_payment_providers -v
```

Live enablement is a **code change** (remove `ProviderConfig` live block after this checklist is signed and committed) plus independent deployment review; it is not flipped by this checklist file alone. Until M11 sign-off, `live_blocked` stays `true` (`live_ready` false) while offline `production_ready` is `true` when `health` `ok` and 11 checks PASS (`health`/`status` report offline readiness; `production_readiness.evaluate()` shows `production_ready:true`, `live_blocked:true`).

## References

- `PAYMENTS.md` Gate M11, `SECURITY.md`, `SECURITY_REVIEW.md`, `THREAT_MODEL.md`, `BACKUP_AND_RECOVERY.md`, `DEPLOYMENT.md`, `FEATURE_MATRIX.md`, `docs/PHASE_STATUS.md`
- Provider docs: Razorpay `X-Razorpay-Signature` HMAC-SHA256(raw_body) hex; Stripe `Stripe-Signature` `t=..,v1=HMAC-SHA256(t.raw_body)` hex + 300 s tolerance + multi-v1.

Preserve warning: “Never mark a payment as received based only on a client-side success screen or unverified placeholder.” — No live-money enablement is authorized by this checklist. The current branch/main baseline must be re-audited before any future M11 decision. The baseline SHA above identifies the latest reviewed documentation checkpoint, not independent reviewer approval.
