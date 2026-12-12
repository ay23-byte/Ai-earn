# Research: Fit Evaluation and Generation Gate

**Feature**: 003-fit-evaluation-generation-gate | **Date**: 2026-12-11 | **Base**: `main` `59aa6c5`

Phase 0 decisions. Each records the question, the decision, the evidence from the repository, and what was
rejected. This file resolves everything the plan marked unresolved; nothing here is marked
NEEDS CLARIFICATION.

---

## R1. What capability data is actually available to classify against?

**Question**: Can capability be read from a real source, or must it be invented?

**Decision**: Derive from `ApplicationTemplate` via `get_template(template_id)` and
`build_application_config(specification)`, both already in the tree.

**Evidence**:
- `ai_earn/app_generator/templates.py:28` defines `ApplicationTemplate` with `auth_enabled`, `default_role`,
  `roles`, `pages`, `record_kinds`, `record_permissions`, `profile`. There are exactly 8:
  `business_website`, `professional_portfolio`, `saas_landing_page`, `admin_dashboard`,
  `online_course_platform`, `ecommerce_storefront`, `customer_portal`, `subscription_saas`.
- `ai_earn/app_generator/selection.py:41` `build_application_config` selects the template and emits a config
  whose keys were observed empirically: `allow_signup_default`, `auth_enabled`, `customer_problem`,
  `default_role`, `features`, `home_after_login`, `id`, `name`, `pages`, `profile`, `record_kinds`,
  `record_permissions`, `roles`, `seed_records`, `site_description`, `site_title`, `summary`,
  `support_email`, `target_audience`, `technology`, `template_name`.
- Concretely, `business_website` has `roles=('visitor',)`, `record_kinds=()`, `auth_enabled=False`, and four
  pages (`/`, `/services`, `/about`, `/contact`); `subscription_saas` has `roles=('admin','member')`,
  `record_kinds=('workspace_item','plan_preference')`, `auth_enabled=True`.

**Consequence**: capability means emitted routes/pages, emitted features, roles, record kinds, and auth. A
requirement for payments, per-seat billing, or email delivery maps to none of these and must classify
blocking rather than being rounded up to the nearest page type.

**Rejected**: a hand-written capability table per template — directly forbidden by FR-008 and SC-003, and the
mechanism by which the current silent mapping drifts.

**Correction found during implementation (2026-12-11)**: R1 as written is incomplete, and implementing it
literally produced false gaps. Two surfaces are emitted for *every* template and are not visible in the
per-template capability data above:

- **A JSON API layer.** `ai_earn/app_generator/api.py` always emits `app/api.py` and `app/security.py`, and
  `runtime/api.py` serves `/api/health`, `/api/me`, `/api/contact`, `/api/auth/*`, `/api/catalog` and
  `/api/records`. Requirements asking for authenticated endpoints are therefore deliverable.
- **Accessible page markup.** `ai_earn/app_generator/runtime/frontend.py` and `components.py` emit labelled
  inputs, `role="status"` / `aria-live` regions, `role="alert"` notices and labelled navigation.

A first implementation listed "API" and "accessibility" as never-delivered families and claimed
`unsupported` for both, which would have marked *every* approvable specification as blocking even when its
requirements were genuinely met. That is the opposite failure from overstating support, but it still gives the
owner a false statement about their product, and it would have made FR-026/SC-006 (a fully supported revision
generates with no acknowledgment) unreachable.

`emitted_surfaces()` in `ai_earn/product_fit.py` therefore derives these two surfaces by building a throwaway
package with `ApplicationGenerator` and inspecting the emitted files, so the claim stays anchored to what the
generator really produces rather than to an assertion in this document. Verified at implementation time:
`api_layer=True`, `accessible_markup=True`. The same check showed explicit **empty-state screens are not
emitted**, so a requirement asking for both success/failure *and* empty states classifies
`partially_supported` rather than `supported`.

