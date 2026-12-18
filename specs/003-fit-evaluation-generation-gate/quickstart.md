# Quickstart: Fit Evaluation and Generation Gate

**Feature**: 003-fit-evaluation-generation-gate | **Date**: 2026-12-11

How to verify each user story by hand after implementation. These are the checks a reviewer runs; the
automated suite asserts the same properties.

## 0. Preconditions

- Base is merged `main` **with PR #140 merged**. Without v37 and the `fit_acknowledged` event type, the
  acknowledgment route cannot store anything and steps 3–6 will fail for the right reason: the dependency is
  missing, not the feature.
- Baseline is green before any change:
  `python3 -m unittest tests.test_product_specifications tests.test_app_generator`.

## 1. The owner is told what cannot be delivered (US1)

1. Create a specification for a subscription product that asks for **per-seat billing** and **email
   delivery** — neither is emitted by any template.
2. Approve it.
3. `GET /product-specifications/{id}/fit`.

**Expect**: every requirement appears exactly once, each with exactly one status. The two gap requirements are
`partially_supported`/`unsupported` with **non-empty `missing` text naming the absent capability**, and empty
`evidence` where nothing matches. Requirements the template genuinely emits are `supported` with empty
`missing`.

**Verify determinism**: call it twice and diff the bodies — byte-identical (SC-008).

**Verify non-disclosure**: call it as a second owner. Expect `404`, identical to a nonexistent id (FR-012).

## 2. The gate actually refuses (US2)

1. With that approved, blocking specification, request a factory job the normal way.
2. **Expect** refusal with `code: "fit_acknowledgement_required"` — not a generic validation error, and no job
   row created.
3. Confirm no partial artifact was produced.

**Verify it is not bypassable**: call the factory path directly rather than through the API and confirm it
refuses identically (FR-025). If it succeeds, the check was placed beside the gate rather than inside it.

## 3. Acknowledging permits generation (US2)

1. Take the exact `blocking_requirements` from the fit evaluation.
2. `POST /product-specifications/{id}/fit/acknowledge` with those values, `confirmed: true`, and an
   `operation_key`.
3. **Expect** `201`, a stored `fit_acknowledged` event, and an audit row.
4. Retry the factory job — **expect** success.

**Verify idempotency**: repeat the same POST with the same `operation_key`. Expect `200` and exactly one
event row (FR-017).

## 4. Any edit re-blocks generation (US2)

1. Edit any specification content field and commit the revision.
2. Retry the factory job.

**Expect** refusal, because the revision hash changed and the prior acknowledgment is bound to the old hash
(FR-014). No explicit invalidation step should be observable.

**Verify** the old acknowledgment is still readable against the old revision and cannot be transferred to the
new one.

## 5. Strict mismatch is refused atomically (US2)

Submit an acknowledgment that differs from the current fit in exactly one way, one case at a time:

| Tampering | Expect |
|---|---|
| `missing` text shortened or reworded | `422`, field `missing` |
| `status` changed (`partially_supported` → `unsupported`) | `422`, field `status` |
| one blocking requirement omitted | `422` |
| an extra non-blocking requirement added | `422` |
| unknown extra field | `422` |

For each case confirm **nothing was written** — the event and audit tables are unchanged and the factory still
refuses. A failed attempt must never become usable later.

## 6. Fully supported specifications are not gated (US2)

1. Create and approve a specification whose requirements the template fully satisfies.
2. `GET …/fit` — expect `blocking: false`, no `missing` text anywhere.
3. Request a factory job with **no** acknowledgment.

**Expect** success (FR-026). Then confirm the generated archive is unchanged from the same input before the
feature (FR-028, SC-009).

## 7. The system refuses to invent a fit (US3)

1. Attempt an acknowledgment where no evaluation is available.
2. **Expect** an explicit unavailable outcome, distinct from a mismatch, with nothing stored.
3. Attempt generation. **Expect** refusal, not silent success.

## 8. Capability claims trace to emitted config (US4)

1. Change something the generator emits for a template (for example add a `record_kind`).
2. Re-evaluate a specification using that template.

**Expect** the evaluation to reflect the change with **no second list edited** (SC-003). If a hand-maintained
capability table had to be updated, FR-008 is violated.

## 9. A proposal is a proposal (US5)

1. With **no** provider configured, `POST …/fit/proposal`.
2. **Expect** `unavailable: true`, `verified: false`, and **empty** requirements — no substituted
   classification (FR-033).
3. With a provider configured, request a proposal.
4. **Expect** `verified: false` with `provider` and `generation_mode` named.
5. Attempt generation using the proposal without confirming it. **Expect** refusal (FR-034).
6. Craft a proposal that claims an unevidenced capability if the provider path allows it; **expect** the
   evidence ceiling to reject it (R3).

## 10. Zero requirements is not "fully supported" (R6)

1. Construct a revision with no classifiable requirements.
2. Request the fit evaluation and then a factory job.

**Expect** `evaluable: false` on the evaluation and a refusal — not `blocking: false` and a generated
package.

## Definition of done

- All ten sections behave as described.
- Full suite green: `python3 -m unittest discover -s tests`.
- `ruff`, `mypy`, `mypy --strict ai_earn/migrations`, `compileall`, `tools.security_check`, `git diff --check`
  all pass.
- No test weakened, skipped, or rewritten to obtain green.
- Generated output for a pinned specification is unchanged (SC-009).
