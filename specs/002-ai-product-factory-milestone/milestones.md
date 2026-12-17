# Milestones — AI Product Factory

Each milestone is one reviewable PR with its own tests. Ordered so the first delivers user value before
any structural change. **None assume unsupported capabilities.**

---

## M1 — Honest fit evaluation, three-state reporting, and the acknowledgment gate

**Status**: ready to implement (specified, planned, tasked).

**Goal**: the user is told exactly which requirements the template can deliver, partially deliver, or
cannot deliver — and generation cannot proceed past a gap the owner has not explicitly accepted.

**Scope (fixed)**

1. Honest template-fit evaluation.
2. Supported / partially supported / unsupported requirement reporting, each non-supported entry naming
   the functionality that cannot be delivered.
3. Revision-bound fit acknowledgment covering **both** blocking states.
4. Additive migration v37.
5. Generation gating.
6. Tests, auditability and compatibility.

**Blocking rule**: `supported` needs no fit acknowledgment. `partially_supported` and `unsupported` both
block until acknowledged, with no materiality scoring. The acknowledgment binds to the exact revision and
content hash; any edit voids it.

**Dependencies**: one additive migration (v37) widening `product_specification_events.event_type` to
allow `fit_acknowledged`. The event table enumerates allowed types (`ai_earn/migrations/v34.py`), so the
acknowledgment cannot be persisted without it (research R3). Ships **inside M1**, not as a separate
migration-only PR, with fresh-creation and upgrade tests plus backup/restore considerations. No new
package, no generated-code execution, no change to generation output.

**Acceptance**
- Every requirement appears exactly once, in one of three states (SC-002).
- Every non-supported requirement names what cannot be delivered (SC-003).
- Any acknowledgment whose ids, statuses or `missing` text differ from the current fit evaluation is
  rejected with `422` and leaves nothing persisted (FR-008a).
- Generation is impossible without an acknowledgment covering every blocking requirement (SC-011).
- Editing the specification voids the acknowledgment (SC-011).
- A fully supported specification generates with no acknowledgment (FR-009).
- v37 upgrade preserves all existing rows, on fresh and upgraded databases (T006–T011).

**Risk**: over-refusal — labelling a deliverable requirement `partially_supported`. Mitigate by deriving
the capability table from each template's emitted routes/features/roles/records rather than a
hand-written list, and by keeping `reason` separate from `missing` so reviewers can see the basis.

**Explicitly not M1**: AI provider labeling, unified lifecycle, served preview, arbitrary synthesis,
hosting, marketplace, payments.

---

## M2 — Unified product lifecycle

**Goal**: one enumerated lifecycle state per product, derived without a schema change.

**Scope**: `ai_earn/product_lifecycle.py` deriving state from existing stage + approval + QA + package
presence, with exhaustive mapping tests and transition history.

**Acceptance**: exactly one state per product (SC-007); every `_STAGES` value maps to exactly one state;
unknown stage yields a diagnostic, not a default; `Published` unreachable without package-bound approval.

**Deferred out of M1 by decision** — it is structural, independent of fit evaluation, and moving it keeps
M1 small enough to review in one sitting.

---

## M3 — Coherent single journey

**Goal**: the specified experience works end to end without developer intervention.

**Scope**: API + dashboard wiring so idea → spec → approve → fit → acknowledge → generate → QA →
preview → export is one flow, surfacing the fit report at approval time.

**Acceptance**: SC-001 completed on Linux following only the UI; NFR-001 satisfied.

**Risk**: dashboard scope creep. Limit to wiring existing panels, not redesign.

---

## M4 — Revision as reviewable change set

**Goal**: general user-requested revisions, not only allow-listed repairs.

**Scope**: extend the exact-diff approval pattern already used by `apply_safe_repair` to user-requested
specification revisions; reapproval and retest on apply.

**Acceptance**: FR-032/FR-033; prior versions retrievable; a rejected change alters nothing.

---

## AI-generation reliability milestone — provider and generation-mode labeling

**Goal**: real provider-backed assistance is distinguishable from deterministic template generation
everywhere it is shown.

**Scope (deferred out of M1 by decision)**: FR-010, FR-011, SC-012 — surface provider identity and
generation mode with every AI-derived result; `structured_template` must never be presented as
AI-generated work.

**Why separate**: it depends on provider work and configuration, not on fit evaluation, and bundling it
would make M1's diff span two unrelated concerns.

---

## Deferred (not approved for any current milestone)

| Item | Why deferred | Prerequisite |
|---|---|---|
| Served / live preview | Needs containerized runtime + new operational dependency (violates NFR-008) | Separate milestone with justification |
| Arbitrary application synthesis | Generator is template-based by design | Product decision + new architecture |
| Live deployment | No provider integration; `LIVE_BLOCKED` | Operator infrastructure + credentials |
| Live marketplace listing | Fakes only; unverified live | Provider credentials + live testing |
| Live payments | Intentionally blocked | Compliance + explicit authorization |

---

## Sequencing rationale

M1 first because it converts an existing generator from silently approximate to explicitly honest, and
because a fit warning that blocks nothing would repeat the defect being fixed — so the read-only
evaluation and the acknowledgment gate ship together. Its only structural cost is one additive migration.
M1 is deliberately narrow: AI labeling and lifecycle were removed so the diff stays reviewable and the
first PR delivers one coherent change. M2 then supplies the lifecycle that M3 needs, and M4 expands
revision once the rest is stable.
