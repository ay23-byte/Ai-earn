# Operational Runbooks — Ai-earn (Phase 16)

**Scope:** Local Windows-first deployment, owner-only SQLite. No network DB exposure. All commands require a real terminal; secrets are hidden input. The mixed local worktree is schema v39 (38 backups); fetched `origin/main` and PR #145's exact candidate are v38 (37 backups). Select the version from the checked-out code and use its dynamic `LATEST_SCHEMA_VERSION - 1` expectation; the local v39 backup checks are not exact-candidate CI.

---

## Runbook 1 — Health check (daily)

```sh
python -m ai_earn health --json --with-backups
python -m ai_earn doctor --json
python -m ai_earn status   # production_ready must be false
```

**Structured logs:** `AI_EARN_LOG_LEVEL=INFO` writes JSON lines to stderr (allowlisted events, redacted). For aggregation, tail stderr: `python -m ai_earn health 2> health.log`.

**Alert on:**
- `config: invalid_configuration` → fix `AI_EARN_*` vars (see Runbook 4).
- `auth/state: permission_error` → fix dir/file ACL (0700/0600 or Windows ACL).
- `backups: incomplete` → expect `LATEST_SCHEMA_VERSION - 1`: 38 after fresh v39 init (`before-v2.sqlite3` … `before-v39.sqlite3`) in the mixed local tree, or 37 on v38 candidate. Investigate missing `before-v*.sqlite3`.
- `ok:false` → follow `doctor --plan-init`.

Exit codes: `0` ok, `1` not ok, `2` config invalid.

---

## Runbook 2 — Backup (daily or before any mutation)

```sh
# POSIX
BACKUP_DIR="$(dirname $AI_EARN_STATE_DB)"
DST="$BACKUP_DIR/state.sqlite3.backup-$(date +%Y%m%d-%H%M%S)"
python -c "from pathlib import Path, os; from ai_earn.state_storage import StateStorage; s=StateStorage(Path(os.environ['AI_EARN_STATE_DB']), create=False); s.backup_to(Path('$DST'), confirmed=True)"
ls -lh "$DST"
python -m ai_earn health --json --with-backups  # verify count

# Windows PowerShell
$dst = Join-Path (Split-Path $env:AI_EARN_STATE_DB) "state.sqlite3.backup-$(Get-Date -Format yyyyMMdd-HHmmss)"
python -c "from pathlib import Path; import os; from ai_earn.state_storage import StateStorage; StateStorage(Path(os.environ['AI_EARN_STATE_DB']), create=False).backup_to(Path(r'$dst'), confirmed=True)"
```

Never `cp` or `overwrite`; destination must be **new**. Verify with `doctor` before relying on backup. Retention: 30 days (see `REBACKUP_DAYS`), keep `before-v*.sqlite3` forever.

---

## Runbook 3 — Restore (recovery)

See `docs/BACKUP_AND_RECOVERY.md` and `docs/ROLLBACK.md`. Summary:

1. Stop all processes holding DBs.
2. `health --json --with-backups` + `doctor --json` → record statuses.
3. Pick a verified migration backup (`before-v{LATEST_SCHEMA_VERSION}.sqlite3`, currently `before-v39.sqlite3` in the mixed local tree; v38 candidate uses `before-v38.sqlite3`) or daily `.backup-*`.
4. `StateStorage(src, create=False).backup_to(new_private_path, confirmed=True)` to a **new path**.
5. If SQLite CloudWorker is enabled, while all services remain stopped, copy its companion `AI_EARN_STATE_DB`-derived `.worker.sqlite3` file with `python -m tools.sqlite_worker_backup --state-db "$AI_EARN_STATE_DB" --destination <new-private-path> --confirm`; verify it with `--verify`. Restore state and worker copies from the same quiesced backup set.
6. Verify `health --json` and `doctor --json` using the restored main state. Worker DBs are not included in the main health backup count; the helper checks the worker file separately.
7. Swap env vars/paths, re-run health/doctor, and restart services only after all copies pass verification.

