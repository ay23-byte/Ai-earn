# Data Model: Fit Evaluation and Generation Gate

**Feature**: 003-fit-evaluation-generation-gate | **Date**: 2026-12-11

## Scope note

**This feature introduces no schema change.** Migration v37 (`fit_acknowledged` event type) belongs to PR
#140 and is reviewed there. Everything below is either derived (never stored) or stored in existing tables.

## Derived (not persisted): Fit Evaluation

Computed per (revision, template); deterministic; never authoritative stored state.

```text
FitEvaluation {
  specification_id    : str(32 hex)
  revision_id         : str(32 hex)
  revision_hash       : str(64 hex)      # binds evaluation to one exact revision
  template_id         : str              # one of the 8 allow-listed ids
  rationale           : str              # why this template was selected
  requirements        : [FitRequirement]
  blocking            : bool             # true iff any requirement is partially_supported or unsupported
  ai_assumptions      : [str]            # drawn from specification provenance
  unresolved          : [str]            # drawn from specification provenance
  evaluable           : bool             # false when there is nothing to classify
}

FitRequirement {
  requirement_id      : str              # stable within the revision
  text                : str
  status              : "supported" | "partially_supported" | "unsupported"
  reason              : str              # always present
  missing             : str              # non-empty iff status != "supported"
  evidence            : [str]            # emitted pages/features/roles/record kinds it maps to;
                                         # empty iff status == "unsupported"
}
```

### Invariants

1. Every requirement in the revision appears **exactly once**, with exactly one status (SC-001).
2. `missing` is non-empty for every `partially_supported` and `unsupported` requirement, and empty for
   `supported` (FR-002, FR-003, SC-002). It names absent functionality, not a restatement of `reason`.
3. `evidence` is empty iff `status == "unsupported"`; a `partially_supported` requirement carries the partial
   evidence it does match (FR-008).
4. `blocking` is true iff at least one requirement is `partially_supported` **or** `unsupported` (FR-004).
   Both states block — this is the milestone decision and is not reopened here.
5. No materiality, weight, priority, or severity field exists or may be added (FR-005).
6. `evaluable` is false when the revision has zero classifiable requirements; a non-evaluable evaluation is
   never treated as "fully supported" (research R6, FR-027).
7. Evaluation is read-only and cannot alter selection or generated output; two evaluations of the same
   revision are identical (FR-009, SC-008).
8. `revision_hash` must equal the revision's stored `content_hash`; an evaluation for a hash that is not the
   revision's is invalid and the gate refuses (FR-027).

## Evaluator interface (C1 — the contract PR #140 consumes)

`FitEvaluation` above is the **richer internal result**. PR #140's merged `acknowledge_fit` does not consume it
directly: it calls an injected evaluator and expects a **flat list** of blocking entries, and validates that
shape strictly. Both facts are load-bearing, so the interface and its adapter are specified here.

### What merged `main` (`59aa6c5`) actually requires

From `ai_earn/product_specifications.py` on merged `main`:

```python
# ProductSpecificationEngine.__init__(..., fit_evaluator: Callable[[Any], List[dict[str, Any]]] | None = None)
# ProductSpecificationEngine.set_fit_evaluator(evaluator)
...
current_fit = self._fit_evaluator(model)          # called with the ProductSpecification model
mismatches  = _compare_fit_acknowledgment(expected, current_fit)
```

and `_normalize_current_fit` then requires:

| Requirement on the returned value | Failure if violated |
|---|---|
| a `list` (not a dict, not a `FitEvaluation`) | `ProductSpecificationError("Fit evaluation is malformed.")` |
| each item a `dict` | same |
| each item has a non-empty `str` `requirement_id` | same |
| each item's `status` ∈ {`supported`, `partially_supported`, `unsupported`} | same |
| each **blocking** item has a non-empty `str` `missing` | `"Fit evaluation omits the missing functionality for a blocking requirement."` |

Note what that means in practice: `supported` entries are permitted in the list but are discarded by
`_normalize_current_fit`, and **any** deviation raises before the write, which is why the adapter below must be
a pure projection with no cleverness.

### The interface this feature provides

```text
FitEvaluator = Callable[[sqlite3.Connection, ProductSpecification, RevisionRow], FitEvaluation]
```

| Input | Source | Why it is needed |
|---|---|---|
| `conn` | the caller's authorized transaction | required when evaluating against persisted state (e.g. the revision's stored template binding) without opening a second connection |
| `model` | `ProductSpecification.from_payload(...)` of the exact revision | requirement text and provenance; this is what `acknowledge_fit` already passes |
| `revision` | the revision row | `revision_id` and `content_hash`, so the evaluation binds to one exact revision (FR-010) |

Installed once via the existing `set_fit_evaluator(...)` seam. **The seam keeps its existing one-argument
calling convention**, so `acknowledge_fit` is not modified: the adapter below is what gets installed as the
`Callable[[Any], List[dict[str, Any]]]`.

