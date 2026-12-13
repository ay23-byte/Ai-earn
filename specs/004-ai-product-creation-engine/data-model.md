# Data Model: AI Product Creation Engine (Feature 004, M1)

Additive to the existing model. Nothing here alters an existing table's meaning.

---

## 1. Entities in context

```
ProductSpecification (existing)
   │ 1
   ├──< ProductSpecificationRevision (existing, immutable)
   │        │ 0..1  referenced by generation (revision-bound)
   │        ▼
   │   Generation            (NEW — product_generations table, migration v38, + event stream)
   │        │ 1
   │        ├──< GenerationAttempt   (NEW — table, migration v38)
   │        ├──< GenerationFile     (NEW — artifact payload)
   │        └── 0..1 PreviewSession (NEW — ephemeral, not persisted long-term)
   │
   └── existing approval / publication records (unchanged)
```

---

## 2. Generation

Persisted **twice, for different reasons**, and the distinction matters:

1. As a **row in `product_generations`** (migration v38). This is the authoritative current state: status,
   provider identity, `verified`, cancellation marker, and the `UNIQUE(owner_id, operation_key)` /
   `request_hash` pair that makes acceptance idempotent. Status and idempotency must be readable and
   constrainable by the database, so they cannot live only in an event payload.
2. As an **event** in `product_specification_events`
   (`event_type = 'generation_requested' | 'generation_completed' | 'generation_failed'`) with
   `details_json` holding the payload, consistent with how revisions and fit evaluations are already recorded.
   This is the append-only audit trail.

An earlier revision of this document described the event stream only, which contradicted the implemented
schema. `product_generations` carries a closed status vocabulary — `queued`, `generating`, `cancelling`,
`ready`, `failed`, `not_executed`, `cancelled` — and `verified INTEGER CHECK(verified IN (0,1))`.

| Field | Type | Rules |
|---|---|---|
| `generation_id` | string (uuid4 hex) | stable identity |
| `owner` | string | must equal the requesting owner |
| `specification_id` | string | must exist and be owned |
| `revision_id` | string | must be the acknowledged revision |
| `revision_hash` | string(64) | must equal hash bound at acknowledgment |
| `mode` | enum `simulated` \| `local` \| `external` | derived from provider class, **not** from provider self-report |
| `provider` | string | verbatim from provider metadata |
| `model` | string \| null | verbatim; `null` for stub |
| `verified` | bool | **always `false`** for AI-authored output |
| `status` | enum below | monotonic, terminal states final |
| `cancel_requested_at` | INTEGER \| null | set when cancellation is requested |
| `cancelled_by` | TEXT \| null | actor recorded for audit |
| `job_id` | TEXT \| null | durable `worker_jobs` id, persisted **before** the `202` is returned |
| `operation_key` / `request_hash` | TEXT / BLOB | idempotent acceptance, `UNIQUE(owner_id, operation_key)` |
| `plan` | object | validated plan (bounded) |
| `created_at` / `updated_at` | ISO-8601 UTC | |

### Status

| Value | Meaning |
|---|---|
| `queued` | accepted, not started |
| `planning` | provider drafting plan |
| `generating` | provider drafting source |
| `validating` | validator running |
| `building` | sandbox execution |
| `repairing` | bounded repair attempt in progress |
| `ready` | validated + build `passed` |
| `failed` | terminal failure with recorded reason |
| `not_executed` | **new**: could not be executed (sandbox unavailable, or execution declined) |
| `cancelling` | **new**: cancellation requested while running; the worker settles it |
| `cancelled` | **new**: terminal; artifacts retained but not approvable |

`not_executed` is deliberately distinct from `failed` and must never be presented as success. It is a first-class
terminal state because the constitution forbids implying verification that did not occur.

---

## 3. GenerationAttempt (migration v38)

Table `product_generation_attempts`. Additive; created only. The concurrency argument and the whole
transaction/locking contract live in `spec.md` §11 — this section states the shape.

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | uuid4 hex |
| `generation_id` | TEXT NOT NULL | references the generation record |
| `attempt_number` | INTEGER NOT NULL | allocated **by the database** inside the writing transaction |
| `kind` | TEXT NOT NULL | `initial` \| `repair` |
| `outcome` | TEXT NOT NULL | `passed` \| `failed` \| `not_executed` \| `cancelled` |
| `error_class` | TEXT NULL | e.g. `import_violation`, `test_failure`, `timeout` |
| `duration_ms` | INTEGER NULL | measured |
| `detail` | TEXT NULL | bounded (≤4 KB), no secrets |
| `created_at` | INTEGER NOT NULL | epoch seconds, matching the existing event tables |

