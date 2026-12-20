# Backup and Recovery — Ai-earn (schema v39; single-store scope and operational limits)

> **2026-12-19 status addendum:** Current `main` is `fd7397acad320b0fbe870590706de9e3fb5954f0`. The merged product-build path now persists a prepared artifact-effect receipt before storage, verifies an existing write-once artifact by SHA-256 on retry, records acceptance, and fences worker completion. This is runtime recovery for the specific Product Factory artifact effect, not a backup/restore protocol and not a guarantee for arbitrary external effects. SQLite/fake-S3 crash/reclaim tests passed locally; PostgreSQL CI covers queue contention/reclaim and RLS; disposable staging uses MinIO. No coordinated auth/state/worker/artifact/workspace recovery, live AWS S3 contract, or real-data restore is established. See the current P1.2 reconciliation in [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md).

> **Historical repository-status correction — session date 2026-12-11; raw GitHub metadata 2026-12-18:** PR #146 merged the schema-v39 and SQLite worker-companion backup scope; remote `main` was then `01d679e27ea3b7ca13f952780785f7d46ee32045`. The v38 reference below is the pre-merge checkpoint and remains true only for PR #145's earlier candidate. The worker companion-file copy is separate from auth/state/artifact/workspace stores; no coordinated multi-store backup or real-data restore drill is established. Post-merge disposable Cloud Staging restore checks passed, but they are not an operational restore or proof of deployment. Raw merge timestamps conflict with the supplied session date; see [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md).

**Historical pre-PR-146 status snapshot:** Experimental, local SQLite + Cloud PostgreSQL/S3 recovery. No auto-repair. **Do not delete or overwrite files blindly.** M15 introduced the local health/restore checks; Phase 5 added `tools/postgres_backup_drill.py` and S3 versioning recovery. At that checkpoint, the mixed local worktree's SQLite state guidance was v39 while fetched `origin/main` and Feature 006 PR #145's exact candidate were v38. The local tests did not attest PR #145 or a live managed-service recovery. Local worker and development-engine companion stores require separate handling below.

## What is backed up

- **Auth DB:** `AI_EARN_AUTH_DB` (`auth.sqlite3`) – single account expected; `recovery_hash` rotation on `replace_recovery_code`/`recover`.
- **State DB:** `AI_EARN_STATE_DB` (`state.sqlite3`, v1→v39 in the mixed local worktree) plus 38 `before-v*.sqlite3` backups (`before-v2.sqlite3` … `before-v39.sqlite3`) created by `tracker init`/`migrate_to_v*`. The v35 AI execution ledger, v36 distribution/deployment records, v37 fit-acknowledgment event, v38 generation/attempt ledgers, and v39 product lifecycle snapshot/event ledgers are in this database. At the pre-merge checkpoint, PR #145's exact Feature 006 candidate and fetched main were v38, with 37 backups; PR #146 later merged v39, so v39 is now on remote main. Do not confuse the historical #145 candidate with current main.
- **SQLite CloudWorker companion DB:** When `CloudWorker` is backed by SQLite, it stores `agent_schedules` and `worker_jobs` in `AI_EARN_STATE_DB` with the suffix `.worker.sqlite3` (for example, `state.sqlite3` → `state.worker.sqlite3`). This database is not part of the main state migration-backup count or main StateStorage backup. `tools/sqlite_worker_backup.py` provides a verified, owner-private copy/restore-to-new-path operation. It is separate from and not atomically coordinated with the state DB, auth DB, or artifact store.
- **Development engine:** When AI Development tools are enabled, `AI_EARN_DEV_STATE_DB` and `AI_EARN_DEV_WORKSPACE_ROOT` contain separate project/job metadata and workspace files. They are not included in the main StateStorage backup, export, or account-deletion flow. Back up and protect them separately; there is not yet a coordinated restore/deletion drill for these paths.
- **Snapshots:** `dashboard-snapshot-*.json` beside state DB (counts only, no titles/tokens; 1 MB cap; never overwrite).

## How backups are made (current code)

- `StateStorage.backup_to(destination, confirmed=True)`:
  1. Validates source (`validate_schema` + `check_integrity` → `quick_check`, `foreign_key_check`, creation-event, terminal-transition, multi-step replay, queue consistency, etc.), holds write lock.
  2. `create_exclusive` on destination (fails if exists, checks parent privacy, excludes sidecars).
  3. `source.backup(destination)` (SQLite online backup), verifies destination.
  4. Leaves partial file on failure for inspection; never replaces.
