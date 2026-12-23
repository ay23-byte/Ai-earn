# Commercial Readiness, Operations & Production Sign-Off (Phases A–E)

**Date:** 2026-12-04  
**Baseline:** `main` post-PR #120 (`082d34381aece63ca85497070c4eebfb25a37759`) + branch `arena/ae75ae92-ai-earn`  
**Schema:** `v33` (`LATEST_SCHEMA_VERSION = 33`, `82` tables, `76` PostgreSQL `FORCE ROW LEVEL SECURITY` tenant tables)

> **Historical baseline warning:** The PR #120 / schema-v33 / PR #122 status below is a dated snapshot, not the current branch or release posture. Fetched `origin/main` has since advanced; consult the current Feature 012 checkpoint and evidence in [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md), [`FEATURE_012_CONSENT_ACCEPTANCE_REPORT.md`](FEATURE_012_CONSENT_ACCEPTANCE_REPORT.md), and [`FEATURE_012_SECURITY_LIVE_READINESS.md`](FEATURE_012_SECURITY_LIVE_READINESS.md). No local gate or historical CI authorizes launch or live payments.

### Current Feature 012 readiness (supersedes older Feature 012 references below)

**No live-provider acceptance has occurred, and nothing here authorizes a launch.** PR #156 is merged at `3d559b4e16fbc69ba678809a5bbf10ac11bcbce0`. The owner-operated acceptance command is implemented but has only run against a loopback stand-in. See [`FEATURE_012_LIVE_ACCEPTANCE_READINESS.md`](FEATURE_012_LIVE_ACCEPTANCE_READINESS.md). The cloud infrastructure, external pentest, physical Windows, pilot and M11 payment gates below are all still open.

Earlier checkpoint, before PR #156 merged: PR #155 is merged on main at `695c7d2ad14b4ed7d68c5d068cc906fa31b0b880`; its tested head passed Python matrix, PostgreSQL 16/RLS, 12-call cap proof and Cloud/Staging checks. The authenticated Chromium result uses a deterministic fixture and is **not** live-provider verification. The post-merge independent audit and current candidate fixes are documented in [`FEATURE_012_POST_PR155_AUDIT.md`](FEATURE_012_POST_PR155_AUDIT.md); CI for those changes is pending. Ollama is not configured or probed, and model identity/compatibility is unverified. Live generation remains pending explicit owner authorization; commercial/production readiness remains pending. No live provider request, model download, paid request, or manual deployment was performed by the audit. The main-merge staging workflow's remote hook outcome is unverified; owner should inspect staging deployment history. The pre-existing dated sign-off tables below are historical and confer no authorization.

This document consolidates the **Phases A–E** acceptance program, clearly separating **automated/in-repo verification at the recorded baseline** from **external/physical human sign-off gates (pending operator execution)**.

### Historical pre-merge candidate snapshot — 2026-12-07 (preserved; superseded below)