> Phasing note: the *gate* (T035) needs `FitEvaluation` because it reads `blocking` and `evaluable`. The
> *acknowledge path* needs only the projection. Both are served by the same evaluator; only the adapter differs.

### The compatibility adapter

```text
to_acknowledgment_fit(evaluation: FitEvaluation) -> list[dict[str, Any]]
```

Rules, each with its failure mode:

1. When `evaluation.evaluable` is false (zero classifiable requirements), raise
   `FitEvaluationUnavailable` — never return `[]`. An empty list would read as "nothing blocks", which is the
   vacuous pass R6 and T049 exist to prevent.
2. Emit one entry per requirement: `{"requirement_id", "status", "missing"}`. Include `supported` entries with
   `missing: ""` — `_normalize_current_fit` discards them, and omitting them would make the projection diverge
   from what the owner was shown.
3. Preserve declaration order and never re-sort; the stored `details_json` is compared as a set per id, but the
   emitted order is what the owner sees.
4. Raise `FitEvaluationMalformed` if any entry lacks a non-empty `requirement_id`, has a status outside the
   three permitted values, or has empty `missing` while blocking. Do **not** repair, coerce, or drop a bad
   entry — a malformed evaluation must fail closed, not be silently cleaned.
5. Never raise for a *well-formed* evaluation that happens to have no blocking entries; that returns the
   `supported`-only list and is a legitimate "fully deliverable" outcome.

### Failure taxonomy (all fail closed)

| Condition | Type | Effect on acknowledge | Effect on gate |
|---|---|---|---|
| evaluator not installed | `FitEvaluationUnavailable` | refused, nothing stored | **refused** (FR-027) |
| zero classifiable requirements | `FitEvaluationUnavailable` | refused, nothing stored | **refused** (R6, T049) |
| evaluator returns `None`/wrong type | `FitEvaluationMalformed` | refused, nothing stored | **refused** |
| evaluator raises | propagate, wrapped as `FitEvaluationMalformed` | refused, nothing stored | **refused** |
| evaluation valid, no blocking | — | not required | proceeds (FR-026) |

## Derived (not persisted): AI Proposal

```text
FitProposal {
  specification_id : str(32 hex)
  revision_id      : str(32 hex)
  revision_hash    : str(64 hex)
  provider         : str      # provider identity actually used
  generation_mode  : str      # e.g. "stub" | "ollama" | configured provider mode
  verified         : bool     # ALWAYS false; proposals are never verified
  requirements     : [FitRequirement]   # proposed, subject to the evidence ceiling
  unavailable      : bool     # true when no provider is configured or the call failed
  failure_reason   : str      # present iff unavailable
}
```

### Invariants

1. `verified` is always false. A proposal is presented as unverified with its provider and mode (FR-031).
2. Every proposed classification is bounded by emitted capability; a proposal may not claim capability absent
   from the configuration (FR-008 amended, research R3).
3. When no provider is configured, `unavailable` is true and `requirements` is empty — no substitute
   classification is manufactured (FR-033, research R4).
4. A proposal is never an authorization: the gate does not read it (FR-034).

## Persisted: Owner-Confirmed Fit

Stored as a `fit_acknowledged` event in `product_specification_events` — the row #140's migration v37 makes
possible. **No new table, no new column** (FR-029, research R5).

| Field | Content |
|---|---|
| `owner_id` | owning identity, from the authenticated session |
| `specification_id` | which specification |
| `revision_id` | the exact revision confirmed |
| `content_hash` | that revision's hash — any edit changes it and voids the record (FR-014) |
| `event_type` | `fit_acknowledged` (from v37) |
| `operation_key` | idempotency key, unique per owner (FR-017) |
| `details_json` | the confirmed classification set: each requirement id, status, and missing text |
| `created_at` | timestamp |
| plus | a `state_audit` row for the confirmation (FR-018) |

### Confirmation invariants

1. The submitted set must equal the current fit **exactly** on ids, statuses, and missing text; any difference
   is refused with 422 and nothing is stored (FR-015, FR-016).
2. A confirmation is bound to revision + hash, so an edit voids it with no explicit invalidation (FR-014).
3. A confirmation for another owner or specification cannot be constructed and cannot be read (FR-019,
   FR-011).
4. `details_json` is bounded by the existing 8192-byte event limit; exceeding it must fail explicitly rather
   than truncate (research R5).
5. The gate reads only confirmed fit, never a proposal (FR-034).

## Relationship to existing entities

```text
product_specifications 1 ── n product_specification_revisions
                                      │
                                      ├── revision_approved  (existing; approval of exact revision)
                                      └── fit_acknowledged   (v37 via #140; confirmation of exact fit)

product_specification_revisions ──► FitEvaluation (derived on demand)
product_jobs                    ──► gate reads approval + fit_acknowledged before building
```

The gate therefore requires **both** events for the same `(specification_id, revision_id, content_hash)`:
approval of the exact revision, and confirmation of that revision's fit. Neither substitutes for the other.