**Windows local first:** Use `Join-Path $HOME "AiEarn-Private\..."` and `create_private_directory` helper for new path (fixed NTFS drive, no reparse points).

Stale copy hazard: restored copy lacks later `operation_key`s → second lease possible. Do not auto-replay; use `state_recovery_comparison.compare_snapshot` for audit counts only.

---

## Runbook 4 — Configuration & secret rotation

**Env vars (process only, never `.env`):**

| Var | Allowed | Rotation |
|---|---|---|
| `AI_EARN_ENV` | `development`/`test`/`production` | Set at process start; `production` requires hardening review |
| `AI_EARN_LOG_LEVEL` | `DEBUG`/`INFO`/`WARNING`/`ERROR` | Production must not be `DEBUG` |
| `AI_EARN_AUTH_DB` | Absolute path in private dir | New private dir → new DB |
| `PAYMENT_WEBHOOK_SECRET` | 32..128 bytes, per provider/mode | Generate `secrets.token_urlsafe(32)`, validate via `secrets.validate_secret`, update provider config |

**Rotation:**

- Password: login → `R` → `YES` → new password (old code invalidated).
- Recovery code: `python -m ai_earn auth recover` consumes old, displays new once.
- Webhook secret: generate new, update `ProviderConfig`, keep old for 24h replay window if needed, then delete old.

**Secret scan before push:** `python -m tools.security_check` (checks `BEGIN PRIVATE KEY`, `sk-`, `.env` presence).

---

## Runbook 5 — Migration (upgrade)

See `docs/MIGRATION.md`. Short form:

```sh
python -m ai_earn health --json --with-backups  # must be ok
python -c "from pathlib import Path, os; from ai_earn.state_storage import StateStorage; StateStorage(Path(os.environ['AI_EARN_STATE_DB']), create=False).backup_to(Path(os.environ['AI_EARN_STATE_DB']+'-pre-mig'), confirmed=True)"
python -c "from pathlib import Path, os; from ai_earn.state_storage import StateStorage; StateStorage(Path(os.environ['AI_EARN_STATE_DB']), create=False).migrate_to_v28(Path(os.environ['AI_EARN_STATE_DB']).parent/'before-v28.sqlite3', confirmed=True)"
python -m ai_earn health --json --with-backups
python -m ai_earn doctor --json
```

If `migrate_to_vN` fails, it rolls back — restore from `before-vN.sqlite3` per Rollback runbook.

---

## Runbook 6 — Data export (privacy)

```sh
python -m ai_earn data export   # interactive: enter username, hidden password, confirm
# or API:
python -c "from pathlib import Path, os; from ai_earn.data_export import export_user_data; print(export_user_data(token, auth_db=Path(os.environ['AI_EARN_AUTH_DB']), state_db=Path(os.environ['AI_EARN_STATE_DB']), destination=Path(os.environ['AI_EARN_STATE_DB']).parent/'export.json'))"
```

Export is owner-scoped, redacted, 50 MB cap, written to same private dir `0o600`. Keep private; do not share.

---

## Runbook 7 — Account deletion (GDPR)

Two-phase, safeguards: password re-entry + phrase `DELETE <8>`.

```sh
python -m ai_earn data delete   # Step 1 prints backup_path + phrase, Step 2 asks password + phrase
```

Details: `ai_earn/account_deletion.py` `prepare_deletion_backup` → `confirm_deletion`. Deletes only **your** rows across 40+ tables, revokes sessions, removes account, preserves backup. Rate-limited. Verify post-condition: `health` → `auth: ok but account_count 0` and `state: ok`.

---

## Runbook 8 — Incident & error reporting

Structured logs (`ai_earn/structured_logging.py`) emit JSON to stderr; error reporting (`ai_earn/error_reporting.py`) returns `error_id` (8 hex) + `code` without secrets.

On error: note `error_id` from stderr/user message, run `doctor --json`, capture `health --json`, and create a ticket with **redacted** log lines only.

**Never paste** `AI_EARN_*_DB` values, passwords, tokens, or recovery codes.

---

## Windows local deployment (first)

See `docs/DEPLOYMENT.md` § Local Windows. Summary PowerShell:

