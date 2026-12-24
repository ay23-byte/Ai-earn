# Commercial Readiness, Operations & Production Sign-Off (Phases A–E)

**Date:** 2026-12-04  
**Baseline:** `main` post-PR #120 (`082d34381aece63ca85497070c4eebfb25a37759`) + branch `arena/ae75ae92-ai-earn`  
**Schema:** `v33` (`LATEST_SCHEMA_VERSION = 33`, `82` tables, `76` PostgreSQL `FORCE ROW LEVEL SECURITY` tenant tables)

> **Historical baseline warning:** The PR #120 / schema-v33 / PR #122 status below is a dated snapshot, not the current branch or release posture. Fetched `origin/main` has since advanced; consult the current Feature 012 checkpoint and evidence in [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md), [`FEATURE_012_CONSENT_ACCEPTANCE_REPORT.md`](FEATURE_012_CONSENT_ACCEPTANCE_REPORT.md), and [`FEATURE_012_SECURITY_LIVE_READINESS.md`](FEATURE_012_SECURITY_LIVE_READINESS.md). No local gate or historical CI authorizes launch or live payments.

### Current Feature 012 readiness (supersedes older Feature 012 references below)

**Not ready for production or public launch. No live-provider acceptance has occurred, and nothing here authorizes a launch.** `main` is `57a5850b51fb10fe7b01a3f40ea24de28a5ca6a0`, the merge of PR #161. The code evidence below was taken at `184ec0747780cfc9a6d1caef4f54b863d0a07d74` (PR #158), except for the security corrections. CI evidence and the code audit are in [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md). Merged code and CI cannot close any gate in the register below.

### Security correction: Ollama models that were not local (2026-12-24)

The dashboard writing assistant could send text to ollama.com through a cloud model, although it promised a model on this computer. The server now refuses such a model before sending any text, on every path that uses Ollama. PR #160 merged this change. No real Ollama has been contacted, so the alias check is `IMPLEMENTED_NOT_END_TO_END_VERIFIED`. Details and limits are in the [ledger](COMPLETION_LEDGER.md).

A second gap was found after that merge. With two signed-in owners active at the same moment, one owner's text could go to the other owner's configured provider. PR #161 keeps each request's provider separate.

A third gap is fixed in PR #162, a candidate until it is merged. A model replaced just after the check could still send one text to ollama.com. The app now requires Ollama's cloud features to be off, and marks each request so that Ollama itself refuses to forward it. Ollama 0.18.0 or later with `OLLAMA_NO_CLOUD=1` is now required. This relies on a genuine Ollama service and has been tested only with a stand-in.

This closes no blocker below. It must be inside the scope of the external penetration test (blocker 7).

### Production blocker register (2026-12-24)

All ten are open. "CI" means the post-merge runs on `184ec07`. "Owner" is the person who must approve.

| # | Blocker | Status | Evidence available | Evidence missing | Exact next action | Needs |
|---|---|---|---|---|---|---|
| 1 | First real-provider Product Factory acceptance | `BLOCKED` on owner authorization. The command is `IMPLEMENTED_NOT_END_TO_END_VERIFIED` | Offline tests, real Chromium with a fixture provider, and a rehearsal up to the authorization prompt | A `passed` report from a real model, and the owner's review of it | Follow the [owner procedure](FEATURE_012_LIVE_ACCEPTANCE_READINESS.md#owner-procedure), starting with blocker 2 | Owner approval; a local model, or a paid API key |
| 2 | Linux host with unprivileged user namespaces | `MANUAL` | The command builds a test project first and refuses an unsuitable host. GitHub's Linux runners are refused | A named owner machine that passes the check | Choose the machine and run `unshare -Urn true` on it. The command's own check still decides | Owner's machine |
| 3 | Provider identity and evidence integrity | `PARTIALLY_IMPLEMENTED` | Request, response and artifact hashes, and call lineage. Ollama must report cloud features off, and each request is marked local-only | Proof of which model answered, and evidence the machine's operator cannot alter | Accept both limits in writing for the first run. Decide before a pilot whether outside parties need stronger proof | Owner decision |
| 4 | Durable production evidence storage | `PARTIALLY_IMPLEMENTED` | Reports survive a restart in local SQLite and private files. CI tests artifact storage against MinIO | The command has no PostgreSQL or S3 mode and refuses production. No retention period or off-machine copy is defined | Export the first report with `live-report --export` and keep a copy off the machine. Then specify production storage | Owner decision; cloud account later |
| 5 | Production infrastructure and deployment | `BLOCKED` | Images, manifests and gates exist. The CI Compose smoke test passed. `tools.production_deploy_gate` reports `infra_provisioned: false` and `env_ready: false` | Any provisioned environment. The production workflow has never run, and GitHub records no deployment | Choose region, budget and plans, then provision and run `preflight --check-infra` | Owner approval, spending, cloud credentials |
| 6 | Backup and restore acceptance | `IMPLEMENTED_NOT_END_TO_END_VERIFIED` | CI passed a full dump and restore with archive mode on a disposable PostgreSQL. SQLite recovery tests pass | A restore of the real target, point-in-time recovery, S3 version recovery, and measured recovery time and data loss | Rehearse a restore of the owner's local databases into a new path. Repeat on the target after blocker 5 | Owner; cloud credentials for the target |
| 7 | External penetration test | `BLOCKED` | Automated checks 12/12, which are not a penetration test. Scope is drafted, without the Ollama rule, in [`PENTEST_HANDOFF.md`](PENTEST_HANDOFF.md) | An independent report, fixes and a retest | Freeze a release commit, update the handoff, and engage an auditor | Owner approval, budget, external auditor |
| 8 | Accessibility and cross-device acceptance | `MANUAL` | Automated axe audit in CI, and Chromium checks at desktop, tablet and phone widths | Screen reader, contrast, keyboard, physical Windows and real phone results | Complete [`LOCAL_OPERATOR_ACCEPTANCE_DRILL.md`](LOCAL_OPERATOR_ACCEPTANCE_DRILL.md) with NVDA and sign it | Owner's devices and a human tester |
| 9 | Real-user pilot | `BLOCKED` by 5, 6, 7 and 8 | Invite-only, capacity and closed modes are tested in CI | Any real user, feedback or measured service level | Do not invite anyone yet. Prepare consent and support contacts from [`PHASE_7_PILOT_PLAYBOOK.md`](PHASE_7_PILOT_PLAYBOOK.md) | Owner approval, hosted target, consenting users |
| 10 | Live payment and settlement | `SIMULATED`; live mode is `BLOCKED` in code | Sandbox payments, webhooks and reconciliation with synthetic data. `live_blocked: true` | Merchant verification, a real transaction and settlement, and the four M11 signatures | Keep live mode blocked. Start merchant verification only after 5 and 7 | Owner approval, payment provider account, M11 sign-off |

There is no evidence of customers, revenue or usage.

### Earlier Feature 012 readiness checkpoints (superseded)

Checkpoint after PR #156 merged: **No live-provider acceptance has occurred, and nothing here authorizes a launch.** PR #156 is merged at `3d559b4e16fbc69ba678809a5bbf10ac11bcbce0`. The owner-operated acceptance command is implemented but has only run against a loopback stand-in. See [`FEATURE_012_LIVE_ACCEPTANCE_READINESS.md`](FEATURE_012_LIVE_ACCEPTANCE_READINESS.md). The cloud infrastructure, external pentest, physical Windows, pilot and M11 payment gates below are all still open.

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

# 2. Idempotent current-schema (v41 at 184ec07) + FORCE ROW LEVEL SECURITY migration (admin DSN)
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
