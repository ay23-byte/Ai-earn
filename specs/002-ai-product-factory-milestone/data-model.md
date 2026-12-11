# Data Model — AI Product Factory Milestone

Baseline schema **v36** at `main` `75892e3`. This milestone adds **one additive migration** and otherwise reuses existing
tables. No column is dropped, renamed, or re-typed; no existing row is invalidated.

---

## New: migration v37 — widen `product_specification_events.event_type`

**Why**: `fit_acknowledged` must be a first-class event, distinct from `revision_approved`
(research R3). Decision 1 requires the acknowledgment be distinguishable in the audit history.

**Current constraint** (`ai_earn/migrations/v34.py`):

```sql
event_type TEXT NOT NULL CHECK(event_type IN (
  'specification_created','revision_created','field_decisions_updated','market_research_linked',
  'revision_approved','revision_rejected','factory_job_created','specification_archived'))
```

**After v37**: the same constraint with `'fit_acknowledged'` added.

**Migration properties**

- **Backward compatible**: every existing row satisfies the widened constraint.
- **Reversible**: a downgrade path that removes the value is only sound if no rows use it; the migration
  must therefore refuse to downgrade when `fit_acknowledged` rows exist.
- **No data rewrite**: existing rows are preserved byte-for-byte.
- **SQLite note**: widening a CHECK requires table recreation. The repository precedent is
  `ai_earn/migrations/v35.py`, which renames the old table, recreates it with the new definition, copies
  rows, then drops the old table. v37 follows that same pattern rather than inventing one.
- **PostgreSQL note**: the parity path uses `ALTER TABLE ... DROP CONSTRAINT` / `ADD CONSTRAINT`; the
  migration test suite asserts the two backends agree on the resulting constraint.

**Acceptance**: fresh v1→v37 initialization passes; an existing v36 database upgrades with all
specification rows intact; the new event type inserts; an unknown type is still rejected.

---

## Reused entities (unchanged)

| Entity | Table | Role in this milestone |
|---|---|---|
| Product Specification | `product_specifications` | Unchanged; fit evaluation reads from it |
| Specification Revision | `product_specification_revisions` | Unchanged; `content_hash` binds acknowledgment |
| Specification Event | `product_specification_events` | **Extended** with `fit_acknowledged` |
| Job Binding | `product_specification_job_bindings` | Unchanged; generation still bound to exact revision |
| Product Job | `product_jobs` | Unchanged; remains the pipeline stage holder |
| QA report | inside job/package artifacts | Unchanged; lifecycle derivation reads its presence |

---

## Derived (not persisted): Fit Evaluation

Computed per revision; **never stored as authoritative state**. Deterministic given
(specification content, chosen template).

```text
FitEvaluation {
  revision_id        : str(32 hex)
  revision_hash      : str(64 hex)       # binds any acknowledgment
  template_id        : str               # one of the 8 allow-listed ids
  rationale          : str               # why this template was selected
  requirements       : [FitRequirement]
  ai_assumptions     : [str]
  unresolved         : [str]
  blocking           : bool              # true iff any requirement.status == unsupported
}

FitRequirement {
  requirement_id     : str               # stable id within the revision
  text               : str
  status             : "supported" | "partially_supported" | "unsupported"
  reason             : str               # always present
  missing            : str               # non-empty iff status != "supported":
                                         # exactly which functionality cannot be delivered
  evidence           : [str]             # routes/features/roles/records it maps to;
                                         # empty iff status == "unsupported"
}
```

**Invariants**

1. Every requirement in the approved specification appears exactly once, classified into exactly one of
   the three states (SC-002).
2. `missing` is non-empty for every `partially_supported` and `unsupported` requirement, and empty for
   `supported` (FR-008, SC-003). It states the functionality that cannot be delivered, not a restatement
   of `reason`.
3. `unsupported` also requires an empty `evidence` list; `partially_supported` may carry partial evidence.
4. `blocking == true` iff at least one requirement is `partially_supported` **or** `unsupported`
   (**decision 1 as amended**: both block until acknowledged).
5. No materiality, weighting or scoring field exists, and none may be introduced (FR-009).
6. Evaluation is read-only and cannot alter selection or generated output (determinism, FR-020).

## Persisted: Fit Acknowledgment

Stored as a `fit_acknowledged` row in `product_specification_events` (the reason migration v37 exists).

| Field | Content |
|---|---|
| `event_type` | `fit_acknowledged` (new value from v37) |
| `content_hash` | hash of the exact revision acknowledged — any edit changes it and voids the record |
| `operation_key` | idempotency key, unique per owner |
| `details_json` | the full list of blocking requirements: each id, its status, and its `missing` text |

**Validation before insert (FR-008a — strict)**

The row is written only if the submitted data matches the current fit evaluation on all three
dimensions. Comparison happens inside the same transaction as the insert, under the same write lock, so
the fit evaluation cannot change between check and write:

| Dimension | Comparison | Failure |
|---|---|---|
| Requirement ids | set equality with the current blocking set | `422` |
| Fit status per id | exact match (`partially_supported` ≠ `unsupported`) | `422` |
| `missing` text per id | exact string equality, no normalisation | `422` |

**Atomicity**: on any mismatch the transaction is rolled back before commit — no event row, no audit
row, no `details_json` fragment. There is no intermediate state in which an acknowledgment is present but
incomplete, so a rejected attempt can never satisfy the generation gate later.

**Invariants**

1. The acknowledged id set must equal the current blocking set exactly; a subset or superset is `422`
   (FR-008).
2. Each acknowledged id must carry its `missing` text; any difference from the current fit text is `422`
   (FR-008a).
3. No row is persisted when validation fails (SC-011 atomicity clause).
4. A new revision produces a new `content_hash`, so a prior acknowledgment cannot match — an edit voids
   it without explicit invalidation logic (SC-011).
5. The record is append-only and participates in owner deletion like other specification events
   (FR-044).

## Derived (not persisted): Lifecycle State — **M2, not M1**

Mapping from existing state to one enumerated lifecycle state. **No new column** (decision 4).

| Derived state | Derivation source |
|---|---|
| `Draft` | job stage `idea`/`researched`/`validated`, no approved revision |
| `Planning` | revision exists, none approved |
| `Generating` | stage `generation_queued`/`generating` |
| `Validation` | stage `generated`/`quality_review` |
| `Needs Revision` | latest QA failed, or repair pending |
| `Ready for Review` | QA passed, package present, not approved |
| `Approved` | approved revision AND approval event hash-matches |
| `Packaged` | approved AND package bytes verified |
| `Published` | explicit publication approval recorded |
| `Archived` | stage `archived` |
| `Failed` | stage `failed` |

**Invariants**

1. Exactly one state per product (SC-007).
2. Every `_STAGES` value maps to exactly one state; a test asserts exhaustiveness over the full set.
3. Unknown stage values are rejected rather than defaulted.
4. `Published` is unreachable without an approval bound to the exact package (FR-037).

---

## Audit / provenance

- `fit_acknowledged` events carry `content_hash`, `operation_key`, `request_hash`, `details_json`
  listing every unsupported requirement — sufficient to prove what the owner saw.
- Lifecycle is derived, so it adds no audit rows; existing stage transitions and events remain the
  audit trail.
- No new PII is introduced; requirement text is owner-authored content already stored in the revision.

## Deletion behavior

Acknowledgment events are specification events and are purged with the specification under existing
deletion paths, preserving the minimal audit record (FR-044).
