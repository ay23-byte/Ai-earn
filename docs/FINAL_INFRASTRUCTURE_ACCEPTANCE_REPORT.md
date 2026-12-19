# Final Infrastructure Acceptance Report

**Report date:** 2026-12-07 (UTC)
**Current PR/test candidate reviewed:** `64a97f81593a77ba8c783dca6e24f36946702c15`
**Code-fix commit:** `f6c48e5703607dec1a9c5374668bb738358b1553`
**Overall status at that candidate snapshot:** **BLOCKED — production infrastructure was not provisioned or verified.**

> **Historical evidence warning:** This report records a dated PR #122 candidate. It is not a current infrastructure or deployment report. The current worktree and local evidence are tracked in `TESTING.md` and `COMPLETION_LEDGER.md`; no production environment is evidenced here.

## Planning update — 2026-12-08

The selected target is DigitalOcean App Platform for application runtime, DigitalOcean for the application/database target, and AWS S3 for artifact storage, with a 25-account pilot cap. This selection does not change the report's blocked status: region, budget, managed database plan, AWS bucket, endpoints, runtime credentials, and cross-cloud tests remain unprovisioned or unverified. See `docs/TARGET_3_PUBLIC_COMMERCIAL_LAUNCH.md` for the acceptance ledger.

## Executed, read-only checks

On the current candidate, `python3 -m tools.production_deploy_gate --check-env --json` returned exit code 1 with:

- `infra_provisioned=false`, `env_ready=false`, `live_blocked=true`.
- Production artifacts/manifests present: 15 required artifacts; static manifest/workflow and secret-scan checks passed.
- Strict runtime environment check failed because no production environment or infrastructure was configured (`ok=false`, strict mode enabled).

`python3 -m ai_earn.cloud_api preflight --check-infra` returned exit code 2 with:

- Environment is `development`, not `production`.
- PostgreSQL backend/DSN and separate production role configuration are absent.
- S3 artifact backend and provisioned infrastructure are absent.
- TLS/host/pilot/live-payment configuration guards validated; `live_blocked=true`.

These are expected fail-closed results. The current PR CI includes a passing PostgreSQL 16/RLS integration job and staging Compose smoke/failover, but those disposable CI services do not prove a real production environment. No cloud account was accessed, infrastructure was purchased, production credentials were supplied, or service was mutated.

## Acceptance matrix

| Requirement | Status |
|---|---|
| Managed PostgreSQL 16+, verified TLS, runtime `NOSUPERUSER`/`NOBYPASSRLS` role separate from migration role | **NOT VERIFIED — no production DSN/roles.** |
| PITR retention >= 30 days and real full restore | **NOT VERIFIED — no managed database.** |
| Private versioned S3-compatible storage, KMS encryption, public access blocked, TLS | **NOT VERIFIED in a real account.** Repository policy/template checks are not cloud verification. |
| HTTPS reverse proxy, deployed health/readiness, monitoring/alerts | **NOT VERIFIED — no production endpoint.** |
| Real worker recovery and rollback against deployed services | **NOT VERIFIED.** |
| Production secrets injection and rotation | **NOT VERIFIED — no secrets configured or requested.** |

## Available deployment material and next action

Repository templates are under `deploy/production/`; the provider-neutral procedure is [`PRODUCTION_DEPLOYMENT.md`](PRODUCTION_DEPLOYMENT.md). Before provisioning, obtain explicit owner approval for provider, region, budget, retention, and access policy. Then provision a disposable/staging target first and run the commands in that guide, including `python -m ai_earn.cloud_api preflight --check-infra`, `python -m tools.production_deploy_gate --check-env --json`, the real PostgreSQL backup/restore drill, and HTTPS staging smoke.

No monthly cost is quoted because the exact DigitalOcean products, region, retention plan, and cross-cloud AWS S3 configuration are not selected and no reliable current quote was obtained. Do not set `infra_provisioned=true` without real evidence. Live payments remain blocked.
