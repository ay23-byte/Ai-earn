# Tasks: Fit Evaluation and Generation Gate

**Input**: Design documents from `/specs/003-fit-evaluation-generation-gate/`
**Prerequisites**: [plan.md](./plan.md), [spec.md](./spec.md), [research.md](./research.md),
[data-model.md](./data-model.md), [contracts/api.md](./contracts/api.md)

**Base**: merged `main` **`59aa6c545ecf4fe93ee040ad21a67652deaf87fc`** (`59aa6c5`), the PR #140 merge.
T001 verifies the integration against that commit.

**Format**: `[ID] [P?] [Story] Description → FR/SC` · `[P]` = parallelizable (different files, no incomplete
dependency)

## Task inventory

This task set is **not** a consecutive `T001–T0NN` sequence. It contains **62 tasks** in two groups:

| Group | Identifiers | Count |
|---|---|---|
| Numbered tasks | `T001`–`T056`, contiguous | **56** |
| Lettered tasks | `T006a`, `T006b`, `T006c`, `T034a`, `T034b`, `T034c` | **6** |
| **Total** | | **62** |

The lettered variants were added when review corrections C1 (adapter contract) and C2 (error-type surface) were
applied. They are sequenced immediately after their parent task and are listed in the phase where they belong —
`T006a–c` in Phase 2, `T034a–c` in Phase 4. Their identifiers are deliberately **not** renumbered, so any
reference to an already-reviewed task stays valid.

**Consequence for review**: there is no `T057`–`T062`. A reference to any identifier in that range is a defect in
the referencing document, not a missing task. The highest numbered task is `T056`; the total is 62.

## Path Conventions

`ai_earn/` for implementation, `tests/` for tests, `specs/003-fit-evaluation-generation-gate/` for these
documents. No new packages, no new runtime dependency (FR-029).

**Tests are not optional** (Constitution VII). Every requirement ships with the test that proves it, and the
gate tests must be shown to fail before the gate exists.

---

## Phase 1: Setup

- [ ] T001 Verify the merged PR #140 integration on the current `main` (expected base `59aa6c5`), asserting
  each of: (a) `ai_earn/migrations/v37.py` exists and `fit_acknowledged` is admitted by the
  `product_specification_events` CHECK; (b) `LATEST_SCHEMA_VERSION == 37` and `migrate_to_v37` is registered in
  `ai_earn/state_storage.py`; (c) `acknowledge_fit` and `fit_acknowledgment` exist with the documented
  signature and `fit_acknowledged` rows round-trip in `ai_earn/product_specifications.py`; (d) the injected
  `fit_evaluator` seam exists and consumes a `list[dict]` per `data-model.md` (C1); (e) `workspace_api.py`
  classifies domain errors by `type(exc).__name__` and does **not** yet map `FitAcknowledgmentMismatch` to 422
  per `contracts/api.md` §5 (C2). Stop and report on any mismatch; never re-implement #140's work
  → FR-029, C1, C2
- [ ] T002 [P] Confirm baseline green: `python3 -m unittest tests.test_product_specifications
  tests.test_app_generator` in `tests/` → NFR constitution VII
- [ ] T003 [P] Pin the archive hash of a fixed approved fixture specification so FR-028/SC-009 can prove
  generation output is unchanged by this feature, in `tests/test_product_fit.py` → FR-028, SC-009

---

## Phase 2: Foundational (blocking prerequisites)

Capability derivation is the source of truth for every classification; nothing else can be built honestly
without it.

- [ ] T004 Implement `template_capability(template_id)` reading `ApplicationTemplate` fields
  (`auth_enabled`, `roles`, `pages`, `record_kinds`, `record_permissions`, `profile`) plus the emitted config
  keys from `build_application_config`, in `ai_earn/product_fit.py` (new) → FR-008, SC-003, data-model FitEvaluation
- [ ] T005 [P] Test: for all 8 templates, capability derivation returns only capabilities present in the
  emitted config and never a hand-maintained list, in `tests/test_product_fit.py` → FR-008, SC-003
- [ ] T006 [P] Test: changing an emitted field (e.g. adding a `record_kind`) changes the derived capability
  with no second list edited, in `tests/test_product_fit.py` → FR-008, SC-003
- [ ] T006a Implement `to_acknowledgment_fit(evaluation)` projecting `FitEvaluation` into the flat
  `list[{requirement_id,status,missing}]` that PR #140's `_normalize_current_fit` consumes, raising
  `FitEvaluationUnavailable` for a non-evaluable evaluation and `FitEvaluationMalformed` for an invalid entry,
  in `ai_earn/product_fit.py` → FR-020, FR-027, data-model C1
