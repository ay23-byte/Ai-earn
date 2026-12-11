# Milestones — AI Product Factory

Each milestone is one reviewable PR with its own tests. Ordered so the first delivers user value before
any structural change. **None assume unsupported capabilities.**

---

## M1 — Honest fit evaluation + acknowledgement gate (first vertical slice)

**Goal**: tell the user what the generator can actually deliver for their brief.

**Scope**: new `ai_earn/product_fit.py` mapping each approved requirement to
`implemented | approximated | unsupported` against template capability; surface in specification
response and QA/package report.

**Touches**: `product_fit.py` (new), `product_specifications.py` (read-only call), `product_factory.py`
(include in report), `workspace_api.py` (return field), tests.

**Dependencies**: one additive migration (v37) widening `product_specification_events.event_type` to
allow `fit_acknowledged` — the event table enumerates allowed types, so the acknowledgment cannot be
persisted without it (research R3). No new package, no generated-code execution, no change to generation
output.

**Acceptance**:
- A requirement with no template support is labeled `unsupported` with a reason (SC-003, SC-009).
- Every approved requirement appears in the report exactly once (SC-002).
- A student-management-style brief reports `online_course_platform` plus an explicit rationale.
- Existing 20 specification tests and 5 generator tests still pass unchanged.

**Tests**: unit tests per requirement kind; a regression test asserting no requirement is silently
dropped; a test asserting no near-match substitution occurs without a stated rationale.

**Risk**: mislabeling a supported requirement as unsupported (over-refusal). Mitigate with a capability
table derived from each template's emitted routes/features, not hand-written guesses, and default to
`partially_supported` when the signal is ambiguous — only a clear absence is `unsupported`.

---

## M2 — Unified product lifecycle

**Goal**: one enumerated state per product, with testable transitions and history.

**Scope**: new `ai_earn/product_lifecycle.py`; additive migration if persistence is required;
transition records with actor/time/from/to/reason; derive existing `_STAGES` into the new states
without breaking current bindings.

**Acceptance**:
- Exactly one state per product (SC-007).
- Illegal transitions rejected and recorded.
- History survives restart; reopening shows the true state (FR-033).
- A prepared deployment/listing handoff never sets a state implying publication (FR-032).

**Risk**: migration of in-flight products. Mitigate: additive table, backfill from existing columns,
no destructive migration.

---

## M3 — Coherent single journey

**Goal**: the specified experience works end to end without developer intervention.

**Scope**: API + dashboard wiring so idea → spec → approve → generate → QA → preview → export is one
flow; surface fit report at approval time.

**Acceptance**: SC-001 completed on Linux by a user following only the UI; NFR-001 satisfied.

**Risk**: dashboard scope creep. Limit to wiring existing panels, not redesign.

---

## M4 — Revision as reviewable change set

**Goal**: general user-requested revisions, not only allow-listed repairs.

**Scope**: extend the exact-diff approval pattern already used by `apply_safe_repair` to
user-requested spec revisions; reapproval + retest on apply.

**Acceptance**: FR-027/FR-028; prior versions retrievable; rejected change alters nothing.

**Risk**: broadening execution surface. Mitigate: revisions remain data/spec changes applied to
generated files by the existing generator, never arbitrary patching.

---

## Deferred (explicitly not in this milestone)

| Item | Why deferred | Prerequisite |
|---|---|---|
| Served live preview | Needs containerized runtime + new operational dependency (violates NFR-008) | Separate milestone with justification |
| Arbitrary application synthesis | Generator is template-based by design | Product decision + new architecture |
| Live deployment | No provider integration; `LIVE_BLOCKED` | Operator infrastructure + credentials |
| Live marketplace listing | Fakes only; unverified live | Provider credentials + live testing |
| Live payments | Intentionally blocked | Compliance + explicit authorization |

---

## Sequencing rationale

M1 first because it converts an existing generator from silently approximate to explicitly honest, and
because a fit warning that blocks nothing would repeat the defect being fixed — so the read-only
evaluation (Phase 3) and the acknowledgement gate (Phase 4) ship together. Its only structural cost is
one additive migration; it adds no package, no execution surface, and does not change generated output
(a regression test pins the archive hash). M2 second because the
lifecycle is what makes M3 possible. M3 then delivers the end-to-end story. M4 expands revision only
after the rest is stable. Deferred items are gated on decisions this milestone does not make.
