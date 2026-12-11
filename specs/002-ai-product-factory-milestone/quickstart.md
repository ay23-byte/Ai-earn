# Quickstart Validation Guide — AI Product Factory Milestone

Manual and automated checks proving the milestone's claims. Each step states what it proves.

**Baseline**: `main` `5e1c928`, schema v36 → v37 after M1's migration.

---

## 0. Baseline must be green before anything changes

```bash
python3 -m unittest tests.test_product_specifications   # expect 20 tests, OK
python3 -m unittest tests.test_app_generator            # expect 5 tests, OK
```

Proves the reused components still work at the baseline the plan builds on.

---

## 1. Fit evaluation reports the gap (M1)

1. Create a specification whose idea includes a capability no template provides, e.g. *"a coursework
   portal for students that also takes card payments"*.
2. `GET …/product-specifications/{id}/fit`

**Expect**
- `template_id` names a real template (likely `online_course_platform`).
- `requirements` lists coursework as `supported` with route/record evidence.
- Payments appears as `unsupported` with a reason and **empty** `evidence`.
- `blocking: true`.
- Every specification requirement appears exactly once.

Proves FR-005, FR-006, FR-007, SC-002, SC-009.

---

## 2. Generation is blocked without acknowledgement (M1)

1. With the blocking fit from step 1 (and an approved revision), `POST /factory/jobs`.
2. **Expect** `409` with `code: "fit_acknowledgement_required"`. No job, no package.
3. `POST …/fit/acknowledge` with the exact unsupported ids.
4. Retry `POST /factory/jobs` → proceeds.
5. Edit any specification field, then retry → blocked again (`409`).

Proves FR-008, FR-009, SC-011 — including that an edit voids the acknowledgment with no extra logic.

---

## 3. Partial acknowledgements are rejected (M1)

`POST …/fit/acknowledge` with a subset (or superset) of the unsupported ids.

**Expect** `422`; nothing written.

Proves the acknowledgment cannot blanket-cover unreviewed requirements.

---

## 4. AI labeling is truthful (M1)

1. With no configured provider, create a specification.
2. Inspect `generation_method` and `provider`.

**Expect** `structured_template` and `provider.name: "stub"`; the surface does **not** describe the
result as AI-generated.

3. With a configured provider, repeat.

**Expect** `model_structured` and a non-stub provider. Any deterministic output still reports
`structured_template` even when a provider exists.

Proves FR-010, FR-011, SC-012.

---

## 5. Lifecycle derives correctly (M2)

For jobs at each pipeline stage, `GET /factory/jobs/{id}/lifecycle`.

**Expect**
- Exactly one `state` per job.
- `Idea`-stage job without approval → `Draft`; approved but unbuilt → `Approved`; QA passed + package →
  `Ready for Review`; failed QA → `Needs Revision`.
- A job with a stage not in `_STAGES` returns a diagnostic, not a default.

Proves FR-036, FR-037, FR-038, SC-007, SC-013.

---

## 6. Migration safety (M1)

```bash
# fresh
python3 -m ai_earn init --path /tmp/fresh-db        # expect v37
# upgrade path
python3 -m ai_earn init --path /tmp/v36-db          # at v36, populate a specification
# then upgrade to v37
```

**Expect**: all specification rows intact, `fit_acknowledged` accepted, an unknown `event_type` still
rejected, downgrade refused while `fit_acknowledged` rows exist.

Proves the migration is additive and reversible-when-safe.

---

## 7. Preview remains inert (regression)

`GET` the factory preview for a verified package.

**Expect** the response still states it does **not** run generated project code, and no process is
spawned. Proves FR-029–FR-031 and that the milestone did not quietly add execution.

---

## 8. Security regressions

- Second owner cannot read the fit evaluation or acknowledge: `403`.
- Client-supplied owner id in the payload is ignored.
- Acknowledgment for a stale `revision_hash` returns `409`.

Proves FR-039, FR-040, FR-041.

---

## Definition of done per milestone

A milestone is done when its acceptance tests pass, the two baseline suites above still pass unchanged,
`docs/FEATURE_MATRIX.md` reflects any status change with evidence, and `git diff --check` is clean.
