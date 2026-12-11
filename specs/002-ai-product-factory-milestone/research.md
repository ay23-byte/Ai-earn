# Research — AI Product Factory Milestone

Phase 0 output. Every finding below comes from reading the module named, not from documentation.

**Baseline**: `main` `5e1c928`, schema v36. Executed evidence: `tests.test_product_specifications`
20 passed, `tests.test_app_generator` 5 passed (2026-12-11).

---

## R1 — How does a brief currently become a template?

**Decision**: keep nearest-template matching, add disclosure. Do not replace the selector.

**Findings**: `app_generator/selection.py::build_application_config` takes `specification["template_id"]`
if it is one of eight known ids, otherwise calls `select_template(specification)`. The selector is a
keyword-influenced choice over a fixed set; there is no attempt to express requirements the chosen
template cannot serve, and no signal returned to the caller about the gap.

**Consequence**: the fit evaluation must be a **separate, read-only computation over the specification
plus the chosen template's declared capabilities** — never a modification of selection behavior. This
keeps existing generation byte-identical for the same inputs (FR-021 determinism, NFR-007).

**Rejected**: rewriting selection as a planner. Higher risk, no user-visible gain if the gap is
disclosed, and it would change generated archives.

---

## R2 — Where does template capability truth come from?

**Decision**: derive the capability table from what each template actually emits, not from prose.

**Findings**: `app_generator/templates.py` defines eight `ApplicationTemplate` entries carrying `id`,
`summary`, declared pages/routes and features; `selection.py` maps template → default route (for example
`online_course_platform` → `/learn`, `subscription_saas` → `/app`). Routes, roles and record kinds are
therefore machine-readable from the generated config.

**Consequence**: `product_fit` must compute support by comparing a requirement against the **generated
config for that template** (routes, features, roles, record kinds), so a template's capability claim is
always the one it will actually emit. A hand-maintained capability list would drift and reintroduce the
overstatement problem this milestone exists to fix.

**Risk**: keyword matching on both sides can produce false "unsupported". Mitigation: default to
`partially_supported` rather than `unsupported` when the signal is ambiguous, and record the reason.
Only a clear absence is `unsupported`. Note that **both** of these states block generation until
acknowledged (decision 1 as amended), so mislabelling in either direction still blocks — the
`partially_supported` default exists to describe the gap accurately, not to reduce friction.

---

## R3 — How is acknowledgement stored? (initial assumption was wrong — corrected)

**Decision**: store acknowledgments as append-only specification events, which requires **one small
additive migration** to widen an enumerated `CHECK` constraint. Recorded as an explicit M1 dependency.

**Findings**: `product_specifications.py` already writes `product_specification_events` rows keyed by
`operation_key` and `request_hash`, carrying `event_type` and `content_hash`; approval is one such event
(`revision_approved`) looked up by `content_hash` in `product_factory.py` around line 1241. Idempotency,
append-only history and hash binding are already solved there.

**Correction to the earlier assumption.** I first expected no migration would be needed. That was wrong.
`ai_earn/migrations/v34.py` defines the table with an **enumerated CHECK constraint**:

```
event_type TEXT NOT NULL CHECK(event_type IN (
  'specification_created','revision_created','field_decisions_updated','market_research_linked',
  'revision_approved','revision_rejected','factory_job_created','specification_archived'))
```

A new `fit_acknowledged` event type is therefore rejected by the database until that constraint is
widened. Adding it needs an additive migration (next version, v37) that recreates the table or relaxes
the constraint. Widening a CHECK is backward-compatible — existing rows stay valid — but it is still a
schema change and must not be smuggled in unnoticed.

**Options considered**

| Option | Cost | Verdict |
|---|---|---|
| Additive migration widening the CHECK to include `fit_acknowledged` | One migration + test | **Preferred.** Correct audit semantics; acknowledgment is a first-class, queryable event distinct from approval |
| Reuse `revision_approved` with a `details_json` marker | No migration | **Rejected.** Conflates two distinct consents, which decision 1 explicitly requires be distinguishable |
| New dedicated table | Larger migration | **Rejected.** Duplicates the event store for no gain |
| Store acknowledgment only in factory job binding | No migration | **Rejected.** Loses the specification-level audit trail and the edit-voids-it property |