- [ ] T006b [P] Test: the adapter round-trips a valid evaluation into the exact shape #140 accepts (verified by
  passing it through `_normalize_current_fit`), preserves order, keeps `supported` entries with empty
  `missing`, and never re-sorts, in `tests/test_product_fit.py` → FR-001, data-model C1
- [ ] T006c [P] Test: the adapter fails closed — non-evaluable evaluation, `None`, non-list, non-dict entry,
  unknown status, and blocking entry with empty `missing` each raise rather than returning a clean list, in
  `tests/test_product_fit.py` → FR-027, SC-005, data-model C1

---

## Phase 3: User Story 1 — the owner is told what cannot be delivered (Priority: P1) 🎯 MVP

**Goal**: every requirement classified honestly, with explicit missing-functionality text.
**Independent test**: a brief exceeding template capability yields an evaluation naming the absent capability.

### Tests for User Story 1

- [ ] T007 [P] [US1] Test: every requirement appears exactly once with exactly one status, in
  `tests/test_product_fit.py` → FR-001, SC-001
- [ ] T008 [P] [US1] Test: `partially_supported` and `unsupported` each carry non-empty `missing` naming absent
  functionality (not a restatement of `reason`), in `tests/test_product_fit.py` → FR-002, SC-002
- [ ] T009 [P] [US1] Test: `supported` requirements carry empty `missing` and non-empty `evidence`; `unsupported`
  carries empty `evidence`, in `tests/test_product_fit.py` → FR-003, FR-008, data-model invariant 3
- [ ] T010 [P] [US1] Test: `blocking` is true iff at least one requirement is `partially_supported` or
  `unsupported`, in `tests/test_product_fit.py` → FR-004
- [ ] T011 [P] [US1] Test: no materiality/priority/severity field exists on any evaluation shape and none can
  exempt a requirement, in `tests/test_product_fit.py` → FR-005
- [ ] T012 [P] [US1] Test: `rationale`, `ai_assumptions` and `unresolved` are populated from selection and
  provenance, in `tests/test_product_fit.py` → FR-006, FR-007
- [ ] T013 [P] [US1] Test: evaluating the same revision twice is byte-identical and alters no selection or
  output, in `tests/test_product_fit.py` → FR-009, SC-008
- [ ] T014 [P] [US1] Test: evaluation binds to the exact `revision_id` and `revision_hash`, in
  `tests/test_product_fit.py` → FR-010

### Implementation for User Story 1

- [ ] T015 [US1] Implement `evaluate_fit(specification, revision, template_id)` returning the `FitEvaluation`
  shape, in `ai_earn/product_fit.py` → FR-001, FR-004, FR-006, data-model FitEvaluation
- [ ] T016 [US1] Emit `missing` text per blocking requirement naming absent functionality, in
  `ai_earn/product_fit.py` → FR-002
- [ ] T017 [US1] Populate `rationale`, `ai_assumptions`, `unresolved` from the revision's selection and
  provenance, in `ai_earn/product_fit.py` → FR-006, FR-007
- [ ] T018 [US1] Set `evaluable: false` for a revision with nothing classifiable and ensure it is never reported
  as `blocking: false` *meaning fully supported*, in `ai_earn/product_fit.py` → FR-027, data-model invariant 6
- [ ] T019 [US1] Expose `GET /product-specifications/{id}/fit`, owner-scoped, per contracts §1, in
  `ai_earn/workspace_api.py` → FR-011
- [ ] T020 [US1] Test: a second owner receives 404 identical to a nonexistent specification, in
  `tests/test_product_specifications.py` → FR-012
- [ ] T021 [US1] Regression test: fit evaluation does not change the pinned archive hash (T003), in
  `tests/test_product_fit.py` → FR-028, SC-009

---

## Phase 4: User Story 2 — generation is impossible until acknowledged (Priority: P1)

**Goal**: the disclosure becomes an enforced control, not a consent screen.
**Independent test**: approve a blocking spec, generate (refused), acknowledge, generate (permitted), edit,
generate (refused again).

### Tests for User Story 2

- [ ] T022 [P] [US2] Test: generation is refused with `fit_acknowledgement_required` for a blocking revision
  with no acknowledgment, in `tests/test_product_specifications.py` → FR-022, FR-023, SC-004
- [ ] T023 [P] [US2] Test: the refusal is distinguishable from a generic validation error (distinct code),
  in `tests/test_product_specifications.py` → FR-023, SC-004
- [ ] T024 [P] [US2] Test: acknowledgment submitted with a stale `revision_id`/`revision_hash` returns 409 and
  writes nothing, in `tests/test_product_specifications.py` → FR-015
- [ ] T025 [P] [US2] Test: field-by-field mismatch returns 422 for altered `missing`, altered `status`, omitted
  id, extra non-blocking id, and unknown extra field, naming each diverging field, in
  `tests/test_product_specifications.py` → FR-015, SC-007