The dated Phase A–E rows below are historical sign-off evidence, not approval for the current candidate. At the 2026-12-07 snapshot, PR [#122](https://github.com/ay23-byte/Ai-earn/pull/122) was open at tested head `64a97f81593a77ba8c783dca6e24f36946702c15`; configured CI, including Windows 3.11/3.13, had passed, but no human review decision was recorded. The then-local production gate reported `infra_provisioned=false`, `env_ready=false`, `live_blocked=true`; physical Windows/NVDA acceptance, independent pentest, real-user pilot, and human M11 sign-off remained outstanding. Do not treat that snapshot or previous Phase A–E automation as commercial launch authorization.

### Historical main status after PR #122 merge (superseded)

At that historical checkpoint, `main` was `9872a620d9498a261b797c1b2d732b0796fcb73b`; PR #122 was merged, and GitHub recorded no submitted PR reviews. Exact-SHA CI passed all six Python jobs and all three Cloud Staging workflow jobs. The Compose smoke/failover passed, but the deploy-hook job could exit successfully when `STAGING_DEPLOY_WEBHOOK` was unset, and its log was unavailable during that audit; **no remote staging deployment or sustained soak was verified**.

| Gate | Status at that historical checkpoint |
|---|---|
| Controlled staging | `ready_for_controlled_staging_soak: true` (readiness only); remote deployment/soak not verified |
| Public launch | `ready_for_public_launch: false` |
| Production infrastructure | `infra_provisioned: false`, `env_ready: false` |
| External pentest | Not performed (`external_pentest_completed: false`) |
| Human acceptance | Physical Windows/NVDA, browser accessibility, and operator recovery walkthrough incomplete; automated CI/axe checks do not close these gates |
| Real-user pilot | Incomplete |
| M11/live payments | M11 not signed; offline automated checklist 11/11 is not human approval; retain `live_blocked: true` |

The 2026-12-04 Phase A–E table below remains a dated snapshot. This current update is status evidence only—not commercial launch authorization or production certification. The Target 3 acceptance ledger is `docs/TARGET_3_PUBLIC_COMMERCIAL_LAUNCH.md`; it remains blocked pending independent security assessment, production infrastructure, human acceptance, approved payment configuration, and operational evidence.

---

## 1. Historical Phase Status Summary (2026-12-04 snapshot; retained)

| Phase | Scope | Automated / Code Status | External / Human Action Required |
|---|---|---|---|
| **Phase A — Complete Integration Testing** | End-to-end business workflows across Local HTTP (`EarnOSHTTPServer`) & Cloud FastAPI (`create_cloud_app`) + multi-tenant isolation | **PASS** (`tests/test_phase_a_complete_integration.py`, `test_pr120`, `test_pr121`, `test_pr7_dashboard_e2e`) | None for software E2E; re-run CI on candidate commit SHA |
| **Phase B — Real Infrastructure Acceptance** | Managed PostgreSQL 16 (`sslmode=verify-full`, `NOBYPASSRLS`, PITR `>= 30d`), private KMS S3, `CloudWorker`, staging/prod deployment & PITR drills | **PASS in CI/Staging** (`cloud_staging.yml`, `postgres-integration`, `cloud-api-integration`, `tools.production_deploy_gate`, `tools.launch_readiness`) | Provision real target cloud Postgres + KMS S3 + TLS proxy & run `ai_earn.cloud_api preflight --check-infra` (`infra_provisioned: true`) |
| **Phase C — Security Acceptance** | Trust Zones 0–4 fail-closed checks + external auditor handoff | **PASS automated (`12/12`)** (`tools.security_verification`) | Commission independent external penetration test per `docs/PENTEST_HANDOFF.md` (`external_pentest_completed: false`) |
| **Phase D — Windows Acceptance** | Windows NTFS ACLs, Python 3.11 & 3.13 Windows gates, live local app + browser/NVDA walkthrough | **PASS in Windows CI** (`Python 3.11 on windows-latest`, `tools/windows_phase3_gate.py`) | Execute `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md` on the physical ASUS Windows laptop |
| **Phase E — Commercial Readiness** | Onboarding, monitoring, support/escalation, and production cutover sign-off | **Documented & Automated Gates Ready** | Complete real-user pilot validation (`docs/PHASE_7_PILOT_PLAYBOOK.md`) & sign M11 (`docs/PRODUCTION_READINESS.md`) |

---

## 2. Phase B — Real Infrastructure Acceptance Verification Sequence

Once managed PostgreSQL 16+, KMS-encrypted S3, and TLS 1.2/1.3 ingress (`deploy/production/nginx-tls.conf.example`) are provisioned in the target cloud account, run:

```sh
# 1. Fail-closed config & live infrastructure connectivity probe (Postgres + S3)
python -m ai_earn.cloud_api preflight --check-infra

# 2. Idempotent current-schema (v38) + FORCE ROW LEVEL SECURITY migration (admin DSN)
python -m ai_earn.cloud_api migrate

# 3. Verify PITR archive_mode + full pg_dump/restore table/RLS parity (disposable DB)
AI_EARN_POSTGRES_ADMIN_DSN="$AI_EARN_POSTGRES_ADMIN_DSN" \
  python -m tools.postgres_backup_drill --full-restore-drill --require-archive-mode --json

# 4. Run full staging smoke + S3 versioning recovery against the deployed URL
python -m tools.staging_smoke --base-url https://<staging-or-prod-host> --origin https://<staging-or-prod-host>

# 5. Generate & verify release evidence bundle tied to green CI SHA
python -m tools.launch_readiness --check-env --verify-ci-sha <release_sha> --json
python -m tools.release_bundle --verify-ci-sha <release_sha> --output /tmp/release-evidence.json --json
python -m tools.release_bundle --verify /tmp/release-evidence.json --expected-sha <release_sha> --json
```

---

## 3. Phase E — Onboarding, Monitoring & Support Operations

### 3.1 Operator & Pilot User Onboarding
1. **Local Desktop Mode:** Follow `docs/USER_GUIDE.md` (`ai_earn auth register` -> `ai_earn tracker init` -> `ai_earn serve` -> `ai_earn onboarding`).
2. **Hosted Pilot Mode (`AI_EARN_PILOT_MODE=invite_only`):**
   - Generate cohort invite codes (`12..128` chars) in runtime secrets (`AI_EARN_PILOT_INVITE_CODES`) and set `AI_EARN_PILOT_MAX_USERS=25` for the selected DigitalOcean App Platform pilot target (AWS S3 artifact storage).
   - New users register on `/app.html` (`GET /api/v1/pilot/policy` automatically reveals the `invite_code` input) and complete the core workflow tracked in anonymized form via `GET /api/v1/ops/pilot` (`tools.pilot_status`).

### 3.2 Production Monitoring & SLO Targets
- **Probes:** `GET /healthz` (process liveness) and `GET /readyz` (`503` when PostgreSQL or S3 is unreachable).
- **Protected Telemetry (`Authorization: Bearer $AI_EARN_OPS_TOKEN`):**
  - `GET /api/v1/ops/metrics` & `GET /api/v1/ops/metrics.prom`
  - `GET /api/v1/ops/alerts` & `python -m tools.ops_status --json --check-alerts`
  - `GET /api/v1/ops/pilot?window_days=7` & `python -m tools.pilot_status --json`
- **Pilot SLOs:** `http_5xx_rate <= 0.01` (after at least 20 requests), `http_p95_ms < 1500`, `critical_alerts == 0`, `expired_leases == 0`.
- **Alert Webhook Safety:** `AI_EARN_ALERT_WEBHOOK_URL` enforces HTTPS and SSRF/no-redirect validation (`validate_alert_webhook_url`).

### 3.3 Support & Incident Escalation Matrix

| Severity | Trigger Condition | Immediate Action | Runbook Reference |
|---|---|---|---|
| **P1 (Critical)** | Auth/tenant isolation breach, unredacted secret exposure, DB corruption, `/readyz` down > 5m | Activate `POST /api/v1/ai/emergency/stop` / set `AI_EARN_PILOT_MODE=closed`; revoke compromised sessions (`revoke_all_sessions`); trigger rollback via `.github/workflows/cloud_production.yml` (`action: rollback`) | `docs/OPERATIONAL_RUNBOOKS.md` Runbooks 5, 11, 12; `docs/ROLLBACK.md` |
| **P2 (High)** | Elevated `5xx` rate (`> 1%`), worker lease expiration backlog, S3 upload/presign errors | Inspect `/api/v1/ops/alerts` & worker logs; verify PG/S3 connectivity (`cloud_api preflight --check-infra`); scale/restart worker container | Runbook 12, 13; `docs/BACKUP_AND_RECOVERY.md` |
| **P3 (Medium)** | Single-tenant onboarding/CSV reconciliation issue, Local Agent pairing/revocation question | Run `ai_earn doctor --json`; guide user through `POST /api/v1/auth/recover` or agent re-pairing (`ai_earn agent pair`) | `docs/USER_GUIDE.md`; Runbook 10 |
| **P4 (Low)** | UI copy/contrast feedback or non-blocking feature request | Log triage issue with reproduction steps (no PII/secrets) | `docs/KNOWN_LIMITATIONS.md` |

---

## 4. Formal Production Sign-Off Ledger

Release to public production and live payments (`live_blocked: false`) requires **all** rows below to be completed and signed:

| Gate | Verification Artifact | Owner | Status / Sign-Off |
|---|---|---|---|
| **Phase A** — Complete Business E2E Suite | `tests/test_phase_a_complete_integration.py`, `test_pr120`, `test_pr121` | Engineering | Automated PASS (`2026-12-04`) |
| **Phase B** — Target Cloud Infra Provisioned & PITR Verified | `cloud_api preflight --check-infra`, `postgres_backup_drill --full-restore-drill --require-archive-mode`, `staging_smoke` | Infrastructure / Ops | ☐ Pending real cloud env |
| **Phase C** — Independent External Pentest & Remediation | `docs/PENTEST_HANDOFF.md` written report (`Critical=0, High=0`) | Independent Security Auditor | ☐ NOT PERFORMED |
| **Phase D** — ASUS Laptop Windows Live App Acceptance | `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md` completed checklist + `tools.windows_phase3_gate` | Operator (Windows) | ☐ Pending physical laptop run |
| **Phase E** — Pilot Cohort Validation & Commercial Support | `docs/PHASE_7_PILOT_PLAYBOOK.md` exit criteria met (`critical_alerts == 0`) | Product / Support Lead | ☐ Pending pilot cohort |
| **M11** — Live Payments Enablement | All 11 items in `docs/PRODUCTION_READINESS.md` signed | Security + Payments + Ops + Final Approver | ☐ BLOCKED (`live_blocked: true`) |
