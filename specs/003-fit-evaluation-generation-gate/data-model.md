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
