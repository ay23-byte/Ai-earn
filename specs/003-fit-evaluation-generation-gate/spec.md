# Feature Specification: Fit Evaluation and Generation Gate

**Feature Branch**: `003-fit-evaluation-generation-gate`

**Created**: 2026-12-11

**Status**: Draft — corrected after review (C1–C4 applied)

**Input**: User description: "Remaining M1 (Phases 2–4): fit evaluation, acknowledge route, generation gate." Base is merged `main` `59aa6c5`, the PR #140 merge commit.

## Context and relationship to earlier work

This specification covers the **unbuilt remainder of M1** — the part that turns stored acknowledgment evidence
into an honest, enforced generation gate.

| Part of M1 | Where it lives |
|---|---|
| Migration v37 + acknowledgment persistence | PR #140 (`feature/m1-product-fit-foundation`), **open, unmerged** |
| **Fit evaluation, acknowledge route, generation gate** | **this specification (003)** |
| Polish, docs, final acceptance | later phase |

`specs/002-ai-product-factory-milestone/` remains the milestone charter and M1 scope decision. This
specification does not reopen it; it formalises the design of the unbuilt slice so it can be planned,
tasked, and reviewed on its own. Where the two disagree, 002 is authoritative and this document has a
defect.

**Dependency resolved.** The persistence layer this feature reads and writes was delivered by PR #140 and is
now on `main` at `59aa6c5`. This specification was re-verified against that merged code, not against the
branch, and the resulting integration conflicts are recorded in the Clarifications below.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The owner is told what the template cannot deliver (Priority: P1)

An owner has a specification for, say, a subscription product with payments and per-seat billing. They ask
the system to build it. Before anything is generated, the system tells them plainly: which requirements the
supported template set can deliver, which it can only partly deliver, and which it cannot deliver at all —
naming, for each gap, the specific capability that will be missing.

**Why this priority**: This is the entire purpose of the milestone. Today the generator silently maps an
arbitrary brief onto one of eight templates and says nothing about the difference. Every other part of this
feature depends on an evaluation existing to disclose, acknowledge, and gate on.

**Independent Test**: Submit a specification whose requirements exceed what the selected template emits, call
the fit evaluation, and confirm the response names every requirement exactly once with a non-empty
description of what cannot be delivered for each gap. Delivers value alone: the owner learns the truth even
if nothing else ships.

**Acceptance Scenarios**:

1. **Given** an approved specification with three requirements the template can deliver and one it cannot,
   **When** the owner requests the fit evaluation, **Then** all four requirements appear exactly once, the
   three are `supported` with empty missing-functionality text, and the fourth is blocking with text naming
   precisely what will be absent.
2. **Given** a specification with a requirement the template delivers only in part (for example record
   tracking exists but no per-seat billing), **When** evaluated, **Then** that requirement is
   `partially_supported`, carries a non-empty description of the part that is absent, and is treated as
   blocking.
3. **Given** a specification the template fully satisfies, **When** evaluated, **Then** the result reports
   blocking as false and no requirement carries missing-functionality text.
4. **Given** two different owners each evaluate their own specification, **When** either requests the
   evaluation, **Then** each sees only their own specification's evaluation.

---

### User Story 2 - Generation is impossible until the owner acknowledges the gaps (Priority: P1)

Having been told what will be missing, the owner explicitly acknowledges each blocking requirement, quoting
the exact missing-functionality text they were shown. Only then does generation proceed. If they edit the
specification afterwards, the acknowledgment stops applying and generation is blocked again.

**Why this priority**: A disclosure that changes no execution gate is a consent screen, not a control —
and the project constitution forbids describing consent-only surfaces as enforcement. This is where the
milestone's safety value actually exists.

**Independent Test**: Approve a specification with a blocking requirement, attempt generation and confirm it
is refused with a distinguishable "acknowledgment required" outcome; acknowledge; confirm generation is
permitted; edit the specification; confirm generation is refused again.

**Acceptance Scenarios**:

1. **Given** an approved specification with at least one blocking requirement and no acknowledgment,
   **When** the owner requests generation, **Then** it is refused with an outcome that is distinguishable
   from a generic validation failure and states that fit acknowledgment is required.
2. **Given** the same specification, **When** the owner acknowledges every blocking requirement with the
   exact text they were shown, **Then** generation is permitted and the acknowledgment is retrievable.