- **Migrations:** `migrate_to_vN` does `backup_to` **while holding write lock**, then DDL, then verification, all in one `transaction`. New files start at v1.
- **Health backup check:** `python -m ai_earn health --json --with-backups` reports `backups: {count, expected:38, status:ok|incomplete}` for a fresh v39 database when state is `ok`; otherwise `not_checked`. The expected count is derived from `LATEST_SCHEMA_VERSION - 1`, not a hard-coded release number. This check covers only the main state migration chain, not the worker companion DB or artifact/workspace files.
- **SQLite worker copy:** stop the API and worker before taking a coordinated local backup. Then copy/verify the worker DB to a new private path:
  ```sh
  python -m tools.sqlite_worker_backup --state-db "$AI_EARN_STATE_DB" \
    --destination "$AI_EARN_STATE_DB.worker-backup.sqlite3" --confirm
  python -m tools.sqlite_worker_backup --verify "$AI_EARN_STATE_DB.worker-backup.sqlite3"
  ```
  For a restore drill, use `--source <verified-worker-copy> --destination <new-private-path> --confirm`; never restore over an existing worker DB. Restore the main state, worker DB, auth DB, and artifact set from the same quiesced backup window before restarting services. The tool verifies SQLite `quick_check`, foreign keys, required worker tables/columns, row counts, and SHA-256 for that file only; it does not prove consistency with other stores. PostgreSQL worker tables use the PostgreSQL PITR/restore drill instead.

## How restores work (manual, human-approved)

- Restore = `backup_to` from trusted backup **to a new private path**, then swap via env var after `health` + `doctor` are `ok`. Never overwrite live file.
- Stale restore hazard: old copy lacks later `operation_key`s, can create second lease on same key (rehearsal `test_phase3_recovery_rehearsal` + `test_frontend_spa`/`test_health` document the hazard). `compare_snapshot`/`compare_records` return aggregate counts only, not proof of freshness.
- **P0-4 mitigation:** After any `backup_to` restore to a new private path, run `doctor --check-stale` (or `health --json` with `AI_EARN_AUTH_BACKUP` set) — it compares `auth_audit` timestamps read-only. If `stale`, first login with old password succeeds (hazard), but `health`/`doctor` warn `stale` with `requires_rotation:true` and `delta_seconds`. Mitigate by revoking sessions on the restored copy and rotating recovery code:
  ```python
  from pathlib import Path
  from ai_earn.backup import detect_stale_auth_backup, handle_stale_restore, revoke_all_sessions
  detect_stale_auth_backup(Path("/private/auth.sqlite3"), Path("/backup/auth.backup.sqlite3"))
  # if stale:
  handle_stale_restore(Path("/private/auth.sqlite3"), Path("/backup/auth.backup.sqlite3"), Path("/private/restored.sqlite3"), confirmed=True)
  # or directly:
  revoke_all_sessions(Path("/private/restored.sqlite3"), confirmed=True)
  # then login and: AuthService(...).replace_recovery_code(token, confirmed=True)
  ```
  Never use stale copy without this step; old recovery codes/sessions revive silently.

## Doctor & health diagnostics

- `python -m ai_earn doctor` – read-only, `permission_error` for unsafe parent, `missing` for absent file, `empty_file`, `not_a_database`, `unsupported_schema`/`incompatible_schema` (bad `state_migrations` history), `ok`.
- `python -m ai_earn doctor --plan-init` – human recovery steps (inspect, restore, or new private dir + `tracker init` with YES).
- `python -m ai_earn doctor --json` / `python -m ai_earn health --json` / `python -m ai_earn health --json --with-backups` — machine-readable; `health` adds `ok` + `backups` + `stale` + `production_ready:bool` (=ok when 11 checks PASS offline, live still blocked).
- `python -m ai_earn doctor --check-stale` / `python -m ai_earn doctor --check-stale --json` / `AI_EARN_AUTH_BACKUP=/path/to/backup.sqlite3 python -m ai_earn health --json` — read-only stale check comparing `auth_audit MAX(occurred_at)` between primary `AI_EARN_AUTH_DB` and backup `AI_EARN_AUTH_BACKUP` (also `AI_EARN_STATE_BACKUP` for state). Returns `stale` when backup older (requires `replace_recovery_code` + session revocation), `ok` when current, `not_checked` when no backup path.
- JSON never contains passwords, tokens, or recovery codes.