**Consequence**: FR-008/SC-011 are satisfiable, but M1 carries a **schema dependency**: an additive
migration (provisionally v37) widening `product_specification_events.event_type`. Until that lands, the
acknowledgment cannot be persisted and M1 cannot complete. This is the milestone's only schema
dependency and it must be reviewed as a migration, not folded into a feature PR.

**Benefit preserved**: because the acknowledgment binds to `content_hash`, it is void on edit without
any extra logic — a new revision produces a new hash, the lookup misses, and generation is blocked.

---

## R4 — How does generation currently enforce the approval binding?

**Decision**: extend the existing check; do not add a parallel gate.

**Findings**: `product_factory.py` (~1228–1241) compares `calculated_hash`/`legacy_hash` against
`revision["content_hash"]` and requires an approval event with matching `content_hash`. It fails closed.

**Consequence**: the fit acknowledgment check belongs immediately after this existing verification, in
the same function, so there is exactly one place where "may we generate?" is decided. Adding a second
independent gate would risk divergence.

---

## R5 — What is the provider/generation-mode vocabulary today?

**Decision**: reuse the existing four-value mode set; do not invent new terms.

**Findings**: `product_factory.py:1050` defines
`allowed_modes = {"model_structured", "structured_template", "owner_edit", "evidence_research"}` and
defaults unknown values to `structured_template`. `ai_assistant.provider_info()` returns provider
identity plus `mode`, `base_url`, `api_key_configured`, `timeout_seconds`, `temperature`. The stub
provider reports `verification: draft_unverified`.

**Consequence**: truthful labeling (FR-010/FR-011) means surfacing `generation_method` **and**
`provider_info` together wherever AI-derived content is shown, with `structured_template` explicitly
presented as deterministic/template-based rather than "AI generated". No new vocabulary is required.

---

## R6 — Can the lifecycle be derived from existing state?

**Decision**: derive via a documented, tested mapping. No new column, no migration.

**Findings**: `product_factory._STAGES` already contains
`idea, researched, validated, generation_queued, generating, generated, quality_review, approved,
ready_to_sell, listing_draft, published, archived, failed`, plus specification approval events and QA
report state. Together these determine a product's situation without new storage.

**Consequence**: `product_lifecycle` is a pure mapping function (stage + approval + QA + package
presence → one lifecycle state) with explicit branches, all testable without a database. Illegal
transitions are prevented by rejecting unknown stage values and by the existing append-only event log,
not by new constraints.

**Risk**: two sources of truth could disagree. Mitigation: the mapping is the single derivation point;
no caller may compute lifecycle independently, enforced by tests that assert exhaustiveness over all
`_STAGES` values.

---

## R7 — Is there an existing pattern for "exact change set requiring approval"?

**Decision**: reuse the `apply_safe_repair` pattern for M4; do not design a new mechanism.

**Findings**: `product_factory.py::preview_safe_repair` / `apply_safe_repair` present an allow-listed
repair as an exact diff requiring approval before application, then re-run affected checks.
`development_engine` similarly applies only stored, approved change sets.

**Consequence**: M4 generalizes the *review artifact*, not the execution surface — revisions remain
specification/data changes that the existing generator re-renders. No arbitrary patching.

---

## R8 — What must NOT be built (research conclusions)

| Temptation | Why rejected |
|---|---|
| Served/live preview | Requires containerized runtime + new operational dependency; violates NFR-008 and the isolation rule |
| Arbitrary application synthesis | Generator is template-based by design; would be an unverified claim |
| New capability database table | Existing event store suffices (R3) |
| Parallel approval gate | Would risk divergence from the hash-bound check (R4) |
| Execution of generated code on host | Prohibited by FR-039/FR-042 and the constitution |

---

## Unresolved items carried into planning

- **Resolved during research**: the event table *does* have an `event_type` CHECK constraint, so M1 needs
  an additive migration (R3). This is now a tracked dependency, not an open question.
- **Resolved by decision**: `partially_supported` and `unsupported` **both** block generation until the
  owner explicitly acknowledges each, naming the functionality that cannot be delivered. Only `supported`
  requires no fit acknowledgment, and no materiality scoring may exempt either blocking state.