Constraints: `UNIQUE(generation_id, attempt_number)` · `CHECK(attempt_number BETWEEN 1 AND 10)` ·
`CHECK(kind IN ('initial','repair'))` · `CHECK(outcome IN (…))`.
Index: the unique constraint covers lookup and cap counting; add `(generation_id, created_at)` for history.

**Bound enforcement** is a **database** invariant, not a Python check:

- PostgreSQL — conditional `INSERT … SELECT` with `HAVING COALESCE(MAX(attempt_number),0) < cap`; zero rows
  means the cap is reached. `pg_advisory_xact_lock` serialises read-then-write paths where needed.
- SQLite — the same statement under `BEGIN IMMEDIATE`, which takes the write lock before reading, so the
  max-and-insert is serialised by the engine rather than by Python.
- `UNIQUE(generation_id, attempt_number)` arbitrates any tie, converting a race into a handled constraint
  violation instead of a silent extra row.

**Backup and recovery.** v38 follows the v37 contract: explicit confirmation → version-37 check → verified
non-overwriting backup → create-only DDL → re-validation → integrity check → commit; rollback on any failure
leaves the database at 37 with the backup intact. Backup-before-migration is SQLite-only in this repository;
for PostgreSQL, v38's create-only nature bounds the failure surface to dropping both new tables. Recorded as a
residual gap rather than claimed as parity.

---

## 4. GenerationFile

Stored through the existing `ArtifactStore` under a generation-scoped prefix; metadata is indexable.

| Field | Notes |
|---|---|
| `path` | POSIX relative, normalised, no `..`, no leading `/`, no drive letter |
| `sha256` | content hash — diffing compares hashes, not blobs |
| `size` | bytes, ≤ per-file bound (default 256 KB) |
| `language` | inferred, display only |

Bounds: ≤ 200 files, ≤ 4 MB total. Exceeding either is a validation failure, not a truncation.

---

## 5. PreviewSession

Ephemeral, in-memory with a hard lifetime; **not** an artifact and not durable across restart.

| Field | Notes |
|---|---|
| `session_id` | uuid4 hex |
| `generation_id` / `owner` | scoping |
| `pid` | sandbox child |
| `port` | ephemeral, loopback only, inside the network namespace |
| `started_at` / `expires_at` | hard lifetime, **default 300 s** (D4), configurable |
| `state` | `starting` \| `running` \| `stopped` \| `unavailable` |

Process restart ⇒ all sessions gone. Any request for an unknown session starts a new one; there is no
resurrection of a stale port.

---

## 6. Revision diff

Computed, not stored. For two generations of the same specification:

```
{ "files": [ { "path", "status": added|removed|modified|unchanged,
               "old_sha256", "new_sha256", "added_lines", "removed_lines" } ],
  "summary": { "added", "removed", "modified", "unchanged" } }
```

Unified text diff is generated on demand for `modified` files, bounded in output size.

---

## 7. Invariants

1. A generation is **revision-bound**: an unacknowledged revision cannot be generated (reuses the fit gate).
2. `mode` is derived from the provider instance, never from provider output text.
3. `verified` is `false` for every AI-authored generation; there is no code path that sets it true.
4. `not_executed` never transitions to `ready`.
5. File paths are confined under the generation root after normalisation and after resolution.
6. Attempts are append-only; a repair never edits a prior attempt row.
7. Preview is loopback-only and cannot outlive `expires_at` (default 300 s); one session per owner.
8. No table here stores secrets, prompts containing secrets, or credentials.
9. A generation is `queued` only if a durable `job_id` exists. No durable job ⇒ no `queued` state.
10. `(owner, operation_key)` is unique: one acceptance per key, and a replay creates no second attempt set.
11. A preview session is never reused after expiry, cancellation, or a process restart.
12. A `cancelled` generation cannot transition to `ready`; a late completion is recorded as superseded.