3. **Given** an acknowledged specification, **When** the owner edits any specification content, **Then** the
   prior acknowledgment no longer applies, generation is refused, and the owner is asked to re-acknowledge
   the current fit.
4. **Given** a specification with no blocking requirements, **When** the owner requests generation, **Then**
   no acknowledgment is required and generation proceeds.
5. **Given** an acknowledgment submitted with requirement ids, statuses, or missing-functionality text that
   differ in any way from the current fit evaluation, **When** submitted, **Then** it is rejected with HTTP
   422, nothing is stored, and generation stays refused.

---

### User Story 3 - The system refuses to invent a fit it cannot compute (Priority: P2)

An owner uses a build path where no fit evaluation is available. Rather than silently treating the
specification as fully supported, the system refuses the acknowledgment and keeps generation blocked,
reporting that fit evaluation is unavailable.

**Why this priority**: Fail-open here would defeat the whole feature. Lower than P1 only because it is a
failure path of the same mechanism, not a separate journey.

**Independent Test**: Attempt an acknowledgment with no fit evaluation configured and confirm it is refused
with an explicit "unavailable" outcome and that generation remains blocked — never treated as satisfied.

**Acceptance Scenarios**:

1. **Given** no fit evaluation is available for a specification, **When** an acknowledgment is attempted,
   **Then** it is refused with an outcome distinguishing "unavailable" from "mismatched", and nothing is
   stored.
2. **Given** no fit evaluation is available, **When** generation is requested, **Then** it is refused rather
   than treated as fully supported.

---

### User Story 4 - The disclosed fit is provably derived from what is actually emitted (Priority: P2)

A skeptical reviewer asks: how do you know the fit evaluation reflects the real template output rather than
a second, drifting description of it? The evaluation is derived from the same configuration the generator
actually emits, so the two cannot disagree.

**Why this priority**: Without this, the feature could pass its tests while describing a generator that no
longer exists — the exact class of false assurance the project has been burned by.

**Independent Test**: For each supported template, change the emitted configuration and confirm the
evaluation changes with it, and confirm no template's declared capability is maintained as a separate
hand-written list.

**Acceptance Scenarios**:

1. **Given** the set of supported templates, **When** fit is evaluated, **Then** every capability claim
   traces to configuration that the generator emits for that template.
2. **Given** a template's emitted configuration changes, **When** fit is evaluated afterwards, **Then** the
   evaluation reflects the change without any second list being edited.
3. **Given** a fit evaluation, **When** it is requested, **Then** it reports which template was selected and
   why, so a disputed classification is auditable.

---

### User Story 5 - A proposal is visible as a proposal, never as a verdict (Priority: P3)

An owner asks for help classifying their requirements. A provider returns a proposal. The system shows it as
exactly that — a suggestion, attributed to a named provider and generation mode, marked unverified — and
waits. If no provider is configured, the system says so rather than quietly filling the gap. Only the owner's
own confirmation makes any of it count.

**Why this priority**: It improves classification accuracy without weakening the gate, so it is valuable but
not required for the safety mechanism to work. P3 because a conservative owner-confirmed evaluation is
sufficient on its own.

**Independent Test**: Request a proposal with a provider configured and confirm it is labelled unverified with
its provider named and cannot satisfy the gate until confirmed; then repeat with no provider configured and
confirm an explicit unavailable outcome with no substituted classification.

**Acceptance Scenarios**:

1. **Given** a configured provider, **When** a proposal is requested, **Then** it is labelled unverified and
   names the provider and generation mode.
2. **Given** a proposal with no owner confirmation, **When** generation is requested, **Then** it is refused —
   the proposal alone never satisfies the gate.
3. **Given** no provider is configured, **When** a proposal is requested, **Then** the outcome is explicitly
   unavailable and no deterministic classification is presented as AI output.
4. **Given** a provider returns malformed or timed-out output, **When** a proposal is requested, **Then** the
   failure is surfaced as a labelled failure, not converted into a classification.

---

### Edge Cases

- **Specification edited between evaluation and acknowledgment**: the acknowledgment references a revision
  that is no longer current → refused, nothing stored, generation blocked.
- **Acknowledgment replayed with the same operation key**: returns the original result, creates no duplicate
  record.
