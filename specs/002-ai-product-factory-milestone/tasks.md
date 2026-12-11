# Tasks: AI Product Factory Milestone

**Baseline**: `main` `5e1c928`, schema v36 | **Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

**Format**: `[ID] [P?] [Story] Description → FR/SC`

`[P]` = parallelizable (different files, no incomplete dependency).

**Tests are not optional here.** This milestone's entire value is that the system stops making
unverified claims, so every requirement ships with the test that proves it.

## Path Conventions

Single-project layout: `ai_earn/` for implementation, `tests/` for tests. No new packages or
dependencies (NFR-008).

---

## Phase 1: Setup

- [ ] T001 Confirm baseline green: `python3 -m unittest tests.test_product_specifications` (20) and `tests.test_app_generator` (5) in `tests/` → NFR-007
- [ ] T002 [P] Confirm `product_specification_events.event_type` CHECK constraint still blocks unknown types in `ai_earn/migrations/v34.py` → research R3
- [ ] T003 [P] Record the archive hash of a fixed approved fixture spec, to prove generation stays byte-identical after M1, in `tests/test_product_fit.py` → FR-020

---

## Phase 2: Foundational (blocking prerequisites)

- [ ] T004 Additive migration v37 widening the `event_type` CHECK to include `fit_acknowledged` in `ai_earn/migrations/v37.py` → FR-008
- [ ] T005 Bump `LATEST_SCHEMA_VERSION` to 37 and register the migration in `ai_earn/state_storage.py` → FR-008
- [ ] T006 [P] Migration test: fresh v1→v37 init, existing v36 upgrade preserves all specification rows, unknown event type still rejected in `tests/test_state_migration.py` → FR-008
- [ ] T007 [P] Migration test: downgrade refused while `fit_acknowledged` rows exist in `tests/test_state_migration.py` → FR-008
- [ ] T008 Derive the template capability table from emitted config (routes, features, roles, records) in `ai_earn/product_fit.py` (new) → FR-005

---

## Phase 3: User Story 1 — Fit evaluation with disclosure (Priority: P1) 🎯 MVP

**Goal**: the user is told exactly which requirements the chosen template can and cannot deliver.
**Independent test**: a brief with an unsupported requirement yields a complete fit evaluation naming it.

- [ ] T009 [P] [US1] Test: every requirement appears exactly once in output in `tests/test_product_fit.py` → FR-005, SC-002
- [ ] T010 [P] [US1] Test: `unsupported` always has empty `evidence` and non-empty `reason` in `tests/test_product_fit.py` → FR-006, SC-003
- [ ] T011 [P] [US1] Test: `blocking` is true iff any requirement is `unsupported` in `tests/test_product_fit.py` → FR-009
- [ ] T012 [US1] Implement `evaluate_fit(specification, template_id)` returning the FitEvaluation shape in `ai_earn/product_fit.py` → FR-005, FR-007
- [ ] T013 [US1] Emit `rationale` stating why the template was selected in `ai_earn/product_fit.py` (depends T012) → FR-004, FR-007
- [ ] T014 [US1] Include `ai_assumptions` and `unresolved` drawn from specification provenance in `ai_earn/product_fit.py` (depends T012) → FR-002, FR-007
- [ ] T015 [US1] Expose `GET /product-specifications/{id}/fit`, owner-scoped, per contracts/api.md §1 in `ai_earn/workspace_api.py` → FR-005, FR-040
- [ ] T016 [US1] API test: a second owner receives 403 on the fit evaluation in `tests/test_product_specifications.py` → FR-039, FR-040
- [ ] T017 [US1] Regression test: fit evaluation does not change the generated archive hash (T003 fixture) in `tests/test_product_fit.py` → FR-020, NFR-003

**Checkpoint**: fit evaluation demonstrable on its own; nothing downstream altered yet.

---

## Phase 4: User Story 2 — Generation gated on acknowledgement (Priority: P1)

**Goal**: generation cannot proceed past unsupported requirements without a hash-bound acknowledgment.
**Independent test**: approve a blocking spec, attempt generation, observe 409, acknowledge, observe success.

- [ ] T018 [P] [US2] Test: generation returns `409 fit_acknowledgement_required` when blocking and unacknowledged in `tests/test_product_specifications.py` → FR-008, FR-009
- [ ] T019 [P] [US2] Test: acknowledgement with a subset or superset of unsupported ids returns 422 in `tests/test_product_specifications.py` → FR-008
- [ ] T020 [US2] Implement `acknowledge_fit` writing a `fit_acknowledged` event bound to `content_hash`, idempotent on `operation_key`, in `ai_earn/product_specifications.py` → FR-008, FR-042
- [ ] T021 [US2] Expose `POST /product-specifications/{id}/fit/acknowledge` per contracts/api.md §2 in `ai_earn/workspace_api.py` → FR-008
- [ ] T022 [US2] Add the acknowledgement precondition *inside* the existing hash-verification gate, not as a parallel check, in `ai_earn/product_factory.py` → FR-008, FR-015
- [ ] T023 [US2] Test: editing the specification after acknowledgement re-blocks generation because the hash no longer matches in `tests/test_product_specifications.py` → FR-008, FR-013, SC-011

**Checkpoint**: SC-011 satisfied; US1 + US2 together form the complete MVP slice.

---

## Phase 5: User Story 3 — Truthful AI labeling (Priority: P2)

**Goal**: real provider assistance is distinguishable from deterministic generation everywhere.
**Independent test**: with no provider, output reports `structured_template` + stub and is not described as AI-generated.

