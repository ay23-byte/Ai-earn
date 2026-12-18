# State schema migrations

The current schema chain in this candidate uses SQLite versions 1–39 (`LATEST_SCHEMA_VERSION = 39`) and generates PostgreSQL 16 DDL/RLS from the same migration definitions. It contains 4 auth tables, 90 state tables, and 88 owner-scoped tenant/RLS tables. Generated-schema parity is code/test evidence, not a managed PostgreSQL migration or restore drill.

## Recent schema changes

- **v34** adds owner-scoped product specifications, API-level append-only revision and approval history, and bindings from factory jobs to the exact approved revision. There are no v34 database triggers enforcing append-only writes: integrity checks detect selected revision/hash and factory-binding inconsistencies, but a database administrator can bypass the service API. Pre-hardening v34 hashes remain accepted for compatibility and are surfaced as generation metadata not verified by the legacy hash; editing creates a revision whose hash covers generation metadata.
- **v35** adds the owner-scoped `ai_tool_executions` ledger for the explicitly dispatched, fixed development-tool allow-list. It stores canonical arguments, operation key and request hash, approval reference, execution state, timeout, cancellation flag, result or bounded error, timestamps, and execution audit events. It also expands persisted approval arguments to 32 MiB so an approval can bind a bounded development change set, and adds owner/approval indexes. The approval table is rebuilt transactionally while preserving existing rows.
- **v36** adds owner-scoped `distribution_approvals`, `deployment_releases`, and `deployment_events`. Marketplace publish approvals bind the listing contents, Product Factory job, exact approved revision, package hash, and publish mode. Deployment records bind to the same QA-approved website package and record environment-variable names only—never values. Preview/staging/production exports and rollbacks are manual handoffs: there is no hosting provider adapter, DNS/HTTPS check, remote health check, infrastructure provisioning, or claim of a successful deployment. Production releases and all rollbacks require explicit owner confirmation before the manual export is created. Local health checks validate export/package integrity only. Legacy empty marketplace `approval_id` fields remain valid; non-hex legacy markers are not treated as proof of a v36 distribution approval.
- **v37** widens the `product_specification_events.event_type` constraint to include `fit_acknowledged`, preserving existing rows and rejecting unknown event types.
- **v38** adds owner-scoped `product_generations` and `product_generation_attempts` tables with request/idempotency bindings and bounded unique attempt numbers.
- **v39** creates owner-scoped `product_lifecycles` and append-only `product_lifecycle_events` tables. The migration is create-only, with closed state/actor vocabularies, bounded repair counters, unique owner operation keys, per-lifecycle sequence constraints, and exact revision/artifact bindings. State integrity replay checks event order and snapshot consistency. This candidate contains the migration/schema and integrity contract only; the lifecycle service and generation dispatch are outside this P0.3 slice.

The v35 execution ledger, v36 distribution records, v37 fit-acknowledgment event, v38 generation records, and v39 lifecycle history and their integrity checks do not make the local database tamper-proof. They verify selected request, state/result, operation, approval-binding, and event consistency; direct database/file access remains outside the application's authorization boundary. Generic business-tool approvals are still consent-only. A separate development-engine metadata database and project workspace are outside the main state DB migration and its ordinary backup/export/account-deletion path; operators must protect those configured paths separately.

## Migration policy

Each upgrade's immutable DDL/index definitions and apply operation live in `ai_earn/migrations/vNN.py` (`v02.py` through `v39.py`). Each module exports `apply(conn)` and its versioned schema constants. Keep migration definitions append-only: do not edit a released migration to change the schema for an already-upgraded database; add a new version instead.

`StateStorage` retains `_apply_vN` compatibility aliases because tests and controlled fault-injection tools patch them. Migration order, `APPLICATION_ID`, backup policy, confirmation requirement, and rollback behavior remain unchanged. Before applying one migration, `StateStorage` validates the opened database, holds the write transaction, creates and verifies a non-overwriting backup, invokes exactly one version step, then checks schema and integrity before commit. A v1→v39 first-time initialization creates 38 migration backups (`before-v2.sqlite3` through `before-v39.sqlite3`). Each upgrade remains a single-version, backup-first transaction; downgrades are not supported.

PostgreSQL DDL/RLS remains generated from the migration definitions; tests check SQLite/PostgreSQL table parity and `FORCE ROW LEVEL SECURITY` for each tenant table.

## Verification

Run focused migration/recovery tests after changing a migration, then the broader suite:

```powershell
python -m unittest tests.test_migration_modules tests.test_state_migration_v38 tests.test_state_migration_v39 tests.test_sqlite_worker_backup tests.test_state_crash_recovery tests.test_recovery_drill -v
python -m unittest discover -v
```
