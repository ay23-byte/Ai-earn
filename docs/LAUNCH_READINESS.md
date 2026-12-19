# Launch Readiness & Controlled Rollout Guide (PR #114)

> **Current-checkout reconciliation:** The PR #122/main CI and staging evidence below is a historical snapshot, not current checkout or deployment validation. Fetched `origin/main` is `17163c5a737122764967e16ffc7684bde0467fa7` (schema v38); the local `arena/47701250-ai-earn` worktree is dirty at `7d1dd9893af782807f38ec9e86204f96a21e2419`. See [`TESTING.md`](TESTING.md) and [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md) for bounded local evidence and blockers. No remote deployment, public launch, or external acceptance is established here.

This document defines the unified automated verification gate and remaining human/external prerequisites for moving Ai-earn from **staging soak** to **controlled beta** and **public launch**.

> **Truthful Gate Posture:** Automated technical gates verify code, schema parity, security controls, observability, and local/staging concurrency resilience. **Public launch (`ready_for_public_launch`) and live payments (`live_blocked: true`) remain blocked** until external infrastructure provisioning, independent penetration testing, human browser accessibility walkthrough, and M11 sign-off are completed.
>
> **Historical main verification (post-PR #122 snapshot):** PR #122 was merged at `9872a620d9498a261b797c1b2d732b0796fcb73b`. Exact-SHA Python CI passed six jobs and Cloud Staging CI passed three; the Compose smoke/failover passed. The main-only deploy-hook job could succeed when `STAGING_DEPLOY_WEBHOOK` was unset, and its log was unavailable during that audit, so no remote staging deployment or sustained soak was verified. The then-local readiness gate reported `ready_for_controlled_staging_soak: true` and `ready_for_public_launch: false`; the load benchmark was skipped. Production infrastructure was unprovisioned, the external pentest was not performed, human Windows/NVDA/accessibility walkthrough was incomplete, the real-user pilot was incomplete, and M11 was unsigned. Public launch also requires documented acceptance, approved payment configuration, and verified operational readiness (`docs/TARGET_3_PUBLIC_COMMERCIAL_LAUNCH.md`). Keep `live_blocked: true`; see `docs/CURRENT_RELEASE_CHECKPOINT.md` for the status boundary.

---

## 1. Unified Pre-Launch Verification (`tools.launch_readiness`)

Run on any candidate release SHA before promoting staging to production:

```sh
# 1. Full unified launch readiness gate (includes Phase 5, Production Foundation,
#    Trust Zone 0-4 security verification, and concurrent load benchmark)
python -m tools.launch_readiness --json

# 2. Verify live production environment variables + GitHub Actions CI parity
python -m tools.launch_readiness --check-env --verify-ci-sha <release_sha> --json

# 3. Generate & verify a tamper-evident release evidence manifest (PR #115)
python -m tools.release_bundle --skip-load-benchmark --verify-ci-sha <release_sha> --output /tmp/release-evidence.json --json
python -m tools.release_bundle --verify /tmp/release-evidence.json --expected-sha <release_sha> --json

# 4. Inspect operational telemetry, queue metrics, costs, and alerts
python -m tools.ops_status --json --check-alerts
```

The machine-readable public-launch blockers are listed in `public_launch_blockers` by `tools.launch_readiness` and copied into release bundles. Complete the owner evidence ledger in `docs/TARGET_3_PUBLIC_COMMERCIAL_LAUNCH.md`; a green automated/staging gate is not public-launch approval.

### Automated Gates Included
| Gate | Module / Tool | What It Verifies |
|---|---|---|
| **Phase 5 Release Gate** | `tools/phase5_release_gate.py` | Current schema v38 parity: 4 auth tables, 88 state tables, 86 tenant/RLS tables; secret scan, workflow gates, `live_blocked: true` |
| **Production Deploy Foundation** | `tools/production_deploy_gate.py` | `deploy/production/*` manifests, `cloud_production.yml`, S3 KMS/policy, PG TLS/role separation |
| **Trust Zone 0–4 Security** | `tools/security_verification.py` | Security headers/CSP, Host/Origin/`__Host-` cookie guards, S3 key/TTL bounds, SSRF, prompt/log redaction, `live_blocked: true` |
| **Load & Observability SLO** | `tools/launch_readiness.py:run_load_benchmark` | Multi-tenant concurrency, parallel `CloudWorker` exactly-once execution, `ObservabilityCollector` `p95` latency & zero critical alerts |

---

## 2. Rollout Stages & Exit Criteria

1. **Stage A — Controlled Staging Soak (`ready_for_controlled_staging_soak: true`)**
   - Automated `tools.launch_readiness --json` exits `0` (`ok: true`).
   - `.github/workflows/cloud_staging.yml` passes: non-root container (`UID 10001`), `pip-audit --strict`, `tools.phase5_rehearsal`, PostgreSQL PITR `--full-restore-drill --require-archive-mode`, and `/readyz` `503` failover probe.
2. **Stage B — Infrastructure & External Security Pre-Cutover**
   - Managed PostgreSQL 16+ (PITR `>= 30 days`, `sslmode=verify-full`, `ai_earn_app` `NOBYPASSRLS`) and private KMS-encrypted versioned S3 provisioned per `docs/PRODUCTION_DEPLOYMENT.md` (`infra_provisioned: true`).
   - Independent external penetration test completed against staging per `docs/PENTEST_HANDOFF.md` with all critical/high findings resolved.
   - Human browser contrast + keyboard + screen-reader walkthrough completed per `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md`.
3. **Stage C — Controlled Production Cutover (Sandbox Payments Only)**
   - Trigger `.github/workflows/cloud_production.yml` (`action: deploy`, `confirm_staging_passed: true`) on the verified `release_sha`.
   - Monitor `/api/v1/ops/metrics`, `/api/v1/ops/alerts`, and `tools.ops_status --check-alerts` per `docs/OPERATIONAL_RUNBOOKS.md` Runbook 12.
   - Keep `AI_EARN_LIVE_PAYMENTS_ENABLED` disabled (`live_blocked: true`) until Stage D.
4. **Stage D — Live Payments (`M11`, Separate Explicit Approval)**
   - Complete all 11 items and human signatures in `docs/PRODUCTION_READINESS.md` before any code change enabling `ProviderConfig(mode="live")`.

---

## 3. Rollback Trigger Matrix

- **Pilot SLO breach (`5xx > 1%` after at least 20 requests or p95 `>= 1,500ms`), `/readyz` `503`, or critical alert after deploy:** Trigger `.github/workflows/cloud_production.yml` (`action: rollback`) with the prior verified `release_sha` (see `docs/ROLLBACK.md`).
- **Database corruption or accidental deletion:** Restore via Managed PostgreSQL PITR to a new cluster instance and S3 `VersionId` recovery (never overwrite in-place; see `docs/ROLLBACK.md` & `docs/OPERATIONAL_RUNBOOKS.md` Runbook 11).
