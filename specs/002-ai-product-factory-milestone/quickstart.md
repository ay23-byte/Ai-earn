# Quickstart Validation Guide — AI Product Factory Milestone

Manual and automated checks proving the milestone's claims. Each step states what it proves.

**Baseline**: `main` `75892e3`, schema v36 → v37 after M1's migration.

---

## 0. Baseline must be green before anything changes

```bash
python3 -m unittest tests.test_product_specifications   # expect 20 tests, OK
python3 -m unittest tests.test_app_generator            # expect 5 tests, OK
```

Proves the reused components still work at the baseline the plan builds on.

---

## 1. Fit evaluation reports the gap (M1)

1. Create a specification whose idea includes both a partially deliverable and an undeliverable
   capability, e.g. *"a coursework portal for students with grading and instructor feedback, that also
   takes card payments"*.
2. `GET …/product-specifications/{id}/fit`

**Expect**
- `template_id` names a real template (likely `online_course_platform`).
- Coursework submission appears as `partially_supported` with a non-empty `missing` naming the absent
  grading/marks model.
- Payments appears as `unsupported` with a non-empty `missing` and **empty** `evidence`.
- `blocking: true`, because **both** states block.
- Every specification requirement appears exactly once, in exactly one of the three states.

Proves FR-005, FR-006, FR-007, FR-009, SC-002, SC-003, SC-009.

---

## 2. Generation is blocked without acknowledgement (M1)

1. With the blocking fit from step 1 (and an approved revision), `POST /factory/jobs`.
2. **Expect** `409` with `code: "fit_acknowledgement_required"`. No job, no package.
3. `POST …/fit/acknowledge` with the exact **blocking** ids (the partially supported one *and* the
   unsupported one), each with its `missing` text.
4. Retry `POST /factory/jobs` → proceeds.
5. Acknowledge only one of the two → `422`.
6. Edit any specification field, then retry → blocked again (`409`).

Proves FR-008, FR-009, SC-011 — including that an edit voids the acknowledgment with no extra logic.

---

## 3. Strict 422 on any field mismatch (M1)

Submit an acknowledgment that differs from the current fit evaluation in exactly one way, one case at a
time:

| Tampering | Expected |
|---|---|
| `missing` text shortened or reworded | `422 fit_acknowledgement_mismatch`, field `missing` |
| `status` changed (`partially_supported` → `unsupported`) | `422`, field `status` |
| one blocking requirement omitted | `422` |
| an extra non-blocking requirement added | `422` |
| unknown extra field in the payload | `422` |

Then, for each case, confirm **nothing was written**: the event table and audit rows are unchanged, and
`POST /factory/jobs` still returns `409`. A failed attempt must never become a usable acknowledgment
later.

Proves FR-008a and the SC-011 atomicity clause.

## 4. The blocking set cannot be partially or over-acknowledged (M1)

`POST …/fit/acknowledge` with a subset (or superset) of the blocking ids, or with one entry's `missing`
text omitted.

**Expect** `422`; nothing written.

Proves the acknowledgment cannot blanket-cover unreviewed requirements and records what the owner was
told was undeliverable.

---

## 5. Fully supported specifications are not gated (M1)

1. Create a specification whose every requirement is deliverable by a template.
2. Approve it and `POST /factory/jobs`.

**Expect** generation proceeds with **no** fit acknowledgment, and `blocking: false`.

Proves FR-009 — the gate does not obstruct the happy path.

*(AI provider/generation-mode labeling moved to the AI-generation reliability milestone and is not
verified by M1.)*

---

## 6. Lifecycle (M2 — not part of M1)

Deferred. When M2 lands, for jobs at each pipeline stage `GET /factory/jobs/{id}/lifecycle` must return
exactly one `state`, map every `_STAGES` value, and reject unknown stages with a diagnostic.
Proves FR-036–FR-038, SC-007, SC-013 — **not verifiable in M1.**

---

## 7. Migration safety (M1)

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

## 8. Preview remains inert (regression)

`GET` the factory preview for a verified package.

**Expect** the response still states it does **not** run generated project code, and no process is
spawned. Proves FR-029–FR-031 and that the milestone did not quietly add execution.

---

## 9. Security regressions

- Second owner cannot read the fit evaluation or acknowledge: `403`.
- Client-supplied owner id in the payload is ignored.
- Acknowledgment for a stale `revision_hash` returns `409`.

Proves FR-039, FR-040, FR-041.

---

## Definition of done per milestone

A milestone is done when its acceptance tests pass, the two baseline suites above still pass unchanged,
`docs/FEATURE_MATRIX.md` reflects any status change with evidence, and `git diff --check` is clean.
