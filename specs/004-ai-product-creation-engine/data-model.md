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
   │   Generation            (NEW — event stream + attempts table)
   │        │ 1
   │        ├──< GenerationAttempt   (NEW — table, migration v38)
   │        ├──< GenerationFile     (NEW — artifact payload)
   │        └── 0..1 PreviewSession (NEW — ephemeral, not persisted long-term)
   │
   └── existing approval / publication records (unchanged)
```

---

## 2. Generation

Persisted as an event in `product_specification_events`
(`event_type = 'generation_requested' | 'generation_completed' | 'generation_failed'`) with
`details_json` holding the payload, consistent with how revisions and fit evaluations are already recorded.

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

`not_executed` is deliberately distinct from `failed` and must never be presented as success. It is a first-class
terminal state because the constitution forbids implying verification that did not occur.

---

## 3. GenerationAttempt (migration v38)

Table `product_generation_attempts`. Additive; created only.

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | uuid4 hex |
| `generation_id` | TEXT NOT NULL | FK → event identity, `ON DELETE CASCADE` |
| `attempt_number` | INTEGER NOT NULL | starts at 1, `UNIQUE(generation_id, attempt_number)` |
| `kind` | TEXT NOT NULL | `initial` \| `repair` |
| `outcome` | TEXT NOT NULL | `passed` \| `failed` \| `not_executed` |
| `error_class` | TEXT NULL | e.g. `import_violation`, `test_failure`, `timeout` |
| `duration_ms` | INTEGER NULL | measured |
| `detail` | TEXT NULL | bounded (≤4 KB), no secrets |
| `created_at` | TEXT NOT NULL | ISO-8601 UTC |

Indexes: `(generation_id, attempt_number)` unique; `(generation_id, created_at)`.

**Bound enforcement**: the unique constraint plus `attempt_number <= max_attempts` (default 3) is checked in
the same transaction that inserts — so concurrency cannot exceed the bound, matching the `worker_jobs` pattern.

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
| `started_at` / `expires_at` | hard lifetime, default 60 s |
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
7. Preview is loopback-only and cannot outlive `expires_at`.
8. No table here stores secrets, prompts containing secrets, or credentials.