- **Acknowledgment submitted for another owner's specification**: refused identically to a nonexistent
  specification; no existence disclosure.
- **Fit evaluation requested for an unapproved specification**: reported explicitly rather than presenting an
  evaluation that no approval covers.
- **Requirement text present in the specification but absent from the template**: classified blocking with
  missing-functionality text; never silently dropped.
- **A template gains a capability after prior acknowledgments**: new evaluations classify that requirement as
  supported, so the old acknowledgment no longer matches and generation requires re-acknowledgment against
  the current fit rather than the stale one.
- **Empty or whitespace-only requirement text**: handled at specification validation, not treated as a
  supported requirement here.
- **Acknowledgment covering only some blocking requirements**: refused with 422; partial acknowledgment can
  never satisfy the gate.
- **No provider configured when a proposal is requested**: reported as unavailable; never silently replaced by
  the offline stub and presented as AI classification.
- **Provider returns a classification claiming capability absent from emitted config**: rejected by the
  evidence bound, so a proposal cannot over-claim delivery.
- **Owner confirms a proposal, then the provider is reconfigured**: the confirmation remains bound to the
  revision and the recorded provider identity; nothing is silently re-attributed.

## Clarifications

### Session 2026-12-11

- **Q: How is a requirement classified against a template's capability?**
  → A: **AI-assisted, owner-confirmed.** A provider proposes a classification for each requirement, and
  the proposal is *always* presented as an unverified draft carrying its provider identity and generation
  mode. It never becomes authoritative on its own: the owner must explicitly confirm it for the exact
  revision. The proposal is additionally bounded by evidence — it cannot claim capability the emitted
  configuration does not contain. Constitution Principle V forbids AI output acting as an authorization, so
  the gate reads only owner-confirmed fit, never a raw proposal.

- **Q: Where must the three-state disclosure be visible for this feature to be complete?**
  → A: **API and gate only; disclosure UI deferred.** This feature ships the owner-scoped evaluation
  endpoint, the acknowledge endpoint, and server-side gate enforcement. It claims *enforced*, not
  *user-visible in the application*. Presenting the disclosure in a review surface is a separate concern and
  is not part of this feature's definition of done.

- **Q: PR #140 is unmerged. How should this work treat it?**
  → A: **Plan against #140's current shape**, and re-open the plan if that shape changes under review. The
  shape assumed is: a `fit_acknowledged` event type, an injected fit evaluator on the specification engine,
  and an `acknowledge_fit` persistence operation. Recorded as a risk, not as an established fact.

### Post-merge verification (2026-12-11, against `main` `59aa6c5`)

PR #140 was merged after this specification was first drafted. Re-verifying against the merged code — rather
than the branch — surfaced two integration facts, both now encoded:

- **The evaluator contract is not what the draft implied.** Merged `acknowledge_fit` calls
  `self._fit_evaluator(model)` and its validator requires a **flat `list[dict]`** with `requirement_id`,
  `status`, `missing`, raising `"Fit evaluation is malformed."` otherwise. This feature's `FitEvaluation` is a
  richer dict. A thin adapter is therefore required and is now specified in `data-model.md` (C1), with its own
  implementation task.
- **A strict mismatch would have been reported as a server fault.** The workspace API classifies domain errors
  by `type(exc).__name__`, and `FitAcknowledgmentMismatch` is not in that set on merged `main`, so a rejected
  acknowledgment falls through to `503 workspace_unavailable`. Narrow error types and explicit 409/422 mapping
  are now specified in `contracts/api.md` §5 (C2).

Both are corrections to this specification, not changes to the merged implementation. The dependency is
**resolved**, not pending.

## Requirements *(mandatory)*

### Functional Requirements

**Fit evaluation**

- **FR-001**: The system MUST produce a fit evaluation for a specification revision that classifies every
  requirement in that revision into exactly one of `supported`, `partially_supported`, or `unsupported`.
- **FR-002**: The evaluation MUST report, for every `partially_supported` and `unsupported` requirement, a
  non-empty description of the specific functionality that cannot be delivered. It MUST NOT restate the
  reason for classification in place of the missing functionality.
- **FR-003**: The evaluation MUST report `supported` requirements with empty missing-functionality text, so a
  reader cannot mistake a fully delivered requirement for a gapped one.
- **FR-004**: The evaluation MUST report whether the revision is blocking, where blocking is true if and only
  if at least one requirement is `partially_supported` or `unsupported`.