- [ ] T024 [P] [US3] Test: stub provider yields `generation_method=structured_template` and stub provider info in `tests/test_product_specifications.py` → FR-011, SC-012
- [ ] T025 [P] [US3] Test: a configured provider yields `model_structured` and non-stub provider info in `tests/test_product_specifications.py` → FR-010, SC-012
- [ ] T026 [US3] Include `generation_method` and `provider` blocks in specification responses per contracts/api.md §5 in `ai_earn/workspace_api.py` → FR-010
- [ ] T027 [US3] Carry the authoring mode through into the package/QA report in `ai_earn/product_factory.py` → FR-010, FR-019

---

## Phase 6: User Story 4 — Derived product lifecycle (Priority: P2)

**Goal**: one honest lifecycle state per product, derived without a schema change.
**Independent test**: jobs at each pipeline stage report the expected single state.

- [ ] T028 [P] [US4] Test: exhaustive mapping over every value in `_STAGES` in `tests/test_product_lifecycle.py` → FR-036, SC-007
- [ ] T029 [P] [US4] Test: an unknown stage returns a diagnostic instead of a default state in `tests/test_product_lifecycle.py` → FR-036
- [ ] T030 [P] [US4] Test: `Published` is unreachable without package-bound approval in `tests/test_product_lifecycle.py` → FR-037
- [ ] T031 [US4] Implement `derive_lifecycle(stage, approval, qa, package)` in `ai_earn/product_lifecycle.py` (new) → FR-036
- [ ] T032 [US4] Expose `GET /factory/jobs/{id}/lifecycle`, owner-scoped, per contracts/api.md §3 in `ai_earn/workspace_api.py` → FR-036, FR-038
- [ ] T033 [US4] Assert no new column or migration was required for lifecycle, per data-model.md in `tests/test_product_lifecycle.py` → SC-013

---

## Phase 7: Polish & cross-cutting

- [ ] T034 [P] Update rows C6/C16/C17 with evidence and dates in `docs/FEATURE_MATRIX.md` → SC-010
- [ ] T035 [P] Update `docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md` with new checks and their real status, keeping skips as skips in `docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md` → SC-004, SC-010
- [ ] T036 Run `git diff --check`, `ruff`, `mypy`, `compileall`, `tools.security_check` for CI parity in `.github/workflows/tests.yml` → NFR-007
- [ ] T037 Verify the preview contract is unchanged — no generated code executed, mode still reported — in `tests/test_product_specifications.py` → FR-029, FR-030, FR-031
- [ ] T038 Final consistency pass across `spec.md`, `plan.md`, `contracts/api.md`, `data-model.md` and `tasks.md` in `specs/002-ai-product-factory-milestone/` → SC-010

---

## Dependencies

```
T001 → T004 → T005 → T006 / T007
T008 → T012 → T013 → T014 → T015 → T016
T012 → T017 (needs T003 fixture)
T018 → T020 → T021 → T022 → T023   (T020 requires T004/T005)
T024 / T025 → T026 → T027
T028 / T029 / T030 → T031 → T032 → T033
```

**Critical path**: T004 (migration) blocks all of Phase 4. Phase 3 could technically ship alone as a
read-only warning, but a warning that blocks nothing would repeat the very defect this milestone fixes —
so **Phase 3 and Phase 4 merge together** as the M1 vertical slice.

## Explicitly not tasked

Served/live preview, arbitrary application synthesis, hosting, marketplace publishing, live payments.
These have no tasks because they are not approved for this milestone; see the deferred table in
[milestones.md](./milestones.md).

---

## Coverage of requirements with no implementation task

22 of the 45 functional requirements need **no new task**, because they are already implemented and
verified at `main` `5e1c928`. This milestone's job for them is to not regress them. Each is guarded by an
existing test that must keep passing, and T001 plus T037 in Phase 7 re-confirm the pair of suites that
cover them.

| Requirement | Already satisfied by | Guarding evidence |
|---|---|---|
| FR-001, FR-002, FR-003 | `product_specifications.py` create + provenance + completeness | `tests.test_product_specifications` |
| FR-012, FR-013, FR-014, FR-015 | exact-revision approval, append-only revisions, hash verification | `test_factory_job_requires_exact_current_approved_revision`, stale-revision tests |
| FR-016, FR-017, FR-018 | `app_generator/` eight templates; manifest + docs packaging | `tests.test_app_generator`, factory lifecycle test |
| FR-021, FR-022 | declared limits; secret/placeholder scans | factory packaging tests |
| FR-023, FR-024, FR-025, FR-026, FR-027, FR-028 | `product_qa.py` enumerated checks, `unverified` honesty, approval gate, safe repair | factory QA tests |
| FR-032, FR-033 | exact-diff repair approval; version history | `test_allowlisted_repair_requires_approval_of_exact_diff_and_retests_package` |
| FR-034, FR-035 | integrity-verified export; stale-approval refusal | factory lifecycle, deployment engine tests |
| FR-041, FR-043, FR-044, FR-045 | no host execution; emergency stop; deletion purge; AI distrust | existing security and deletion tests |

**Success criteria with no dedicated task** (SC-001, SC-005, SC-006, SC-008, SC-009) are met by the
combination of existing behaviour and this milestone's tasks; SC-001 in particular is the end-to-end
outcome of M3 and cannot be task-scoped until M3 is approved.

If any guarding test fails during implementation, the fix belongs in that milestone's PR — silent
removal of a guard is not an acceptable resolution.