```powershell
$private = Join-Path $HOME "AiEarn-Private"
python -c "from pathlib import Path; from ai_earn.windows_security import create_private_directory; create_private_directory(Path(r'$private'))"
$env:AI_EARN_AUTH_DB = Join-Path $private "auth.sqlite3"
$env:AI_EARN_STATE_DB = Join-Path $private "state.sqlite3"
python -m ai_earn auth register   # hidden password, save code outside private dir
python -m ai_earn tracker init    # type YES
python -m ai_earn tracker open    # use 1-4 etc
python -m ai_earn health --json --with-backups
python -m ai_earn doctor --json
python -m ai_earn dashboard snapshot # interactive, creates dashboard-snapshot-*.json beside state DB
python -m http.server 8000 --bind 127.0.0.1  # open http://127.0.0.1:8000/dashboard/app.html → Load snapshot
```

Must be on fixed NTFS drive with persistent ACLs, no reparse points, trusted ancestors.

---

## Production deployment (optional, not approved)

See `docs/DEPLOYMENT.md` § Production architecture. Key: **never expose SQLite over network** — local SQLite is single-user. Production would require Postgres-per-user or SQLite-vault with `127.0.0.1` app tier, `Secure; HttpOnly; SameSite` cookies, CSRF, DB-backed rate limit, `health --json` gate, and 11-item `PRODUCTION_READINESS.md` sign-off. `production_ready` stays `false` until reviews pass.

---

## Runbook 9 — Cloud Staging Stack (`docker-compose.staging.yml`, PR #107)

For disposable cloud staging verification (FastAPI Cloud API + Cloud Worker + PostgreSQL 16 + MinIO):

```sh
# 1. Start staging stack (Postgres 16, MinIO, migrator, non-root API & Worker)
docker compose -f docker-compose.staging.yml up -d --build

# 2. Verify probes
curl -fsS http://127.0.0.1:8000/healthz
curl -fsS http://127.0.0.1:8000/readyz

# 3. Run end-to-end staging smoke suite (CSRF, Origin/Host, worker -> MinIO presigned download, RLS isolation)
python -m tools.staging_smoke --base-url http://127.0.0.1:8000

# 4. Run PostgreSQL PITR readiness & disposable restore drill inside staging DB
docker compose -f docker-compose.staging.yml exec -T migrate \
  python -m tools.postgres_backup_drill --full-restore-drill --json

# 5. Tear down disposable staging volumes
docker compose -f docker-compose.staging.yml down -v
```

**Fail-closed invariants:**
- `/readyz` returns HTTP `503` whenever PostgreSQL or S3/MinIO is unreachable (never falls back to SQLite).
- `AI_EARN_ENV=production` requires `AI_EARN_ALLOWED_HOSTS`, HTTPS `AI_EARN_ALLOWED_ORIGINS`, and refuses `AI_EARN_ALLOW_INSECURE_HTTP_COOKIES=1`.
- `ProviderConfig(mode="live")` / `live_blocked: true` remains blocked until M11 sign-off.

---

## Runbook 10 — Optional Local Agent (`ai_earn agent`, PR #108)

The Optional Local Agent is strictly outbound-only (zero listening ports), stdlib-only on the workstation, and never required for cloud workflows to complete.

```sh
# 1. Create a 5-minute single-use pairing code from an authenticated Cloud Dashboard session:
#    POST /api/v1/agents/pairing-codes -> {"pairing_code": "aep_..."}

# 2. Pair on workstation (stores private 0600 JSON credentials, never touches SQLite DBs)
python -m ai_earn agent pair --server https://api.example.com --code aep_...

# 3. Run outbound-only polling loop scoped to explicit directories + loopback Ollama
python -m ai_earn agent run --allow-dir ~/work-notes --ollama-url http://127.0.0.1:11434

# 4. Revoke an agent token immediately from Cloud Dashboard (next heartbeat/poll returns 401):
#    POST /api/v1/agents/<agent_id>/revoke
```