- **FR-005**: The system MUST NOT apply materiality, weighting, priority, or severity scoring to exempt any
  requirement from acknowledgment. No such field may be introduced.
- **FR-006**: The evaluation MUST report which template was selected and a rationale for that selection.
- **FR-007**: The evaluation MUST report any recorded assumptions and unresolved items drawn from the
  specification's provenance, so disclosed uncertainty is not hidden by a confident-looking classification.
- **FR-008**: Capability claims MUST be derived from the configuration the generator actually emits for the
  selected template. The system MUST NOT maintain a separate hand-written description of template capability
  that can drift from emitted output. No classification source — including an AI proposal — may claim
  capability that the emitted configuration does not contain.
- **FR-009**: The evaluation MUST be a pure, read-only computation: it MUST NOT alter template selection,
  revision content, or generated output, and evaluating the same revision twice MUST produce the same result.
- **FR-010**: The evaluation MUST bind to the exact specification revision and its content hash, so it is
  attributable to a specific revision rather than "the specification" in general.
- **FR-011**: The system MUST expose the fit evaluation to the owning authenticated user only, enforcing
  ownership server-side from the session and never from a client-supplied identifier.
- **FR-012**: Requesting the evaluation of a specification the caller does not own MUST NOT disclose whether
  that specification exists.

**Acknowledgement**

- **FR-013**: The system MUST require an explicit, attributable acknowledgment covering every blocking
  requirement before generation of an approved revision may proceed.
- **FR-014**: The acknowledgment MUST be bound to the exact revision and content hash that were evaluated.
  Any edit to the specification MUST render the prior acknowledgment inapplicable with no separate
  invalidation step required.
- **FR-015**: The system MUST compare submitted requirement identifiers, fit statuses, and
  missing-functionality text against the current fit evaluation and MUST reject the acknowledgment with HTTP
  422 if any of them differs by omission, addition, or alteration.
- **FR-016**: A rejected acknowledgment MUST NOT be partially persisted: no record and no audit entry may
  survive the rejection.
- **FR-017**: An acknowledgment MUST be idempotent on its operation key, producing no duplicate record on
  replay.
- **FR-018**: An acknowledgment MUST record the owning identity, the specification identity, the exact
  revision, the exact content hash, the acknowledged requirement identifiers, each requirement's fit status,
  the exact missing-functionality text shown to the owner, a timestamp, and an audit entry.
- **FR-019**: An acknowledgment and its audit record MUST be attributable to the authenticated owner; a caller
  MUST NOT be able to acknowledge on another owner's behalf.
- **FR-020**: Where no fit evaluation is available, the system MUST refuse the acknowledgment explicitly and
  MUST NOT treat the absence of an evaluation as an acknowledgment or as full support.
- **FR-021**: Stale or modified acknowledgment data MUST never authorize generation.

**Generation gate**

- **FR-022**: For an approved revision that is blocking, the system MUST refuse generation unless a valid
  acknowledgment exists for that exact revision and content hash.
- **FR-023**: The refusal MUST be distinguishable to the caller from a generic validation error, so the user
  is told that acknowledgment is required rather than that their specification is broken.
- **FR-024**: The gate MUST verify at generation time that a stored acknowledgment still matches the current
  fit evaluation, rather than trusting that a record merely exists.
- **FR-025**: The gate MUST be enforced inside the existing exact-revision approval verification path, so that
  approval, hash binding, and fit acknowledgment cannot be separately satisfied or bypassed by a caller
  reaching the generator another way.
- **FR-026**: A specification with no blocking requirements MUST NOT require any acknowledgment, and MUST
  generate without one.
- **FR-027**: The gate MUST fail closed: any error in determining the current fit or the validity of an
  acknowledgment MUST refuse generation.

**Compatibility and honesty**

- **FR-028**: Generation output for an unchanged specification MUST NOT be altered by this feature; a
  specification that generated before MUST still generate, unchanged, once any gate requirement is satisfied.
- **FR-029**: The feature MUST NOT introduce a new persistence path, a second authorization mechanism, or a
  new runtime dependency; it MUST extend the existing specification, factory, and workspace surfaces.
- **FR-030**: Every user-visible statement about what a template can or cannot deliver MUST be derived from
  the evaluation, and MUST NOT be presented as a promise that unbuilt functionality will exist.