## Recovery drills (disposable)

- Temp DBs + `os._exit` before/after commit are covered by `test_state_crash_recovery`, `test_task_queue`, `test_task_workflows`, `test_durable_sandbox_payments`, and `test_health`, plus divergent `compare_snapshot` tests. The dedicated SQLite worker-store copy/restore behavior is covered by `tests/test_sqlite_worker_backup.py`.
- **Manual coordinated local copy drill:** stop every API/worker process first. Use a private disposable directory and SQLite's online-backup APIs for live DB files; copy the migration chain only after quiescing the application. This example deliberately verifies a copy and does not replace live data:
  ```sh
  tmp=$(mktemp -d) && chmod 700 "$tmp"
  AI_EARN_DRILL_DIR="$tmp" python -c "import os; from pathlib import Path; from ai_earn.state_storage import StateStorage; StateStorage(Path(os.environ['AI_EARN_STATE_DB']), create=False).backup_to(Path(os.environ['AI_EARN_DRILL_DIR'])/'state.sqlite3', confirmed=True)"
  AI_EARN_DRILL_DIR="$tmp" python -c "import os; from pathlib import Path; from ai_earn.backup import create_auth_backup; create_auth_backup(Path(os.environ['AI_EARN_AUTH_DB']), Path(os.environ['AI_EARN_DRILL_DIR'])/'auth.sqlite3', confirmed=True)"
  python -m tools.sqlite_worker_backup --state-db "$AI_EARN_STATE_DB" \
    --destination "$tmp/state.worker.sqlite3" --confirm
  for f in "$(dirname "$AI_EARN_STATE_DB")"/before-v*.sqlite3; do
    [ -f "$f" ] && cp -- "$f" "$tmp/"
  done
  AI_EARN_AUTH_DB="$tmp/auth.sqlite3" AI_EARN_STATE_DB="$tmp/state.sqlite3" python -m ai_earn health --json --with-backups
  AI_EARN_AUTH_DB="$tmp/auth.sqlite3" AI_EARN_STATE_DB="$tmp/state.sqlite3" python -m ai_earn doctor --json
  python -m tools.sqlite_worker_backup --verify "$tmp/state.worker.sqlite3"
  # Restore/copy drill to new names only; never overwrite an existing DB.
  python -m tools.sqlite_worker_backup --source "$tmp/state.worker.sqlite3" \
    --destination "$tmp/restored.worker.sqlite3" --confirm
  python -m tools.sqlite_worker_backup --verify "$tmp/restored.worker.sqlite3"
  rm -rf "$tmp"
  ```
  On Windows, use a fresh directory created by `create_private_directory`, invoke the same Python entrypoints from PowerShell, and retain its protected ACL. Do not use `cp`/`Copy-Item` for active SQLite DB files. The exercise above does not include local artifacts or development-engine databases/workspaces; those require separate coordinated copies. A passing local drill is not a real-data or managed-service restore.
- **CI and local checks:** `tests/test_health.py` covers the main StateStorage health/backup contract; migration-v37/v38/v39 tests cover migration behavior; `tests/test_sqlite_worker_backup.py` covers companion-store backup/restore-copy, private modes, integrity, and no-overwrite behavior. PR #146 merged the scoped v39/worker-backup implementation; its exact-head acceptance group passed **15 tests, no skips**, and the post-merge PostgreSQL/RLS gate passed. The earlier mixed-worktree P0.3 group passed **11 tests, no skips** (4.645s) and is retained as historical local evidence. These checks do not establish a real-data or coordinated multi-store restore drill.
- Real-data recovery remains unverified; no existing user DB, Windows ACL, or managed PostgreSQL restore has been independently validated here.

## Retention & encryption (P0-3, 2026-11-17)