**Rollback / Kill Switch:**
- Set `AI_EARN_LOCAL_AGENTS_ENABLED=0` on the Cloud API and stop local `python -m ai_earn agent run` processes. Cloud API (`/api/v1/agents/*`, `/api/v1/agent/*`) fails closed with HTTP `503` while all Cloud Worker and Workspace routes continue operating normally.

---

## Runbook 11 — Phase 5 Rehearsal, Worker Lease Recovery & S3 Version Restore (PR #109)

```sh
# 1. Run end-to-end staging business workflow + concurrency + Local Agent + S3 recovery rehearsal
python -m tools.phase5_rehearsal \
  --base-url http://127.0.0.1:8000 \
  --s3-endpoint-url http://127.0.0.1:9000 \
  --s3-bucket ai-earn-staging \
  --json

# 2. Run full PostgreSQL PITR readiness + pg_dump/psql disposable restore parity drill
docker compose -f docker-compose.staging.yml run --rm --no-deps \
  -e AI_EARN_POSTGRES_ADMIN_DSN="postgresql://postgres:staging_pg_admin_pw@postgres:5432/ai_earn_staging" \
  migrate python -m tools.postgres_backup_drill --full-restore-drill --require-archive-mode --json
```

**Worker crash & lease recovery:**
- `CloudWorker.claim_next_job()` (and PostgreSQL `SECURITY DEFINER` `ai_earn_claim_next_worker_job`) automatically re-queues expired `status='leased'` jobs (`lease_until <= now` with `attempts < max_attempts`) and fails exhausted leases (`attempts >= max_attempts`).
- Stale workers attempting to heartbeat or finish a job with an expired `lease_id` are rejected (`False`) via fenced `WHERE id=? AND owner_id=? AND lease_id=?`.
- For S3 accidental delete/overwrite recovery, verify `get_bucket_versioning` is `Enabled`, locate the clean `VersionId` via `list_object_versions`, and restore via `get_object(VersionId=...)` -> `put_object` with SHA-256 verification.

---

## Runbook 12 — Cloud Observability, Alerts, Cost Visibility & Incident Response (PR #112)

### 1. Telemetry & Endpoints
- **Structured JSON Logs (`stderr`):** `ai_earn/structured_logging.py` enforces an explicit `ALLOWED_EVENTS` allowlist (`http_request`, `http_error`, `worker_job_completed`, `worker_job_failed`, `worker_lease_recovered`, `alert_triggered`, etc.), attaches `X-Request-Id` correlation IDs across Cloud API responses, collapses dynamic path IDs (`:id`), and SHA-redacts secrets, tokens, cookies, DSNs, and raw database paths.
- **Readiness & Health:**
  - `GET /healthz` — process liveness probe.
  - `GET /readyz` — fail-closed PostgreSQL + Auth + S3 readiness probe returning `schema_version`, `db_latency_ms`, `storage_ok`, and `storage_latency_ms` (`503` if degraded).
- **Protected Ops Metrics & Alerts** (require Host allowlist + TLS; production requires the exclusive `Authorization: Bearer <AI_EARN_OPS_TOKEN>` token with length `32..128`. Session-cookie fallback is development-only; missing production configuration returns `503` and production validation blocks startup):
  - `GET /api/v1/ops/metrics` — full JSON snapshot (HTTP p50/p95/p99 latency & 4xx/5xx error rate, worker cycle & queue depth/age/expired-lease counts, DB/S3 health & latency, local cost/usage telemetry, active alerts).
  - `GET /api/v1/ops/metrics.prom` — Prometheus text exposition (`ai_earn_db_up`, `ai_earn_db_probe_latency_ms`, `ai_earn_storage_up`, `ai_earn_http_requests_total`, `ai_earn_http_errors_5xx_total`, `ai_earn_http_latency_ms_p95`, `ai_earn_worker_queue_depth`, `ai_earn_worker_expired_leases`, `ai_earn_estimated_cost_paise`, `ai_earn_alerts_active`).
  - `GET /api/v1/ops/alerts` — active threshold alerts and severity summary.

