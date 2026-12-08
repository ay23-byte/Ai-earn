# Production Environment Reference (no real secrets)

Production configuration is fail-closed: missing or insecure values fail validation in `ai_earn/production_config.py` (`validate_production` for local-first mode, `validate_cloud_production` for hybrid cloud mode) without echoing raw secrets or DSNs.

**Selected pilot profile:** DigitalOcean App Platform is the application-runtime target, DigitalOcean is the application/database provider target, AWS S3 is the artifact-storage target, and the cohort cap is 25 accounts. Razorpay is selected for future payment-provider evaluation only; it is not approved or enabled. No resources or credentials are provisioned. Region, budget, managed PostgreSQL capabilities, App Platform deployment topology, endpoints, and secure cross-cloud connectivity to AWS S3 still require validation; DigitalOcean Spaces is not selected. See `docs/PRODUCTION_DEPLOYMENT.md` before provisioning.

## 1. Local-First Mode Variables

| Variable | Purpose | Required |
|---|---|---|
| `AI_EARN_ENV` | `production` enables fail-closed checks | Yes |
| `AI_EARN_AUTH_DB` / `AI_EARN_STATE_DB` | Absolute SQLite paths in same private dir (`0700`/NTFS ACL) | Yes |
| `AI_EARN_BIND` | Local bind (`127.0.0.1` only; `0.0.0.0` rejected) | Optional (`127.0.0.1`) |
| `AI_EARN_LOG_LEVEL` | `INFO`, `WARNING`, or `ERROR` (`DEBUG` rejected) | Optional (`INFO`) |

## 2. Hybrid Cloud Production Mode Variables (`validate_cloud_production`)

| Variable | Purpose & Fail-Closed Policy | Required |
|---|---|---|
| `AI_EARN_ENV` | Must equal `production` | Yes |
| `AI_EARN_STORAGE_BACKEND` | Must equal `postgres` (SQLite disallowed in cloud production) | Yes |
| `AI_EARN_POSTGRES_DSN` | Managed PostgreSQL app-role DSN (`postgresql://ai_earn_app:...@host/db?sslmode=verify-full`); rejects staging passwords, superuser `postgres`, loopback hosts, and missing/disabled TLS | Yes |
| `AI_EARN_POSTGRES_ADMIN_DSN` | Distinct migration/admin DSN (never shared with runtime API/Worker) | Yes for `migrate` |
| `AI_EARN_POSTGRES_APP_ROLE` | Non-superuser `NOBYPASSRLS` runtime role name (`ai_earn_app`) | Optional (`ai_earn_app`) |
| `AI_EARN_ARTIFACT_BACKEND` | Must equal `s3` (local disk disallowed in cloud production) | Yes |
| `AI_EARN_S3_BUCKET` | Non-staging private S3 bucket name (`3..63` chars) | Yes |
| `AI_EARN_S3_REGION` | S3 bucket region | Yes |
| `AI_EARN_S3_SSE` | Must be `aws:kms` or `AES256` (`none` rejected in production) | Yes |
| `AI_EARN_S3_KMS_KEY_ID` | KMS key ARN or alias when `AI_EARN_S3_SSE=aws:kms` | Recommended |
| `AI_EARN_S3_ENDPOINT_URL` | Optional custom S3 endpoint; must use `https://` in production | Optional |
| `AI_EARN_ALLOWED_HOSTS` | Explicit comma-separated host allowlist (wildcards rejected) | Yes (Cloud API) |
| `AI_EARN_ALLOWED_ORIGINS` | Explicit `https://` origin allowlist (`http://` & `*` rejected) | Yes (Cloud API) |
| `AI_EARN_TRUST_PROXY_TLS` | Set to `1` behind TLS reverse proxy to enforce `X-Forwarded-Proto: https` | Yes (`1`) |
| `AI_EARN_ALLOW_INSECURE_HTTP_COOKIES` | Must NOT be `1` in production (`__Host-ai_earn_session` enforced) | Disallowed |
| `AI_EARN_LOCAL_AGENTS_ENABLED` | Set to `0` to globally disable outbound local-agent pairing/polling | Optional (`1`) |
| `AI_EARN_LIVE_PAYMENTS_ENABLED` | Must remain disabled (`live_blocked: true` until M11 sign-off) | Blocked |
| `AI_EARN_PILOT_MODE` | `invite_only` or `closed`; production rejects open registration (`off`) | Yes (Cloud API) |
| `AI_EARN_PILOT_INVITE_CODES` | Runtime-only invite codes (`12..128` chars each) | Required when mode is `invite_only` |
| `AI_EARN_PILOT_MAX_USERS` | Cohort account cap (`1..10000`), enforced atomically in the shared auth database | Required for `invite_only`; Compose defaults to selected cap `25` unless explicitly overridden |
| `AI_EARN_OPS_TOKEN` | Exclusive `32..128`-character Bearer token for `/api/v1/ops/*`; no session fallback in production | Yes (Cloud API) |
| `AI_EARN_ALERT_WEBHOOK_URL` | Optional `https://` alert webhook used by `tools.ops_status --dispatch-alerts` | Optional |
| `AI_EARN_GOOGLE_CLIENT_ID` / `AI_EARN_GITHUB_TOKEN` | Optional connector credentials via process env only | Optional |

The production Cloud API and full `preflight` require a bounded pilot mode and a dedicated ops token. The production migration and worker roles omit these API-only controls; they still validate their own production runtime requirements. Configuration preflight is not evidence that cloud infrastructure, a real-user cohort, or external providers have been exercised.