- **Chain forever:** Keep `before-v*.sqlite3` forever until explicit user deletion; they are the migration audit trail (`LATEST_SCHEMA_VERSION - 1`, currently 38 files for the mixed worktree's v39). Git ignores `*.sqlite3*` so they never commit. `prune_backups()` and `list_prunable_backups()` never return this chain — defense in depth even if a `*.backup-*` glob matched.
- **Ephemeral prunable set:** Only `*.backup-*`, `*.bak`, `*.bak.*`, and `dashboard-snapshot-*.json` are prunable. `state.sqlite3` / `auth.sqlite3` and encrypted `*.enc`/`*.age` are never pruned automatically.
- **Never auto-delete:** No automatic deletion on init/migration/health. User runs dry-run first:
  ```python
  from pathlib import Path
  from ai_earn.backup import prune_backups, backup_retention_status
  backup_retention_status(Path("/private/dir"))  # chain LATEST_SCHEMA_VERSION - 1 expected (currently 38 locally)
  prune_backups(Path("/private/dir"), keep=7, dry_run=True)   # review would_delete
  prune_backups(Path("/private/dir"), keep=7, dry_run=False, confirmed=True)  # actually delete oldest
  ```
  The protected local v39 chain contains `LATEST_SCHEMA_VERSION - 1` files (currently 38); `prune_backups(keep=7)` keeps the 7 newest ephemeral copies, deleting only older ephemeral files. `prune_backups` never overwrites, requires `confirmed=True` when `dry_run=False`, and refuses to delete the migration chain/main DBs.
- **Plaintext until vault:** `dashboard-snapshot-*.json` + `*.sqlite3` and `*.backup-*` remain plaintext 0600 (POSIX) / explicit ACL (Windows) until age/libsodium or OS keychain approved. Do not store backups on shared/synced drives.
- **STUB authenticated encryption (stdlib only, NOT production-grade):** `ai_earn.backup.encrypt_backup(path, key=bytes, confirmed=True)` and `decrypt_backup(enc_path, dest, key=...)` provide an HMAC-SHA256 authenticated, PBKDF2-derived keystream wrapper so disposable drills can prove `backup_to -> encrypt (.enc/.age) -> decrypt -> StateStorage verify / integrity_check` without new deps. Never logs keys, never overwrites, 50 MB cap. Real deployment must replace with `age` or `libsodium sealed box` + OS keychain (`AI_EARN_BACKUP_KEY_{key_id}` or `AI_EARN_BACKUP_KEY` env, 32..256 chars via `secrets.validate_secret`). Alternate `suffix=".age"` accepted for docs parity.
  ```python
  from pathlib import Path
  from ai_earn.backup import encrypt_backup, decrypt_backup, verify_backup
  import secrets
  key = secrets.token_bytes(32)  # or key_id="prod" -> env AI_EARN_BACKUP_KEY_prod
  enc = encrypt_backup(Path("/private/dir/state.sqlite3"), key=key, confirmed=True)  # -> state.sqlite3.enc
  dec = Path("/private/dir/restored.sqlite3")
  decrypt_backup(enc, dec, key=key, confirmed=True)
  assert verify_backup(dec)["status"] == "ok"
  from ai_earn.state_storage import StateStorage
  StateStorage(dec, create=False)  # validates schema + integrity
  ```
  Tampered ciphertext or wrong key -> `StateStorageError: authentication failed`; truncated file -> size/hash mismatch. For `auth.sqlite3` decrypt, verify with `AuthStorage` instead of `StateStorage`.
- **Snapshots:** `dashboard-snapshot-*.json` beside state DB (counts only, no titles/tokens; 1 MB cap; never overwrite) are also prunable after verifying new snapshot `ok`.

## Stale backup revival mitigation (P0-4, 2026-11-17)

- **Detection:** Read-only `MAX(occurred_at)` from `auth_audit` (`_auth_audit_max`) and `state_audit` (`_state_audit_max`). `ai_earn.backup.detect_stale_auth_backup(primary, backup)` and `detect_stale_state_backup` compare primary vs backup. If `backup MAX < primary MAX`, status `stale` with `delta_seconds`; else `ok` or `not_checked`. No secrets read, never writes.
- **Health:** `python -m ai_earn health --json` now includes `checks.stale` (`stale`/`ok`/`not_checked`/`invalid_configuration`). Set `AI_EARN_AUTH_BACKUP=/abs/path/to/backup.sqlite3` (and `AI_EARN_STATE_BACKUP` for state) to enable. `health --with-backups` also includes `stale`. `ok` stays true (auth/state ok) but `stale` warns with `requires_rotation:true`.
- **Doctor:** `python -m ai_earn doctor --json` includes `stale`. `python -m ai_earn doctor --check-stale` (or `--check-stale /path/to/backup --json`) prints human + JSON stale report and exits 1 when stale (so CI can gate). Also supports `AI_EARN_AUTH_BACKUP` env.
- **Mitigation flow (manual, confirmed):**
  1. Restore backup **to new private path** via `StateStorage.backup_to` or `create_auth_backup` (never overwrite).
  2. `python -m ai_earn doctor --check-stale /path/to/backup --json` → if `stale`, `health` will also warn.
  3. `revoke_all_sessions(restored_path, confirmed=True)` → `UPDATE sessions SET revoked_at=now WHERE revoked_at IS NULL` + audit `stale_restore_sessions_revoked` (requires private parent).
  4. Login on restored copy, then `replace_recovery_code(token, confirmed=True)` (or `recover`) to rotate `recovery_hash`.
  5. Re-run `health`/`doctor --check-stale` → `ok` (backup now considered current or not_checked if no longer comparing).
- **Acceptance:** Disposable test: `register → login token1 → backup → recover (100s later, revokes token1) → backup is stale (delta 100s) → restore backup → token1 revives and old password works → health stale warns → handle_stale_restore(..., confirmed=True) revokes 2 sessions → token1 denied → replace_recovery_code required.` See `ai_earn/backup.py:handle_stale_restore` and health/doctor stale checks.

## Runbook excerpt (local)

1. Stop all processes holding DBs.
2. `python -m ai_earn health --json --with-backups` + `python -m ai_earn doctor --json` → record statuses.
3. If `permission_error` → fix dir/file ACL (POSIX `chmod 700/600`, Windows `verify_private_path`).
4. If `missing` auth → restore from latest auth backup to same path, re-run health/doctor.
5. If `missing` state + auth `ok` → `python -m ai_earn tracker init` with YES (only if no `before-v*.sqlite3` exists), or restore state backup to new path and `health`/`doctor` → `ok` → swap env.
6. If `unsupported_schema` → do not auto-migrate; inspect `state_migrations` history, restore known-good backup to new path.
7. Never `rm -rf` private dir; always new dir for new account if backup lost. Offline `production_ready` is `true` when healthy and 11 checks PASS; live remains `live_blocked:true` until M11.

---

## PostgreSQL PITR & S3 Staging Recovery (Phase 5 PR #107)

When running in cloud/staging mode (`AI_EARN_STORAGE_BACKEND=postgres`, `AI_EARN_ARTIFACT_BACKEND=s3`):

- **Managed PostgreSQL PITR:** Configure `wal_level = replica` (or `logical`) and `archive_mode = on` on managed PostgreSQL with continuous encrypted WAL archiving and point-in-time recovery retention (`>= 7` days staging / `>= 30` days production).
- **Private S3 Versioning & Retention:** Enable bucket versioning and `BlockPublicAcls` / `BlockPublicPolicy` on `AI_EARN_S3_BUCKET` so object deletions or overwrites can be rolled back to the matching database PITR timestamp.
- **Automated Backup & Restore Verification Drill (`tools/postgres_backup_drill.py`):**
  ```sh
  # Readiness check (WAL level, schema version from the selected checkout—v39 on current main/PR #146; v38 only on historical PR #145 candidate—FORCE ROW LEVEL SECURITY across tenant tables)
  AI_EARN_POSTGRES_DSN="postgresql://postgres:...@host:5432/ai_earn_staging" \
    python -m tools.postgres_backup_drill --json

  # Full disposable pg_dump -> fresh DB restore -> parity & RLS verification -> drop
  AI_EARN_POSTGRES_ADMIN_DSN="postgresql://postgres:...@host:5432/ai_earn_staging" \
    python -m tools.postgres_backup_drill --full-restore-drill --require-archive-mode --json
  ```
- **S3 Versioned Artifact Recovery Drill (`tools/phase5_rehearsal.py`):**
  - Staging (`docker-compose.staging.yml`) configures MinIO bucket versioning (`Status: Enabled`) and `postgresql-client` inside the `runtime` image.
  - `verify_s3_artifact_recovery()` confirms versioning is enabled, writes a ZIP artifact (`PK` + SHA-256), simulates accidental overwrite + delete (`DeleteMarker`), confirms `head_object` fails closed, recovers the prior `VersionId` via `list_object_versions` + `get_object(VersionId=...)`, restores the head object, and validates byte-for-byte SHA-256 parity.
- **Stale Restore Guard:** Just like SQLite restores, restoring PostgreSQL to an earlier PITR timestamp must be followed by revoking active rows in `sessions` and alerting affected accounts if recovery codes rotated after the restore point.