### 2. Operator CLI (`tools.ops_status`)
```sh
# Print one-line operational status
python -m tools.ops_status

# Full JSON operational + cost visibility snapshot
python -m tools.ops_status --json

# Prometheus text output or CI/cron alert check (exits 1 if any critical alert is active)
python -m tools.ops_status --prometheus
python -m tools.ops_status --check-alerts --dispatch-alerts
```

### 3. Alert Thresholds & Incident Response Matrix

| Alert ID | Severity | Default Threshold | Immediate Triage & Remediation |
|---|---|---|---|
| `db_unavailable` | `critical` (P1) | `health.db_ok == False` | Check managed PostgreSQL connectivity, TLS `sslmode=verify-full`, `ai_earn_app` role grants, and connection limits. Run `python -m ai_earn.cloud_api preflight --check-live`. |
| `storage_unavailable` | `critical` (P1) | `health.storage_ok == False` | Verify S3 bucket reachability, IAM role credentials, KMS key policy, and `AI_EARN_S3_*` env vars. |
| `http_5xx_rate_high` | `critical` (P1) | `> 1%` (`>= 20` reqs; pilot SLO) | Inspect redacted `http_error` logs by `request_id`; check recent deploy SHA, DB readiness, and roll back via `cloud_production.yml` (`action=rollback`) if persistent. |
| `http_p95_latency_high` | `warning` (P2) | `p95 >= 1500ms` (pilot target is below 1,500ms) | Compare `db_latency_ms` vs `storage_latency_ms` in `/readyz` and `/api/v1/ops/metrics` (`routes` breakdown) to isolate slow query vs S3 latency. |
| `worker_queue_backlog` / `worker_queue_stale` | `warning` (P2) | `> 100` queued or `> 300s` old | Verify `worker` container liveness (`docker compose ps`), check `worker_job_failed` logs, and scale worker replica or pause noisy schedule (`POST /api/v1/worker/schedules/{id}/pause`). |
| `worker_expired_leases_detected` / `worker_failed_jobs_high` | `warning` (P2) | `>= 1` expired / `>= 5` failed | Confirm automatic lease recovery in next `CloudWorker.claim_next_job()` cycle; inspect failed job `failure_class` (`transient` vs `permanent`). See Runbook 11. |

### 4. Cost & Usage Visibility
- `costs` telemetry in `/api/v1/ops/metrics` and `tools.ops_status --json` summarizes tracked runtime units (`worker_job_runs`, `s3_put_bytes`, `connector_calls`, `ai_tokens_*`) and database `ai_token_usage` totals (`cost_basis: "local_telemetry"`, `estimated_only: true`, `currency: "INR"`).
- Reconcile estimated telemetry against cloud provider billing consoles (managed PostgreSQL, S3 storage/KMS requests, and AI provider dashboards) weekly; never treat `local_telemetry` estimates as authoritative invoices.

---

## Runbook 13 — Controlled Pilot Guardrails & Launch Readiness Gates (PR #119–#121)

```sh
# Inspect anonymized pilot cohort telemetry & funnel conversion
python -m tools.pilot_status --json

# Run unified pre-launch gate + multi-tenant concurrency/worker SLO benchmark
python -m tools.launch_readiness --with-load-benchmark --json

# Build and verify signed-digest release evidence manifest
python -m tools.release_bundle --skip-load-benchmark --output /tmp/release-evidence.json --json
python -m tools.release_bundle --verify /tmp/release-evidence.json --json
```

- Production requires `AI_EARN_OPS_TOKEN` (`32..128` chars); `/api/v1/ops/{metrics,metrics.prom,alerts,pilot}` accept only `Authorization: Bearer <AI_EARN_OPS_TOKEN>`. A signed-in tenant session is never sufficient.
- Production API preflight rejects `AI_EARN_PILOT_MODE=off`; invite-only mode requires valid codes and `AI_EARN_PILOT_MAX_USERS`. The cap is enforced in a database transaction serialized across replicas (SQLite `BEGIN IMMEDIATE`, PostgreSQL transaction-scoped advisory lock). Public status remains non-secret at `GET /api/v1/pilot/policy`.