**Second correction: the selection probe must carry the fields selection reads.** The first implementation
resolved the template by passing a stripped dict (`product_name`, `description`, `features=[]`) to
`build_application_config`. `select_template` reads `product_category`, `user_roles`, `acceptance_criteria`,
`user_journeys`, `page_navigation` and `features`, so with those absent every specification fell through to
the fallback `business_website` — and every requirement then classified `unsupported` for a template the
generator would never have chosen. `_selection_probe()` now passes exactly those fields, converted the way the
selector expects to read them. Consequence for review: a fit evaluation is only meaningful if it names the
template the real generator would select, so the probe is part of the contract, not an implementation detail.

---

## R2. Where exactly does the gate belong?

**Question**: Insert the acknowledgment check inside the existing gate, or alongside it?

**Decision**: Inside `ProductFactory._approved_specification_snapshot` in
`ai_earn/product_factory.py`, immediately after the existing `revision_approved` check.

**Evidence**: the method already performs, in order: revision payload parse, `calculated_hash` vs
`revision["content_hash"]` via `hmac.compare_digest`, `validate_specification(model)["can_approve"]`, then a
query for the latest `revision_approved`/`revision_rejected` event whose `content_hash` matches
`expected_hash`. This is a single choke point: every approved-specification build path passes through it.

**Consequence**: a caller that reaches the generator by another route still cannot bypass the acknowledgment,
because the check lives where approval is already proved. FR-025 becomes structurally true rather than
conventionally true.

**Rejected**: a check in `create_job` or in the API layer — both are bypassable by an internal caller, and both
would make approval and acknowledgment separately satisfiable.

---

## R3. How do AI proposals coexist with the evidence requirement?

**Question**: FR-008 says capability must derive from emitted config; FR-031 allows an AI proposal. Do these
contradict?

**Decision**: The evidence bound is a **ceiling**, applied to every classification source including AI. A
proposal may choose among classifications *within* what emitted configuration supports; it may never assert a
capability the configuration does not contain.

**Evidence**: `build_application_config` already contains the honest precedent — unsupported technology hints
are recorded for review but "never executed", and the config carries `technology` alongside a selection
reason. The codebase's existing pattern is to disclose rather than to pretend.

**Consequence**: a malicious or hallucinating provider cannot unlock a gate or over-claim delivery. Its worst
case is a conservative-to-permissive re-ranking among genuinely emitted capabilities, which the owner then
confirms.

**Rejected**: letting AI override the evidence bound — would make FR-008 unenforceable and let an untrusted
value authorise generation, contradicting Principle V.

---

## R4. How does an unconfigured provider behave?

**Question**: what happens when no AI provider is configured?

**Decision**: Report the proposal as explicitly **unavailable**; never fall back to the stub and present it as
an AI classification.

**Evidence**: `ai_earn/ai_api.py:61` currently does
`provider = config.get("provider", "stub") if config.get("configured") else "stub"` — i.e. the stub is
silently substituted when unconfigured. That behaviour is acceptable for draft text (it is labelled
`draft_unverified`) but it is not acceptable for a capability classification, because the owner would be told
that "the AI said your feature is supported" when in fact a heuristic did.

**Consequence**: FR-033 and SC-010 are testable as a negative assertion: with no provider configured, the
proposal outcome is unavailable and no classification is manufactured.

**Rejected**: reusing the stub fallback for classification. It would satisfy the letter of "AI-assisted" while
violating Principle V's "an unconfigured provider MUST be surfaced as unconfigured, not silently emulated as
success".

---

## R5. What does "owner-confirmed fit" mean mechanically, given #140?

**Question**: how is confirmation stored without adding schema?

**Decision**: as an event in `product_specification_events`, using the `fit_acknowledged` type that #140's
migration v37 introduces, carrying the confirmed classification set in `details_json` bound to the revision
hash. No new table, no new column.

