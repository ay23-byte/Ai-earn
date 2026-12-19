# Production Deployment Foundation (Local-First & Hybrid Cloud)

> **Current checkout and evidence note:** The local SQLite state schema is v38, not v36 as stated in the historical deployment baseline below. Fetched `origin/main` is `17163c5a737122764967e16ffc7684bde0467fa7`; this checkout is dirty on `arena/47701250-ai-earn` at `7d1dd9893af782807f38ec9e86204f96a21e2419`. Current migration/backup counts and the separate SQLite worker companion procedure are in `STATE_MIGRATIONS.md`, `BACKUP_AND_RECOVERY.md`, and `OPERATIONAL_RUNBOOKS.md`. This document describes a deployment foundation and planning choices; no production infrastructure or remote deployment is evidenced here.

Ai-earn supports two strictly isolated deployment modes:
1. **Local-First Desktop Mode** (`python -m ai_earn serve`, `127.0.0.1` loopback-only, Python 3.11+ stdlib only, private SQLite auth + state schema v38). Never expose SQLite or `dashboard/` over `0.0.0.0`. The controlled distribution workflow is manual-only and does not provision hosting.
2. **Hybrid Cloud Production Foundation** (`deploy/production/docker-compose.prod.yml`, external Managed PostgreSQL with `sslmode=verify-full` + `FORCE ROW LEVEL SECURITY` + PITR, Private KMS/SSE-encrypted versioned S3, TLS 1.2/1.3 reverse proxy `nginx-tls.conf.example`, and manual staging-to-prod promotion `.github/workflows/cloud_production.yml`).

> **Truthful Infrastructure Status:** This repository provides the validated production deployment foundation, fail-closed config guards, policies, and promotion/rollback automation. It does **not** pretend unprovisioned external cloud infrastructure is live (`infra_provisioned: false` until operator credentials/endpoints are provisioned), and **live payments remain blocked (`live_blocked: true`)** pending M11 sign-off.

### Selected pilot destination — DigitalOcean + AWS S3

DigitalOcean App Platform is the selected application-runtime target, DigitalOcean is the application/database provider target, AWS S3 is selected for artifact storage, and the initial cohort cap is **25 accounts** (`AI_EARN_PILOT_MAX_USERS=25`). The region, budget, managed PostgreSQL plan, and production endpoints remain undecided. This is a planning decision only: no DigitalOcean or AWS resources, endpoints, or credentials have been provisioned or tested. DigitalOcean Spaces is not the selected artifact store. Compatibility of App Platform with the current Compose-based preflight/migration/API/worker deployment topology is not verified and must be validated before choosing a deployment mechanism.

The current artifact-store security checks and policy template are AWS-S3-specific (Public Access Block, versioning/encryption, AWS bucket-policy APIs, AWS ARNs, `aws:SecureTransport`, and KMS). Before provisioning, verify that the selected DigitalOcean PostgreSQL plan meets the production requirements in this document (including PostgreSQL version, TLS, PITR retention, and runtime-role isolation), and verify secure cross-cloud connectivity from DigitalOcean to AWS S3. Keep AWS credentials/role material in a runtime secret or identity mechanism with least-privilege access; do not commit credentials or weaken the existing S3 controls.

---

## 1. Local-First Operator Steps

1. Python 3.11+; clone at the release commit; `pip install -r requirements-dev.txt` only for CI/dev gates (local runtime is stdlib-only).
2. Create a private data directory (POSIX `0700` / Windows ACL helper `ai_earn.windows_security.create_private_directory`).
3. Set local env per `docs/PRODUCTION_ENVIRONMENT.md`; run migrations (`before-v*.sqlite3` checked backup is taken automatically).
4. Run `python -m unittest discover -s tests`, `python -m tools.security_check`, and `python -m ai_earn health --json --with-backups`.
5. Schedule checked backups per `docs/BACKUP_AND_RECOVERY.md` and `docs/BACKUP_RECOVERY_RELEASE_VALIDATION.md`.

---

## 2. Cloud Production Deployment Steps (PR #111 Foundation)

1. **Provision Managed Infrastructure:**
   - Managed PostgreSQL 16+ with continuous WAL archiving / PITR (`>= 30 days`), TLS enforced (`sslmode=verify-full`), non-superuser runtime role `ai_earn_app` (`NOSUPERUSER NOBYPASSRLS`), and distinct owner/migration role for `AI_EARN_POSTGRES_ADMIN_DSN`.
   - Private S3 bucket with all 4 `PublicAccessBlock` flags enabled, bucket versioning `Enabled`, default `aws:kms` (or `AES256`) encryption, and bucket policy matching `deploy/production/s3-private-policy.json.template` (`build_private_s3_bucket_policy`).
   - TLS 1.2/1.3 reverse proxy / load balancer (`deploy/production/nginx-tls.conf.example`) terminating HTTPS and forwarding `Host` and `X-Forwarded-Proto: https` to `127.0.0.1:8000`.
2. **Validate Production Environment & Infrastructure (Fail-Closed):**
   ```sh
   python -m ai_earn.cloud_api preflight --check-infra
   python -m tools.production_deploy_gate --check-env --verify-ci-sha <release_sha> --json
   ```
3. **Run Idempotent Managed PostgreSQL Migration & Verify Role Isolation:**
   ```sh
   python -m ai_earn.cloud_api migrate
   AI_EARN_POSTGRES_ADMIN_DSN="$AI_EARN_POSTGRES_ADMIN_DSN" \
     python -m tools.postgres_backup_drill --require-archive-mode --json
   ```
4. **Promote Immutable Non-Root Image (`UID/GID 10001`):**
   - Trigger `.github/workflows/cloud_production.yml` (`workflow_dispatch`, `action: deploy`, `confirm_staging_passed: true`) with the exact staging-verified `release_sha`.
   - Or run `docker compose -f deploy/production/docker-compose.prod.yml up -d` with pinned `AI_EARN_IMAGE` digest.
5. **Rollback:**
   - Re-run `.github/workflows/cloud_production.yml` with `action: rollback` and the prior known-good `release_sha` (see `docs/ROLLBACK.md`).

---

## Historical environment verification — post-merge main PR #122 (superseded)

At the historical `9872a620d9498a261b797c1b2d732b0796fcb73b` checkpoint, `python -m tools.production_deploy_gate --check-env --json` returned nonzero with `infra_provisioned=false`, `env_ready=false`, and `live_blocked=true`. `python -m ai_earn.cloud_api preflight --check-infra` fails closed: the environment is development, no PostgreSQL DSN/production role is configured, the S3 artifact backend is not configured, and production infrastructure is not provisioned. Exact-SHA GitHub [Cloud Staging run #47979928135](https://github.com/ay23-byte/Ai-earn/actions/runs/47979928135) passed its Docker audit and Compose smoke/failover checks, but the deploy-hook job can exit successfully when `STAGING_DEPLOY_WEBHOOK` is unset; its log was unavailable in this audit. No remote staging deployment, sustained soak, or production service is verified. No cloud account or production credentials were accessed. Provisioning and a real restore drill remain pending explicit owner approval and actual infrastructure.
