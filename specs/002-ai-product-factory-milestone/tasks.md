# Tasks: AI Product Factory Milestone — M1

**Baseline**: `main` `75892e3` (PR #136 merged), schema v36 | **Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

**Format**: `[ID] [P?] [Story] Description → FR/SC`  · `[P]` = parallelizable (different files, no incomplete dependency)

## M1 scope (fixed by decision)

M1 delivers **only**:

1. Honest template-fit evaluation.
2. Supported / partially supported / unsupported requirement reporting.
3. Revision-bound fit acknowledgment covering **both** blocking states.
4. Additive migration v37.
5. Generation gating.
6. Tests, auditability, compatibility.

**Not in M1**: AI provider labeling (later AI-generation reliability milestone), unified lifecycle (M2),
served preview, arbitrary synthesis, hosting, marketplace, payments.

**Tests are not optional.** The milestone exists so the system stops making unverified claims; every
requirement ships with the test that proves it.

## Path Conventions

`ai_earn/` for implementation, `tests/` for tests, `docs/` for the evidence record. No new packages
(NFR-008).

---

## Phase 1: Setup

- [ ] T001 Confirm baseline green before any change: `python3 -m unittest tests.test_product_specifications` (20) and `tests.test_app_generator` (5) in `tests/` → NFR-007
- [ ] T002 [P] Confirm the `event_type` CHECK constraint enumerates allowed types and therefore rejects a new one, in `ai_earn/migrations/v34.py` → FR-008
- [ ] T003 [P] Pin the archive hash of a fixed approved fixture specification, to prove generation output is unchanged by M1, in `tests/test_product_fit.py` → FR-020

---

## Phase 2: Foundational — migration v37 (blocking)

- [ ] T004 Add migration v37 widening `product_specification_events.event_type` to include `fit_acknowledged` in `ai_earn/migrations/v37.py`, following the existing rebuild convention demonstrated by `ai_earn/migrations/v35.py` (rename the old table, recreate with the widened CHECK, copy rows, drop the old table) → FR-008
- [ ] T005 Register v37 and bump `LATEST_SCHEMA_VERSION` to 37 in `ai_earn/state_storage.py` → FR-008
- [ ] T006 [P] Test: fresh v1→v37 database creation succeeds and is integrity-clean in `tests/test_state_migration.py` → FR-008
- [ ] T007 [P] Test: upgrade from every supported previous schema version to v37 preserves all specification, revision and event rows in `tests/test_state_migration.py` → FR-008
- [ ] T008 [P] Test: an unknown `event_type` is still rejected after v37 (the constraint is widened, not removed) in `tests/test_state_migration.py` → FR-008
- [ ] T009 [P] Test: `fit_acknowledged` event persists and is retrievable with its `content_hash`, `operation_key` and `details_json` in `tests/test_state_migration.py` → FR-008, FR-042
- [ ] T010 [P] Test: downgrade is refused while `fit_acknowledged` rows exist, and succeeds when none do, in `tests/test_state_migration.py` → FR-008
- [ ] T011 [P] Test: backup-then-restore around the v37 upgrade leaves data intact (recovery consideration) in `tests/test_state_migration.py` → FR-008

---

## Phase 3: User Story 1 — Fit evaluation with disclosure (Priority: P1) 🎯

**Goal**: the user is told exactly which requirements the template can deliver, partially deliver, or cannot deliver at all.
**Independent test**: a brief with a partially supported requirement yields a fit evaluation naming the missing functionality.

- [ ] T012 [P] [US1] Test: every requirement appears exactly once, classified into one of the three states, in `tests/test_product_fit.py` → FR-005, SC-002
- [ ] T013 [P] [US1] Test: `partially_supported` and `unsupported` each carry a non-empty `missing` description of what cannot be delivered, in `tests/test_product_fit.py` → FR-005, FR-008, SC-003
- [ ] T014 [P] [US1] Test: `blocking` is true iff at least one requirement is `partially_supported` or `unsupported`, in `tests/test_product_fit.py` → FR-009, SC-011
- [ ] T015 [P] [US1] Test: no materiality heuristic can exempt a partially supported or unsupported requirement, in `tests/test_product_fit.py` → FR-009
- [ ] T016 [US1] Derive the template capability table from each template's emitted config (routes, features, roles, record kinds) in `ai_earn/product_fit.py` (new) → FR-005
- [ ] T017 [US1] Implement `evaluate_fit(specification, template_id)` returning the FitEvaluation shape per data-model.md in `ai_earn/product_fit.py` → FR-005, FR-007
- [ ] T018 [US1] Emit `missing` text for each partially supported and unsupported requirement, in `ai_earn/product_fit.py` → FR-008
- [ ] T019 [US1] Emit `rationale` explaining why the template was selected, in `ai_earn/product_fit.py` → FR-004, FR-007
- [ ] T020 [US1] Include `ai_assumptions` and `unresolved` drawn from specification provenance, in `ai_earn/product_fit.py` → FR-002, FR-007
- [ ] T021 [US1] Expose `GET /product-specifications/{id}/fit`, owner-scoped, per contracts/api.md §1 in `ai_earn/workspace_api.py` → FR-005, FR-040
- [ ] T022 [US1] API test: a second owner receives 403 on the fit evaluation, in `tests/test_product_specifications.py` → FR-039, FR-040
- [ ] T023 [US1] Regression test: fit evaluation does not change the generated archive hash (T003 fixture), in `tests/test_product_fit.py` → FR-020, NFR-003

---

## Phase 4: User Story 3 — Generation gated on acknowledgment (Priority: P1)

**Goal**: generation cannot proceed while any partially supported or unsupported requirement is unacknowledged.
**Independent test**: approve a blocking spec, attempt generation (409), acknowledge, retry (success), edit, retry (409 again).

- [ ] T024 [P] [US3] Test: generation returns `409 fit_acknowledgement_required` when any requirement is partially supported or unsupported and unacknowledged, in `tests/test_product_specifications.py` → FR-008, FR-009
- [ ] T025 [P] [US3] Test: acknowledgment submitted with a stale `revision_id` or `revision_hash` returns 409 and writes nothing, in `tests/test_product_specifications.py` → FR-008
- [ ] T026 [P] [US3] Test: field-by-field mismatch is rejected with 422 — altered `missing` text, altered `status`, extra or missing id, and an unknown extra field each return `422` naming the diverging field, in `tests/test_product_specifications.py` → FR-008a, SC-011
- [ ] T026a [P] [US3] Test: a rejected acknowledgment is atomic — the event table and audit rows are byte-identical before and after the 422, and generation remains blocked, in `tests/test_product_specifications.py` → FR-008a, SC-011
- [ ] T027 [US3] Implement `acknowledge_fit`: validate ids, statuses and `missing` text against the current fit evaluation inside the write transaction, roll back on any mismatch, then write a `fit_acknowledged` event bound to `content_hash`, idempotent on `operation_key`, in `ai_earn/product_specifications.py` → FR-008, FR-008a, FR-042
- [ ] T028 [US3] Expose `POST /product-specifications/{id}/fit/acknowledge` per contracts/api.md §2 in `ai_earn/workspace_api.py` → FR-008
- [ ] T029 [US3] Add the acknowledgment precondition *inside* the existing hash-verification gate, never as a parallel check, requiring a stored `fit_acknowledged` event whose `details_json` still matches the current fit evaluation, in `ai_earn/product_factory.py` → FR-008, FR-008a, FR-015
- [ ] T030 [US3] Test: editing the specification after acknowledgment re-blocks generation because the hash no longer matches, in `tests/test_product_specifications.py` → FR-008, FR-013, SC-011
- [ ] T031 [US3] Test: a fully `supported` specification generates with no fit acknowledgment required, in `tests/test_product_specifications.py` → FR-009

**Checkpoint**: Phases 3 and 4 together are the M1 vertical slice. They must merge together — a fit
warning that blocks nothing would repeat the defect being fixed.

---

## Phase 5: Polish, auditability and compatibility

- [ ] T032 [P] Update rows C6/C17 with M1 evidence and dates in `docs/FEATURE_MATRIX.md` → SC-010
- [ ] T033 [P] Record the new checks and their real status in `docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md`, keeping skips as skips, in `docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md` → SC-004, SC-010
- [ ] T034 Verify backup/restore drill around v37 is documented as rehearsable in `docs/BACKUP_AND_RECOVERY.md` → FR-008
- [ ] T035 Regression: the static preview still executes no generated code and still reports its mode, in `tests/test_product_specifications.py` → FR-029, FR-030, FR-031
- [ ] T036 Run CI parity gates — `git diff --check`, `ruff`, `mypy`, `compileall`, `tools.security_check` — per `.github/workflows/tests.yml` → NFR-007
- [ ] T037 Confirm no schema change beyond v37 and no new dependency, in `specs/002-ai-product-factory-milestone/data-model.md` → NFR-008
- [ ] T038 Final consistency pass across `spec.md`, `plan.md`, `contracts/api.md`, `data-model.md` and `tasks.md` in `specs/002-ai-product-factory-milestone/` → SC-010

---

## Dependencies

```
T001 → T002 → T004 → T005 → T006..T011
T005 → T027 (acknowledgment needs the widened constraint)
T016 → T017 → T018 → T019 → T020 → T021 → T022
T017 → T023 (needs T003 fixture)
T024 → T027 (strict validation, rollback on mismatch) → T028 → T029 → T030 / T031
T026 / T026a guard T027
T029 → T037
```

**Critical path**: T004 (migration v37) blocks acknowledgment persistence, which blocks the generation
gate. Nothing in M1 ships until v37 is correct, because the gate cannot store its own evidence.

---

## Requirement coverage

M1 tasks implement or directly exercise the following: FR-002, FR-004, FR-005, FR-006, FR-007, FR-008,
FR-008a, FR-009, FR-013, FR-015, FR-020, FR-029–FR-031 (regression), FR-039, FR-040, FR-042, plus SC-002, SC-003,
SC-004, SC-010, SC-011.

### Deferred with their owning milestone

| Requirement / criterion | Deferred to | Reason |
|---|---|---|
| FR-010, FR-011, SC-012 (AI provider + generation-mode labeling) | AI-generation reliability milestone | Depends on provider work, not on fit evaluation |
| FR-036, FR-037, FR-038, SC-007, SC-013 (unified lifecycle) | M2 | Structural; independent of M1 |
| FR-032, FR-033 (revision as reviewable change set) | M4 | Extends existing repair approval |
| Served live preview, arbitrary synthesis, hosting, marketplace, payments | Not approved | See [milestones.md](./milestones.md) |

### Already implemented — no new task, must not regress

These 26 requirements are satisfied at `main` `75892e3` and are guarded by existing tests. T001 and T035
re-confirm the suites that cover them. Silently deleting a guard is not an acceptable resolution for a
failing test.

| Requirement | Guarding evidence |
|---|---|
| FR-001, FR-002, FR-003 | `tests.test_product_specifications` |
| FR-012, FR-013, FR-014, FR-015 | exact-revision approval and stale-revision tests |
| FR-016, FR-017, FR-018 | `tests.test_app_generator`, factory lifecycle test |
| FR-019, FR-021, FR-022 | factory packaging and secret-scan tests |
| FR-023, FR-024, FR-025, FR-026, FR-027, FR-028 | factory QA tests, `test_allowlisted_repair_requires_approval_of_exact_diff_and_retests_package` |
| FR-034, FR-035 | factory lifecycle, deployment engine tests |
| FR-041, FR-043, FR-044, FR-045 | existing security, emergency-stop and deletion tests |

SC-001, SC-005, SC-006, SC-008 and SC-009 are satisfied by a combination of existing behaviour and M1
tasks; SC-001 is the end-to-end outcome and cannot be task-scoped until M3 is approved.