**Evidence**: `ai_earn/migrations/v34.py` defines `product_specification_events` with an enumerated
`event_type` CHECK; #140 widens it by exactly one value. The existing engine already stores structured
`details_json` per event (for example `approve` records `revision_number`, `confirmed`, `warnings`) and
enforces a size bound of 8192 bytes, and `_check_product_specification_integrity` already verifies every
event's `content_hash` against its revision.

**Consequence**: confirmation inherits append-only history, idempotency on `operation_key`, owner scoping, and
existing integrity checks for free. The 8192-byte bound is a real limit worth testing: a revision with many
requirements and long missing-text could exceed it, which must fail explicitly rather than truncate.

**Rejected**: a new `fit_confirmation` table — a second persistence path for the same facts, and a new
migration in a feature that should not own one.

---

## R6. What about a specification with zero requirements?

**Question**: does an empty requirement set mean "fully supported"?

**Decision**: **No.** Zero requirements is not a passing state; the evaluation must report that it has nothing
to classify and the gate must not treat it as satisfied. Generation is refused with an explicit
"nothing to evaluate" outcome, distinct from "acknowledgment required".

**Evidence**: `validate_specification` already refuses approval on an incomplete specification
(`can_approve` gates `approve` in `product_specifications.py`), and the factory re-checks
`can_approve` before building. So an empty-requirement revision cannot normally reach the gate — but relying
on that would make the gate's safety an accident of another module's validation.

**Consequence**: a vacuously-true blocking=false can never be mistaken for "everything is deliverable". The
test asserts the gate refuses rather than silently passing.

**Rejected**: treating zero requirements as fully supported — a one-line classification bug that would make
the entire disclosure meaningless for malformed input.

---

## R7. How is the evaluation kept deterministic while a provider may be involved?

**Question**: an AI proposal is non-deterministic; FR-009 and SC-008 require the evaluation to be
deterministic. Contradiction?

**Decision**: separate the two computations. **Evaluation** of already-confirmed classifications is pure and
deterministic. **Proposal** is a distinct, explicitly requested operation whose result is stored with its
provider and mode; it is not part of evaluation. Evaluating the same revision twice is therefore byte-identical
regardless of provider.

**Evidence**: the spec already distinguishes "no fit evaluation available" from "acknowledgment mismatched"
(Assumptions), and FR-031 requires the proposal to carry provider identity — both presuppose the proposal is a
separate artefact rather than a step inside evaluation.

**Consequence**: SC-008 stays testable without mocking a provider, and SC-010 covers the provider path
separately. The determinism claim is not diluted to accommodate AI.

**Rejected**: folding the provider call into evaluation — would make SC-008 untestable and would put a network
call on the owner's read path for every fit request.

---

## Summary of resolved decisions

| # | Decision | Primary constraint satisfied |
|---|---|---|
| R1 | Capability from `ApplicationTemplate` + emitted config, 8 templates | FR-008, SC-003 |
| R2 | Gate inside `_approved_specification_snapshot` | FR-025 |
| R3 | Evidence bound is a ceiling over all sources incl. AI | FR-008, Principle V |
| R4 | Unconfigured provider → explicit unavailable, never stub-as-AI | FR-033, SC-010 |
| R5 | Confirmation as `fit_acknowledged` event, no new schema | FR-018, FR-029, Principle VI |
| R6 | Zero requirements is not "fully supported" | FR-027, SC-004 |
| R7 | Evaluation deterministic; proposal is a separate operation | FR-009, SC-008 |

## Unresolved items carried into tasks

None marked NEEDS CLARIFICATION. Two items are intentionally left to the tasks phase as *implementation detail
within a decided design*, not as open questions:

1. The exact keyword/semantic rule set mapping requirement text to emitted capability — bounded by R1 and R3,
   and testable via SC-003.
2. Whether the 8192-byte `details_json` bound suffices for every supported specification size — resolved by a
   test that exercises the limit (R5), not by assumption.