**AI-assisted proposal (Constitution Principle V — never an authorization)**

- **FR-031**: A classification may be proposed by a configured AI provider, and every such proposal MUST be
  labelled with its provider identity and generation mode and presented as unverified, so a reader can never
  mistake it for a validated fact.
- **FR-032**: An AI proposal MUST NOT be authoritative. The system MUST require explicit owner confirmation of
  the proposal for the exact revision before any classification may be treated as owner-confirmed fit.
- **FR-033**: Where no provider is configured, or the provider fails, times out, or returns output that does
  not validate against the required shape, the system MUST report the proposal as unavailable and MUST NOT
  substitute a deterministic or stubbed classification presented as AI output.
- **FR-034**: The generation gate MUST read only owner-confirmed fit and MUST NOT read a raw proposal, so an
  AI value can never authorize generation.
- **FR-035**: Every proposal MUST record the provider and generation mode against the revision it was made
  for, so a disputed classification is attributable after the fact.

### Key Entities

- **Fit Evaluation**: A computed, non-persisted assessment of one specification revision against one selected
  template. Holds the revision identity and content hash it describes, the selected template and selection
  rationale, one classification per requirement, the blocking determination, and the recorded assumptions and
  unresolved items. Not authoritative stored state — recomputed on demand, deterministic for a given revision
  and template.
- **Requirement Classification**: One requirement's place in the evaluation — its stable identity within the
  revision, the requirement text, the classification, the reason for it, the missing-functionality text
  (present only when the classification is not fully supported), and the evidence linking it to emitted
  template capability.
- **Fit Acknowledgment**: The owner's durable record of consent to the disclosed gaps for one exact revision.
  Delivered by the dependency PR; this feature reads it to make the gate decision and writes new records
  through the existing specification engine.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In 100% of evaluations, every requirement in the revision appears exactly once and carries
  exactly one of the three classifications.
- **SC-002**: In 100% of evaluations, every non-`supported` requirement carries non-empty missing-functionality
  text, and 0% of `supported` requirements do.
- **SC-003**: For every supported template, 100% of capability claims trace to configuration the generator
  emits, verified by a test that changes emitted configuration and observes the evaluation change. 0%
  derive from a separate hand-maintained capability list.
- **SC-004**: 100% of generation attempts on a blocking revision without a valid acknowledgment are refused,
  and the refusal identifies acknowledgment as the reason.
- **SC-005**: 100% of generation attempts on a blocking revision whose acknowledgment no longer matches the
  current fit are refused.
- **SC-006**: 100% of generation attempts on a fully supported revision proceed without requiring an
  acknowledgment.
- **SC-007**: 100% of acknowledgments whose ids, statuses, or missing-functionality text differ from the
  current fit are rejected with 422, with 0% partially persisted and 0% able to authorize generation.
- **SC-008**: Evaluating the same revision twice produces byte-identical results in 100% of cases, and
  evaluation alters 0% of generated output.
- **SC-009**: The existing full test suite passes with no test weakened, skipped, or rewritten to obtain a
  passing result; generation output for a pinned specification is unchanged.
- **SC-010**: 100% of AI-proposed classifications are presented as unverified with their provider and
  generation mode, 0% are treated as owner-confirmed without explicit confirmation, and with no provider
  configured 0% of proposals are filled in with a substitute classification.

## Assumptions

- The acknowledgment record and its schema support (migration v37, `fit_acknowledged` event type) arrive with
  PR #140. This specification depends on that work and does not re-specify it.
- The eight supported templates and their emitted configuration are the entire capability surface; arbitrary
  synthesis, hosting, and live preview remain out of scope, as decided for M1.
- Specification requirements arrive as structured, bounded text through existing validation; this feature
  classifies them and does not redefine specification authoring.
- The distinction between "no fit evaluation available" and "acknowledgment mismatched" must be visible to
  the caller, because the two call for different user action.
- AI proposals go through the existing provider abstraction and inherit its unconfigured and failure
  reporting. The offline stub may be used in tests, but a stubbed classification is never presented to an
  owner as an AI classification of their requirement.
- The disclosure UI is out of scope for this feature; it is deferred deliberately, not overlooked.
- Unified lifecycle state and AI provider labelling remain deferred to their own milestones and are not
  drawn into this feature.
