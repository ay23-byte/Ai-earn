# Phase 7 Controlled Pilot & Product Validation Playbook

**Scope:** Controlled real-user pilot onboarding, anonymized product-validation telemetry, and Phase 7 -> Phase 8 exit criteria.
**Safety Posture:** Live payments remain blocked (`live_blocked: true`) throughout Phase 7 until explicit M11 sign-off (`docs/PRODUCTION_READINESS.md`). No dashboard redesign, extra AI agents, org/team RBAC, new marketplace connectors, or microservices rewrite are part of Phase 7.
**Selected Pilot Profile:** DigitalOcean App Platform is the application-runtime target, DigitalOcean is the application/database provider target, AWS S3 is the artifact-storage target, and the initial hard cohort cap is 25 accounts. Razorpay is selected for future evaluation only; live payment configuration is not approved. No provider infrastructure or live marketplace credentials have been provisioned or verified.

---

## 1. Entry Prerequisites (Phase 6 -> Phase 7)

Before inviting external pilot users onto the hosted Cloud API, verify **all** of the following:

1. **Automated Technical & Release Evidence:**
   ```sh
   python -m tools.launch_readiness --check-env --verify-ci-sha <release_sha> --json
   python -m tools.release_bundle --skip-load-benchmark --verify-ci-sha <release_sha> --output /tmp/release-evidence.json --json
   python -m tools.release_bundle --verify /tmp/release-evidence.json --expected-sha <release_sha> --json
   ```
2. **Infrastructure & External Security Sign-offs:**
   - Managed PostgreSQL 16+ (`PITR >= 30d`, `sslmode=verify-full`, `ai_earn_app` `NOBYPASSRLS`) and private KMS-encrypted versioned S3 provisioned (`infra_provisioned: true`).
   - Independent external penetration test completed against staging (`docs/PENTEST_HANDOFF.md`) with all critical/high findings resolved.
   - Manual browser contrast, keyboard navigation, and assistive-technology walkthrough completed (`docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md`).

---

## 2. Controlled Cohort Access Configuration

Keep self-registration gated during the pilot so only invited testers can create accounts and cohort growth stays bounded:

| Environment Variable | Purpose | Recommended Pilot Setting |
|---|---|---|
| `AI_EARN_PILOT_MODE` | Onboarding mode (`off`, `invite_only`, `closed`) | Production rejects `off`; use `invite_only` (switch to `closed` when cohort is full or paused) |
| `AI_EARN_PILOT_INVITE_CODES` | Comma-separated invite codes (`12..128` chars each, no whitespace) | Required for `invite_only`; rotate per cohort batch and store only in runtime secrets |
| `AI_EARN_PILOT_MAX_USERS` | Hard account cap (`1..10000`) | `25` for the selected initial cohort; change only through an approved pilot configuration |
| `AI_EARN_OPS_TOKEN` | Exclusive Bearer token (`32..128` chars) for `/api/v1/ops/*` | Required in production; session-cookie fallback is disabled |

In production, the invite-only account count and account insert are one serialized database transaction. SQLite obtains a write reservation with `BEGIN IMMEDIATE`; PostgreSQL takes a transaction-scoped advisory lock before counting. The API does not rely on a process-local lock, so separate replicas share the same cap. The PostgreSQL transaction uses `READ COMMITTED` for the post-lock count.

- Unauthenticated clients can inspect non-sensitive registration state via `GET /api/v1/pilot/policy` (`mode`, `invite_required`, `registration_open`, `max_users_configured`, `live_payments_blocked: true`) without exposing invite codes or user counts.
- `POST /api/v1/auth/register` validates `invite_code` with constant-time comparison (`403 invite_required`), rejects registration when `mode=closed` (`403 registration_closed`), and fails closed once `AI_EARN_PILOT_MAX_USERS` is reached (`403 pilot_capacity_reached`).

---

## 3. Monitoring Product Validation & Reliability

Operators inspect anonymized cohort progress and operational health without exposing user PII:

- **HTTP (requires `Authorization: Bearer $AI_EARN_OPS_TOKEN`):**
  - `GET /api/v1/ops/pilot?window_days=7` — anonymized cohort counts, 7-day active accounts/sessions, activation funnel (`has_customer`, `has_offer`, `has_pipeline_activity`, `has_invoice_or_sandbox_payment`, `has_factory_or_listing`, `has_automation`, `activated_core_workflow`), and live reliability summary.
  - `GET /api/v1/ops/metrics` and `GET /api/v1/ops/alerts` — latency (`p95`), `5xx` rate, worker queue depth, and threshold alerts (`docs/OPERATIONAL_RUNBOOKS.md` Runbook 12).
- **Operator CLI:**
  ```sh
  python -m tools.pilot_status --json --window-days 7
  python -m tools.ops_status --json --check-alerts
  ```

---

## 4. Phase 7 -> Phase 8 Exit Criteria

Do **not** unlock Phase 8 monetization or M11 live-payment review until all criteria hold:

1. **Product Activation:** Real pilot users complete the core end-to-end workflow (`activated_core_workflow`) and return across multiple days without operator hand-holding.
2. **Operational Stability:** Zero unresolved critical alerts (`critical_alerts == 0`), `http_5xx_rate <= 0.01` (with at least 20 requests observed), `http_p95_ms < 1500`, and verified PostgreSQL PITR / S3 recovery drills on the pilot environment.
3. **Explicit M11 Gate:** All 11 items in `docs/PRODUCTION_READINESS.md` are independently verified and signed by human reviewers before any code change enables `ProviderConfig(mode="live")`.