- [ ] T026 [P] [US2] Test: a rejected acknowledgment is atomic — event and audit tables byte-identical before
  and after, in `tests/test_product_specifications.py` → FR-016, SC-007
- [ ] T027 [P] [US2] Test: acknowledgment is idempotent on `operation_key` with no duplicate row, in
  `tests/test_product_specifications.py` → FR-017
- [ ] T028 [P] [US2] Test: editing the specification re-blocks generation because the hash no longer matches, in
  `tests/test_product_specifications.py` → FR-014, FR-021
- [ ] T029 [P] [US2] Test: a fully supported revision generates with no acknowledgment, in
  `tests/test_product_specifications.py` → FR-026, SC-006
- [ ] T030 [P] [US2] Test: the gate refuses a direct factory call that bypasses the API route, in
  `tests/test_product_specifications.py` → FR-025
- [ ] T031 [P] [US2] Test: a stale stored acknowledgment (fit changed after confirmation) is refused with
  `fit_acknowledgement_stale`, in `tests/test_product_specifications.py` → FR-024, SC-005
- [ ] T032 [P] [US2] Test: a second owner cannot acknowledge or read acknowledgment for another's
  specification, in `tests/test_product_specifications.py` → FR-019

### Implementation for User Story 2

- [ ] T033 [US2] Implement `POST /product-specifications/{id}/fit/acknowledge` per contracts §3, in
  `ai_earn/workspace_api.py` → FR-013, FR-015, FR-018
- [ ] T034 [US2] Add narrow error types `FitEvaluationUnavailable`, `FitEvaluationMalformed` and
  `FitRevisionStale` (subclassing `ProductSpecificationError`, so no existing handler is weakened), and raise
  `FitRevisionStale` in place of the plain error for stale revision/hash, in
  `ai_earn/product_specifications.py` → FR-015, FR-020, FR-027, contracts §5
- [ ] T034a [US2] Map all four fit error types by class name **before** the generic
  `ProductSpecificationError` branch — `FitAcknowledgmentMismatch`→422 `fit_acknowledgement_mismatch`,
  `FitEvaluationUnavailable`/`FitEvaluationMalformed`/`FitRevisionStale`→409 with their codes — leaving every
  existing mapping untouched, in `ai_earn/workspace_api.py` → FR-015, FR-027, contracts §5
- [ ] T034b [P] [US2] Test: a strict mismatch returns **422**, not 503 and not 400, proving the fall-through
  defect is fixed; a stale hash returns 409 `fit_revision_stale`; an unavailable evaluation returns 409
  `fit_evaluation_unavailable`; malformed evaluator output returns 409 `fit_evaluation_malformed`, in
  `tests/test_product_specifications.py` → FR-015, FR-020, FR-027, SC-005, SC-007, contracts §5
- [ ] T034c [P] [US2] Test: existing domain-error mappings are unweakened — a generic
  `ProductSpecificationError` still returns 400 `domain_validation` and unaffected resources keep their prior
  codes, in `tests/test_product_specifications.py` → contracts §5 (no regression)
- [ ] T035 [US2] Add the acknowledgment precondition *inside* `_approved_specification_snapshot`, verifying the
  stored `fit_acknowledged` details still match the current evaluation, in `ai_earn/product_factory.py`
  → FR-022, FR-024, FR-025
- [ ] T036 [US2] Emit `fit_acknowledgement_required` / `fit_acknowledgement_stale` /
  `fit_evaluation_unavailable` refusal codes per contracts §4, in `ai_earn/product_factory.py`
  → FR-023, FR-027
- [ ] T037 [US2] Fail closed on any error while determining the current fit or acknowledgment validity, in
  `ai_earn/product_factory.py` → FR-027

---

## Phase 5: User Story 3 — refuse to invent a fit (Priority: P2)

- [ ] T038 [P] [US3] Test: acknowledgment with no evaluation available is refused with an explicit
  "unavailable" outcome, distinct from "mismatched", storing nothing, in
  `tests/test_product_specifications.py` → FR-020, FR-033
- [ ] T039 [P] [US3] Test: generation is refused rather than treated as fully supported when no evaluation is
  available, in `tests/test_product_specifications.py` → FR-020, FR-027
- [ ] T040 [US3] Ensure the service never substitutes a default or stubbed fit when evaluation is unavailable,
  in `ai_earn/product_specifications.py` → FR-020, R4

---

## Phase 6: User Story 4 — fit is provably derived from emitted output (Priority: P2)

- [ ] T041 [P] [US4] Test: for every template, every capability claim traces to a specific emitted
  page/feature/role/record kind, in `tests/test_product_fit.py` → FR-008, SC-003
- [ ] T042 [US4] Ensure no second capability list exists anywhere in the tree (grep-level assertion in test),
  in `tests/test_product_fit.py` → FR-008, SC-003

---

## Phase 7: User Story 5 — a proposal is a proposal (Priority: P3)

- [ ] T043 [P] [US5] Test: with no provider configured, proposal returns `unavailable: true`, `verified: false`,
  empty requirements, and no substituted classification, in `tests/test_product_fit.py` → FR-033, SC-010
- [ ] T044 [P] [US5] Test: a proposal is labelled with provider and generation mode and `verified` is always
  false, in `tests/test_product_fit.py` → FR-031, FR-035
- [ ] T045 [P] [US5] Test: a proposal alone never satisfies the gate; only confirmed fit does, in
  `tests/test_product_specifications.py` → FR-032, FR-034
- [ ] T046 [P] [US5] Test: a proposed classification claiming capability absent from emitted config is rejected
  by the evidence ceiling, in `tests/test_product_fit.py` → FR-008, R3
- [ ] T047 [US5] Implement provider-backed proposal through the existing provider abstraction with bounded
  timeout and schema validation, in `ai_earn/product_fit.py` → FR-031, FR-033, FR-035
- [ ] T048 [US5] Expose `POST /product-specifications/{id}/fit/proposal` per contracts §2, in
  `ai_earn/workspace_api.py` → FR-031

---

## Phase 8: Polish and cross-cutting

- [ ] T049 [P] Test: zero-requirement revision yields `evaluable: false` and a gate refusal, never
  `blocking: false` + generated package, in `tests/test_product_specifications.py` → FR-027, R6
- [ ] T050 [P] Test: `details_json` size limit fails explicitly rather than truncating when a revision has many
  long missing-text entries, in `tests/test_product_specifications.py` → R5, data-model confirmation invariant 4
- [ ] T051 [P] Test: fit evaluation and acknowledgment leave the static preview inert and still reporting its
  mode, in `tests/test_product_specifications.py` → FR-029
- [ ] T052 Run full regression `python3 -m unittest discover -s tests` and record actual results → SC-009
- [ ] T053 Run quality gates: `ruff`, `mypy`, `mypy --strict ai_earn/migrations`, `compileall`,
  `tools.security_check`, `git diff --check` → constitution VII
- [ ] T054 Update `docs/FEATURE_MATRIX.md` rows for product fit and generation gating with real status and
  evidence → constitution VII (documentation)
- [ ] T055 Record the gate and disclosure in `docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md` keeping skips as
  skips → constitution VII
- [ ] T056 Final consistency pass across `spec.md`, `plan.md`, `contracts/api.md`, `data-model.md`, `tasks.md`
  → SC-001..SC-010

---

## Dependencies

```
T001 ─► T004 ─► T005/T006 ─► T006a ─► T006b/T006c
T001 ─► everything (PR #140 must be merged first)

T004 ─► T015 ─► T016 ─► T017 ─► T018 ─► T019 ─► T020
T015 ─► T021 (needs T003 fixture)
T019 ─► T033 (acknowledge route needs the fit surface)
T006a ─► T019 (evaluator wiring) and ─► T033 (acknowledge projection)
T033/T034 ─► T034a ─► T035 ─► T036 ─► T037
T035 ─► T022..T032 (gate tests)
T035 ─► T045 (proposal cannot satisfy gate)
T047 ─► T048
T052 ─► T053 ─► T054 ─► T056
```

**Critical path**: T001 (verify merged #140) → T004 (capability truth) → T015 (evaluation) → T006a (adapter
into #140's shape) → T033/T034/T034a (strict acknowledgment + correct status codes) → T035 (gate inside the
approval path). Nothing in this feature is honest until
capability derives from emitted output, and nothing is enforcing until T035 lands.

**Story independence**: US1 alone delivers the MVP — the owner learns the truth even if no gate ships. US2 is
what makes it a control and must not be split into a separate release (a fit warning that blocks nothing
repeats the defect). US3, US4 and US5 are hardening that can follow without invalidating US1/US2.

## Requirement coverage

M1-relevant FRs: FR-001–FR-012 (evaluation), FR-013–FR-021 (acknowledgment), FR-022–FR-027 (gate),
FR-028–FR-030 (compatibility), FR-031–FR-035 (proposal). SCs: SC-001–SC-010.

### Explicitly out of scope for this feature

| Item | Reason |
|---|---|
| Disclosure and acknowledge UI | Deferred by Clarification 2 — this feature claims *enforced*, not *user-visible in the application* |
| Migration v37 / acknowledgment persistence | Delivered by PR #140 |
| Unified lifecycle (FR-036–038 of 002) | M2 |
| AI provider labelling for *content* (FR-010/011 of 002) | Separate milestone; only proposal labelling is in scope here |
| Served preview, hosting, marketplace, payments | Not approved |
