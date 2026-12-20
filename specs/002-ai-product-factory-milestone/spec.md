# Feature Specification: AI Product Factory

**Feature Branch**: `spec/ai-product-factory-milestone`

**Created**: 2026-12-11

**Status**: Draft

**Baseline**: `main` `5e1c928` (PR #138 "Complete AI Product Factory 16-point acceptance"), schema v36.

**Input**: User description: "Unify the existing Product Specification Engine and application generator into one end-to-end AI Product Factory: idea → requirements → specification → approval → generation → QA → preview → revision → export → lifecycle. It must be a real capability, not disconnected demos, and must not claim what the code cannot do."

---

## Context and Evidence Convention

This specification was written after inspecting `main` `5e1c928` directly. Every capability claim is
grounded in one of: source read, test read, or test executed on 2026-12-11. Documentation was treated
as a claim to verify, never as proof.

Test runs performed against this baseline (Linux, Python 3):

| Suite | Result |
|---|---|
| `tests.test_product_specifications` | **20 tests passed** |
| `tests.test_app_generator` | **5 tests passed** |

The repository's own `docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md` records 25 pass / 0 fail / 5 skip
across 30 acceptance checks at this baseline. That report is cited where relevant, with its
qualifications preserved.

---

## Problem Statement

Most of the factory's organs already exist and work: a typed specification model with provenance and
append-only revisions, exact-revision approval, a deterministic generator for eight allow-listed
templates, a QA battery with honest `unverified` reporting, revision-bound ZIP packaging, a
script-free preview, and a manual-only deployment handoff.

The defect is not missing parts. It is that **no single user journey owns the whole thing**, and
several joins between the parts are absent or unowned:

1. **The acquisition path is a keyword router, not a planner.** `build_application_config` takes
   `template_id` if the specification already names one, otherwise calls `select_template` — a
   keyword-matching function. A brief either matches one of eight templates or is fitted to the
   nearest one. The user is never told "this requirement cannot be expressed by any available
   template," and there is no mechanism to request a requirement that the generator cannot satisfy.
2. **AI drafting is entirely optional and unverified.** `AIWorkspaceAPI` wires a draft generator, but
   `_generate_product_specification` falls back to `assistant.provider.generate`, whose always-present
   default is the deterministic offline stub; the specification engine itself records
   `mode: "structured_template"` when no draft generator is injected. The factory therefore works
   without any model, but "AI generated this" is not a claim the system can make by default.
3. **Preview is deliberately inert.** `ProductFactory.preview_job` returns a script-free static HTML
   snapshot in an isolated iframe and states in its own response that it "does not run generated
   project code." There is no served, navigable preview of the actual generated application.
4. **Generated-code execution is conditional and host-dependent.** The QA sandbox requires a Linux
   user-namespace `unshare`; where unavailable, checks return `unverified` rather than passing. The
   separate development-engine execution path requires an operator-provisioned rootless Docker socket
   with a digest-pinned image, and no test exercises a live daemon.
5. **Lifecycle state is implicit.** Products move through factory `_STAGES` and specification
   approval events, but there is no single owned, enumerable product lifecycle with a testable
   transition set. "Where is this product?" is answerable only by reading several tables.
6. **Capability reporting has been unreliable.** Two matrix rows and two audit rows previously
   asserted capabilities were absent that had been implemented for some time. That is now corrected
   (PR #137), but the pattern is a standing risk: the system has repeatedly under- and over-claimed.

The milestone's job is to convert a working pipeline that a developer can drive into **one coherent
lifecycle a user can complete**, while making unsupported requirements explicit instead of silently
approximated.

---

## Target Users

- **Solo builder (primary).** Has an idea, wants a working, inspectable product artifact, and needs the
  system to be honest about what it could not do.
- **Reviewing owner (primary).** Must approve one exact specification revision and one exact package,
  and must be able to see precisely which requirements were met, which were approximated by template
  selection, and which were dropped.
- **Studio operator (secondary).** Needs repeatable runs, retained history, and a clear boundary
  between prepared artifacts and anything external.

Non-users: anyone expecting autonomous publishing, deployment, payment collection, or generation of an
arbitrary application that does not resemble one of the eight templates, without a human in the loop.

---

## User Scenarios & Testing *(mandatory)*

**M1 scope marker.** M1 implements **User Story 1** (fit evaluation) and the acknowledgment half of
**User Story 3** (generation gating). Stories 2, 4, 5 and 7's export path are already implemented and must
not regress. AI provider labeling and the unified lifecycle are **not** M1 (see deferred milestones).


### User Story 1 - Describe an idea and learn what the system actually understood (Priority: P1)

A user describes a product idea in natural language. The system returns a structured specification
carrying product type, audience, problem, features, roles, and routing intent, with per-field provenance
distinguishing user input from AI assumption and verified fact. Crucially, the system reports
**which requirements the available generator can and cannot serve**, rather than silently selecting a
near-match template.

**Why this priority**: Every later step inherits this answer. Today the user cannot distinguish "your
student-management system will have coursework" from "we picked the course-platform template and hoped."
That gap is the single most consequential honesty defect in the pipeline.

**Independent Test**: Submit a brief whose requirements no template satisfies, and confirm the system
reports the unsupported requirements explicitly instead of silently approximating them. No generation
required.

**Acceptance Scenarios**:

1. **Given** a signed-in owner and a natural-language idea, **When** they create a specification,
   **Then** the system returns typed content with per-field provenance and an explicit list of
   incomplete information.
2. **Given** a brief requesting a capability with no template support, **When** the specification is
   produced, **Then** that requirement is labeled unsupported with a reason, and is not silently
   mapped to a different capability.
3. **Given** a brief that does match a template, **When** the specification is produced, **Then** the
   chosen template and the reason it was chosen are stated in the specification.
4. **Given** an AI-produced draft, **When** the owner has not confirmed it, **Then** its fields are
   labeled AI assumption or unverified, never verified fact.
5. **Given** missing required information, **When** the user attempts to proceed, **Then** the system
   asks for it rather than inventing it.

---

### User Story 2 - Review, edit, and approve one exact revision (Priority: P1)

The user reviews the specification, edits fields, sees a new immutable revision rather than an
overwrite, and approves one exact revision. Any later change requires reapproval.

**Why this priority**: Generation must be bound to something the human actually approved. This already
works and must not regress; it is the trust anchor for everything downstream.

**Independent Test**: Create, edit, approve; confirm the approval binds to a specific revision and
content hash, that editing voids it, and that generation refuses a stale binding.

**Acceptance Scenarios**:

1. **Given** an incomplete specification, **When** approval is requested, **Then** it is refused with
   each missing item named.
2. **Given** an approved revision, **When** any field is edited, **Then** a new revision is created,
   the prior revision remains readable and unchanged, and approval no longer authorizes generation.
3. **Given** an approved revision, **When** generation is requested, **Then** generation uses that
   exact revision identity and content hash or fails closed.
4. **Given** two owners, **When** one accesses the other's specification, **Then** access is denied.

---

### User Story 3 - Generate the product and receive an honest capability report (Priority: P1)

From the approved revision the system generates real project files and produces a report stating
which approved requirements were implemented, which were approximated, and which were not delivered.

**Why this priority**: The artifact is only trustworthy alongside a truthful account of what it is.

**Independent Test**: Generate from an approved revision; confirm files exist, the report enumerates
requirement outcomes, and a requirement outside template support is reported as not delivered rather
than silently omitted.

**Acceptance Scenarios**:

1. **Given** an approved revision, **When** generation runs, **Then** a package is produced containing
   project files, a manifest with per-file checksums, and documentation.
2. **Given** a generated package, **When** the report is produced, **Then** every approved requirement
   is accounted for as implemented, approximated, or unsupported.
3. **Given** a requirement the selected template cannot express, **When** generation completes,
   **Then** the package cannot be presented as fully satisfying the specification.
4. **Given** identical approved revision and inputs, **When** generation repeats, **Then** the archive
   is byte-identical.

---

### User Story 4 - Understand QA results without mistaking absence for success (Priority: P1)

The user receives an enumerated QA report where each check is individually passed, failed, skipped,
not-run, or unverified, with a reason and a suggested fix for failures.

**Why this priority**: A skipped sandbox must never read as a passed security check.

**Independent Test**: Run QA on a host without a usable namespace sandbox and confirm execution-
dependent checks report `unverified`/`skipped` with reasons, and that the package cannot be approved on
their strength.

**Acceptance Scenarios**:

1. **Given** a generated package, **When** QA runs, **Then** each check appears by identifier with an
   explicit status and severity.
2. **Given** no usable sandbox, **When** execution-dependent checks cannot run, **Then** they are
   reported `unverified`/not-run with a stated reason and are not counted as passed.
3. **Given** a failed check with a known safe repair, **When** the user applies the offered repair,
   **Then** the change is an explicit recorded diff and affected checks re-run.
4. **Given** a package containing a credential-like string, **When** the secret scan runs, **Then**
   approval and download are blocked.

---

### User Story 5 - Preview the product safely, with its limits stated (Priority: P2 — already implemented, must not regress)

The user sees something representative of the generated product before approving, with the system
stating clearly what the preview is and is not.

**Why this priority**: Users approve what they can see. Today the preview is a script-free snapshot and
says so; that honesty must be preserved, not relaxed in exchange for a prettier surface.

**Independent Test**: Request a preview and confirm it requires no execution of generated code, is
owner-scoped, and reports its own mode and limitations.

**Acceptance Scenarios**:

1. **Given** a verified package, **When** the user requests a preview, **Then** a preview is returned
   that does not execute generated project code, and the response states its mode.
2. **Given** a preview, **When** it is served, **Then** it is owner-scoped and the archive is verified
   before use.
3. **Given** the sandbox is unavailable, **When** any richer preview is requested, **Then** the system
   states the limitation rather than presenting an unrunnable surface as working.

---

### User Story 6 - Request a revision without losing prior work (Priority: P2 — deferred to M4)

The user asks for a change, reviews the proposed change as a diff, accepts or rejects it, and retains
all previous versions.

**Why this priority**: Revision is where a factory becomes usable rather than a one-shot generator.

**Independent Test**: Apply an approved repair or revision; confirm the change is an explicit diff,
that prior package/revision remain retrievable, and that a rejected change alters nothing.

**Acceptance Scenarios**:

1. **Given** a generated package, **When** a revision is proposed, **Then** it is presented as an exact
   change set requiring explicit approval before application.
2. **Given** an approved change, **When** it is applied, **Then** affected checks re-run and the
   version history records the transition.
3. **Given** a rejected change, **When** it is declined, **Then** no artifact is modified.
4. **Given** a prior version, **When** the user reopens the product, **Then** that version remains
   retrievable.

---

### User Story 7 - Export and track the product through its lifecycle (Priority: P2 — export already implemented; lifecycle deferred to M2)

The user downloads an integrity-verified ZIP including setup instructions, and later sees the product
in a single honest lifecycle state.

**Why this priority**: The ZIP is the deliverable; the lifecycle is what makes it findable and
reportable across sessions.

**Independent Test**: Approve, export, reopen, and confirm the product reports one lifecycle state that
matches what actually happened, with history intact.

**Acceptance Scenarios**:

1. **Given** an approved QA-passing package, **When** the user downloads it, **Then** the archive
   verifies at read time and carries the approved revision and package hashes.
2. **Given** a delivered package, **When** the product is reopened later, **Then** it shows exactly one
   lifecycle state and its full transition history.
3. **Given** a prepared deployment or listing handoff, **When** the user views the product, **Then** no
   state implies external publication, deployment, or sale occurred.

---

### Edge Cases

- **Brief matches no template**, or matches one only weakly: report unsupported requirements; never
  silently substitute.
- **Brief requests payments, email, or hosting**: reported as unsupported, since generated templates
  deliberately contain none.
- **Sandbox unavailable** (no `unshare`, non-Linux, no rootless Docker): execution-dependent checks are
  `unverified`; product is not approvable on their strength.
- **Cancellation mid-generation**: terminal cancelled state; partial artifacts not downloadable.
- **Revision changed during generation**: run fails closed.
- **Duplicate/concurrent generation** with same operation key: no duplicate package or audit entry.
- **Acknowledgment submitted with a stale revision hash**: rejected `409`, nothing persisted.
- **Acknowledgment whose missing-functionality text was edited by the client**: rejected `422`, nothing
  persisted, generation stays blocked.
- **Acknowledgment covering only some blocking requirements**, or covering a requirement that is not
  blocking: rejected `422`, nothing persisted.
- **Fit evaluation changed between render and submit** (for example a requirement moved from
  `partially_supported` to `unsupported`): rejected `422` because the status no longer matches.
- **Oversized specification or package**: fails with the named limit.
- **Preview of a package that changed after approval**: preview and download both refuse.
- **Emergency stop active**: consequential execution blocked and reported.
- **Account deletion**: factory records and artifacts purged, minimal audit retained.

---

## Clarifications

### Session 2026-12-11

- Q: Should a brief that lacks an exact template match be refused, or matched to the closest template?
  → A: Keep nearest-template matching **with disclosure** — select the closest supported template and
  show an honest fit evaluation (matched template + rationale, supported, partially supported,
  unsupported, AI assumptions, unresolved decisions).
- Q: When a brief has requirements the chosen template cannot deliver, what exactly must the user
  confirm before generation is allowed? → A: An acknowledgment naming each unsupported requirement,
  bound to that exact revision and content hash; any later edit voids it.
- Q: Which unsupported requirements should block generation until the user confirms? → A: Any
  unsupported requirement, with no materiality judgement. If anything the user asked for cannot be
  delivered, generation waits for explicit confirmation.
- Q: How should the single product lifecycle relate to the pipeline stages the factory already stores?
  → A: Derive lifecycle from existing stages via a documented mapping, with the mapping tested. No new
  column, no replacement of the stage set, no data migration.
- Q: How should real provider-backed AI assistance be distinguished from deterministic or simulated
  output? → A: Require truthful provider and generation-mode labeling everywhere AI-derived content
  appears; a deterministic fallback is permitted but must never be presented as real AI-generated work.
- Q: How should preview be scoped for this milestone? → A: Keep the existing safe, script-free static
  preview, label it accurately, and defer live preview until a properly isolated execution architecture
  exists.
- Q: Should `partially_supported` requirements block generation like `unsupported` ones? → A: Yes. Both
  block until explicitly acknowledged. Only `supported` requires no fit acknowledgment. The
  acknowledgment must identify every partially supported or unsupported requirement and its missing
  functionality, bound to the exact revision and content hash; any edit invalidates it. No subjective
  materiality scoring.
- Q: Should AI provider labeling and unified lifecycle ship in M1? → A: No. M1 is limited to honest
  template-fit evaluation, three-state requirement reporting, revision-bound acknowledgment, migration
  v37, generation gating, and their tests. AI provider labeling moves to a later AI-generation
  reliability milestone; unified lifecycle moves to M2.
- Q: Should migration v37 be a separate PR? → A: No. It ships inside M1 with full fresh/upgrade tests and
  backup and recovery considerations.
- Q: How should an acknowledgment whose submitted data differs from the current fit evaluation be handled?
  → A: Strictly. Requirement IDs, fit statuses and missing-functionality details are compared against the
  current fit evaluation; any difference in any field is rejected with HTTP 422, nothing is partially
  persisted, and stale or modified acknowledgment data never unlocks generation.

## Requirements *(mandatory)*

### Functional Requirements

**Intake and planning**

- **FR-001**: The system MUST accept a natural-language idea and produce a typed specification with
  product type, audience, problem, goals, features, roles, and constraints.
- **FR-002**: Every specification field MUST carry provenance: user input, AI assumption, verified
  fact, or owner decision.
- **FR-003**: The system MUST list missing required information and MUST NOT invent values to satisfy a
  required field.
- **FR-004**: The system MUST state which template, if any, was selected and why.
- **FR-005**: The system MUST evaluate each requested capability against what the generator can
  actually deliver, and MUST classify every requirement as supported, partially supported, or
  unsupported, with a reason for each.
- **FR-006**: The system MUST NOT silently map an unsupported requirement onto a different, supported
  capability, and MUST NOT discard a user requirement.
- **FR-007**: Nearest-template matching MUST be permitted when accompanied by disclosure: the fit
  evaluation MUST list the matched template, its selection rationale, supported requirements, partially
  supported requirements, unsupported requirements, AI assumptions, and unresolved decisions.
- **FR-008**: When any requirement is partially supported or unsupported, the system MUST require an
  explicit owner acknowledgment before generation may proceed. The acknowledgment MUST identify every
  partially supported and unsupported requirement **together with the specific functionality that cannot
  be delivered**, and MUST bind to the exact revision identity and content hash. Any subsequent edit MUST
  void the acknowledgment.
- **FR-008a — strict mismatch rejection**: Before persisting an acknowledgment, the system MUST compare
  the submitted requirement identifiers, fit statuses and missing-functionality details against the
  current fit evaluation, and MUST reject the acknowledgment with **HTTP 422** if any field differs by
  omission, addition or alteration. A rejected acknowledgment MUST NOT be partially persisted, MUST leave
  no partial event or audit row, and MUST NOT unlock generation. Stale or modified acknowledgment data
  MUST never authorize generation.
- **FR-009**: `partially_supported` and `unsupported` MUST both block generation. Only requirements
  classified `supported` require no fit acknowledgment. The system MUST NOT apply subjective materiality
  scoring to exempt a partially supported or unsupported requirement.
- **FR-010** *(deferred — AI-generation reliability milestone, not M1)*: AI-derived content MUST be
  labeled with its provider and generation mode wherever it is displayed, so that real provider-backed
  assistance is distinguishable from deterministic template-based generation and from simulated or test
  output.
- **FR-011** *(deferred — AI-generation reliability milestone, not M1)*: A deterministic fallback MUST
  NOT be presented as real AI-generated work; its mode MUST be shown as deterministic or template-based.

**Approval**

- **FR-012**: Approval MUST bind to one exact revision identity and content hash.
- **FR-013**: Editing an approved specification MUST create a new immutable revision and MUST void the
  prior approval for generation purposes.
- **FR-014**: Approval MUST be refused while required information is incomplete, naming each gap.
- **FR-015**: Generation MUST verify the approved revision and content hash at run time and MUST fail
  closed on mismatch.

**Generation**

- **FR-016**: The system MUST reuse the existing application generator and its eight allow-listed
  templates; it MUST NOT claim generation of applications outside that set.
- **FR-017**: The system MUST document how generated frontend, backend/API, database, authentication,
  and configuration fit together for each delivered template.
- **FR-018**: Generation MUST produce a package containing project files, a checksum manifest, and
  documentation with setup instructions.
- **FR-019**: Generation MUST account for every approved requirement as implemented, approximated, or
  unsupported.
- **FR-020**: Generation MUST be deterministic for identical approved revision and inputs.
- **FR-021**: Generation MUST be bounded by declared limits and MUST fail naming the exceeded limit.
- **FR-022**: Generation MUST NOT include secrets, credentials, or private environment values.

**Quality assurance**

- **FR-023**: The system MUST run an enumerated set of checks and report each individually with
  identifier, status, severity, and, on failure, a corrective action.
- **FR-024**: Status vocabulary MUST distinguish passed, failed, skipped, not-run, and unverified.
- **FR-025**: A check that could not execute MUST NOT be reported or counted as passed.
- **FR-026**: Approval and finished-product download MUST require a current passing report bound to the
  exact package.
- **FR-027**: Where a check cannot pass because of an unavailable sandbox, the report MUST state the
  reason and the product MUST remain unapprovable on that basis alone.
- **FR-028**: Safe automated repairs MUST be explicit recorded changes followed by re-running affected
  checks.

**Preview and revision**

- **FR-029**: Preview MUST NOT execute generated project code on the application host.
- **FR-030**: Preview MUST be owner-scoped, MUST verify the archive before use, and MUST report its own
  mode and limitations.
- **FR-031**: Where a richer preview is unavailable, the system MUST state the limitation rather than
  presenting an unrunnable surface as functional.
- **FR-032**: A revision MUST be presented as an exact change set requiring explicit approval before
  application.
- **FR-033**: Prior revisions, packages, and QA reports MUST remain retrievable after a revision.

**Export and lifecycle**

- **FR-034**: The system MUST produce a downloadable archive whose integrity is verified at read time
  and that carries the approved revision and package hashes.
- **FR-035**: The system MUST refuse delivery of a package that changed after the approval authorizing
  it.
- **FR-036** *(deferred — M2, not M1)*: Each product MUST occupy exactly one lifecycle state from an enumerated set, and
  transitions outside the permitted set MUST be rejected and recorded.
- **FR-037** *(deferred — M2, not M1)*: A prepared deployment or listing handoff MUST NOT change a product's state to anything
  implying external publication.
- **FR-038** *(deferred — M2, not M1)*: Product lifecycle history MUST survive restarts and be readable after reopening.

**Security, privacy, integrity**

- **FR-039**: Every factory operation MUST be authorized server-side from the authenticated session;
  client-supplied identity MUST be ignored.
- **FR-040**: Every product, specification, revision, package, and artifact MUST be owner-scoped.
- **FR-041**: Generated code MUST NOT execute unrestricted on the host; execution MUST occur only in an
  isolated sandbox, and dependent checks MUST report unverified when isolation is unavailable.
- **FR-042**: Consequential actions MUST be recorded in the audit trail with actor, timestamp, and
  reason.
- **FR-043**: Emergency stop MUST halt consequential execution and MUST be auditable.
- **FR-044**: Account deletion MUST purge factory records and artifacts while retaining minimal audit.
- **FR-045**: AI output MUST remain untrusted and MUST NOT advance a product to approved, packaged, or
  published without explicit human acceptance.

### Non-Functional Requirements

- **NFR-001 Usability**: A first-time user MUST be able to complete idea → approved specification →
  package → download without reading repository documentation.
- **NFR-002 Honesty**: The system MUST never present a preview as the running product, a skipped check
  as passed, or a prepared handoff as a completed external action.
- **NFR-003 Determinism**: Identical inputs MUST produce identical archives.
- **NFR-004 Recoverability**: Interrupted runs MUST reach a terminal state and MUST NOT leave products
  appearing more complete than they are.
- **NFR-005 Accessibility**: User-facing surfaces MUST remain keyboard-navigable with visible labels;
  automated accessibility review is not, by itself, human review.
- **NFR-006 Portability**: The factory MUST remain usable on the supported local platform without
  requiring a model provider; features requiring a provider MUST degrade with a stated reason.
- **NFR-007 Maintainability**: The milestone MUST extend existing modules rather than introduce
  parallel implementations of specification, generation, QA, or packaging.
- **NFR-008 No new runtime dependency** is required for the lifecycle work; any future sandboxed preview
  requiring containerization is a separate, justified decision.

### Key Entities

- **Product**: the user's project; owner, product type, current lifecycle state, links to
  specification, jobs, and packages.
- **Product Specification / Revision**: intent plus immutable snapshots with content hashes,
  provenance, template selection with rationale, and per-requirement support status.
- **Requirement Support Record**: per approved requirement, one of implemented, approximated, or
  unsupported, with the reason — the artifact that makes FR-005/FR-014 auditable.
- **Generation Job**: one run; stage, attempts, cancellation, failure classification, bound revision.
- **Quality Report**: per-check results bound to one package.
- **Package**: deliverable with manifest checksums, archive hash, and revision binding.
- **Lifecycle Transition Record**: actor, timestamp, from, to, reason.

---

## Success Criteria *(mandatory)*

- **SC-001**: One user can complete idea → specification → approval → generation → QA → preview →
  export for a supported product type without developer intervention.
- **SC-002**: 100% of approved requirements appear in the generation report as implemented,
  approximated, or unsupported; 0% are silently dropped.
- **SC-003**: 0% of unsupported requirements are silently mapped to a different capability.
- **SC-004**: 100% of execution-dependent checks that could not run are reported unverified/skipped;
  0% are represented as passed.
- **SC-005**: 0% of packages are downloadable as finished products without a passing report bound to
  the exact package.
- **SC-006**: Repeating generation for identical approved inputs yields byte-identical archives in
  100% of attempts.
- **SC-007**: Every product reports exactly one lifecycle state, and every transition is recorded and
  reconstructible.
- **SC-008**: 0% of previews execute generated project code on the application host.
- **SC-009**: A brief with no exact template match produces an explicit, complete fit evaluation naming
  the matched template, its rationale, and every supported, partially supported, and unsupported
  requirement — in 100% of cases, with 0% silent substitution.
- **SC-010**: `docs/FEATURE_MATRIX.md` and the capability matrix in this milestone remain consistent
  with observed test behavior at release, with zero known contradictions.
- **SC-011**: Generation is impossible without an owner acknowledgment covering **every partially
  supported and unsupported requirement**, each naming the functionality that cannot be delivered, bound
  to the exact revision and content hash, in 100% of cases; any subsequent edit voids the acknowledgment
  in 100% of cases, and 0% of such requirements are exempted by materiality scoring. Additionally, 100%
  of acknowledgments whose requirement IDs, fit statuses or missing-functionality details differ from the
  current fit evaluation are rejected with HTTP 422, with 0% partially persisted and 0% able to unlock
  generation.
- **SC-012** *(deferred — AI-generation reliability milestone)*: 100% of AI-derived content surfaces its
  provider and generation mode; 0% of deterministic or template-derived output is presented as real
  AI-generated work.
- **SC-013** *(deferred — M2)*: 0% of lifecycle states are persisted in a new column or require a data
  migration; the derived mapping is covered by automated tests in 100% of its branches.

---

## Security and Privacy Requirements

- **Authentication/authorization**: all operations authorized server-side from session; client identity
  ignored.
- **Tenant isolation**: every factory record owner-scoped; PostgreSQL row-level security remains
  enabled and forced where used.
- **Generated-code isolation**: never unrestricted on host; execution only in the declared sandbox; the
  development engine additionally requires an operator-provisioned rootless Docker socket with a
  digest-pinned image, and that path is currently configuration-validated only.
- **Preview isolation**: preview renders non-executing content; no generated code runs to produce it.
- **Artifact storage**: server-derived owner-scoped keys; private object storage in cloud mode;
  downloads authorized before serving.
- **Archive safety**: creation rejects unsafe paths; the system does not extract generated archives
  onto the host as part of delivery.
- **Resource limits**: bounded file count, size, attempts, specification size, and AI timeout, each
  named on breach.
- **Secret protection**: packages scanned for credentials, keys, tokens, and unresolved placeholders; a
  hit blocks approval.
- **AI distrust**: model output is unverified input; schema-validated before persistence; never
  authorizes a consequential action.
- **Approval-bound actions**: approval, download, listing preparation, and publication bound to exact
  package and revision.
- **Audit and recovery**: consequential actions recorded; backup/restore participates in existing
  procedures; a restored stale auth database must not revive revoked sessions.
- **Privacy**: documented retention; user data export; account deletion purges factory records and
  artifacts with minimal audit retained.

**Prohibited representations.** The system MUST NOT fabricate or imply: generated products not
produced, builds that did not run, marketplace listings that do not exist, orders, customers, revenue,
payments, or settlements. Simulated, sample, pending, verified, and production states MUST be visibly
distinct.

---

## Data Ownership and Versioning

- Specifications, revisions, packages, and QA reports are owned by the authenticated owner and are
  never shared across owners.
- Revisions are append-only; a revision is never mutated after creation.
- Content hashes are stable and change when any governed field, including provenance, changes.
- Approval references an exact revision and hash; mismatch invalidates it.
- Manifests carry per-file checksums; verification fails on any mismatch.
- Operation keys make generation, repair, approval, and export idempotent under retry.
- Audit entries are sufficient to reconstruct which revision, package, and approval produced a
  deliverable.
- Deletion must not leave dangling references presenting a deleted product as available.

---

## Failure Handling and Recovery

| Failure | Required behavior |
|---|---|
| No template matches the brief | Unsupported requirements reported; no silent substitution |
| Brief requests payments/email/hosting | Reported unsupported |
| AI provider unavailable | Stated plainly; deterministic fallback labeled as such |
| AI provider timeout | Bounded failure with provider error; nothing persisted |
| AI output fails schema validation | Rejected with errors; specification unchanged |
| Revision changed during generation | Fail closed; no package bound to superseded revision |
| Sandbox unavailable | Dependent checks unverified; not approvable on that basis |
| Package changed after approval | Download refused; approval reported stale |
| Generation cancelled | Terminal cancelled state; partial artifacts not deliverable |
| Duplicate/concurrent run | No duplicate package or audit entry |
| Secret detected | Check fails; approval and download blocked |
| Worker/process restart mid-run | Run resumes or terminates cleanly; no false completion |
| Emergency stop | Consequential dispatch blocked and reported |

Recovery requirement: after any interrupted run, the product's reported state MUST match the artifacts
that actually exist.

**P1.2 implementation/evidence note (2026-12-19):** On merged `main` (`fd7397acad320b0fbe870590706de9e3fb5954f0`), Product Factory package creation records a durable `prepared` effect receipt before the object-store call, uses write-once storage, verifies/reconciles an existing object by digest, then records `accepted` before the factory completion is considered durable. Queue and factory leases heartbeat and reclaim; stale queue completion is lease-fenced. Deterministic local tests cover acceptance-then-crash, expiry/reclaim, duplicate delivery/concurrent writers, conflicting digest, reclaimed artifact recovery, and both heartbeats. PostgreSQL CI covers generic queue contention/reclaim and RLS, not the artifact-store crash window; staging uses MinIO, not live AWS S3. Treat delivery as at-least-once; these controls do not prove exactly-once behavior for arbitrary external providers. Overall evidence and remaining blockers are tracked in [`docs/COMPLETION_LEDGER.md`](../../docs/COMPLETION_LEDGER.md).

---

## Assumptions and Open Questions

Resolved in the 2026-12-11 clarification session (see **Clarifications** above); retained here so the
reasoning and its evidence stay auditable.

1. **Generation is template selection plus parameterization, not synthesis.** Verified at
   `app_generator/selection.py` (`build_application_config` → `select_template` over eight templates).
   The acceptance report's B4 `PASS` shows a student-management brief served by `online_course_platform`
   with `/coursework` routes and coursework-specific tests. **Resolved**: nearest-template matching is
   kept *with disclosure*, governed by FR-005, FR-006 and FR-007.
2. **"AI-assisted" is opt-in.** The default path is the deterministic stub; `AIWorkspaceAPI` wires an
   optional provider whose JSON output is schema-validated. **Resolved**: labeling is mandatory per
   FR-010/FR-011 — provider and generation mode must be shown, and fallback must never be presented as
   real AI-generated work.
3. **Preview scope.** Current preview is a script-free snapshot that states it does not run generated
   code. A served preview would require containerized execution and a new operational dependency.
   **Resolved**: the static preview is sufficient for this milestone (FR-029 to FR-031); live preview
   is deferred until a properly isolated execution architecture exists.
4. **Lifecycle ownership.** `_STAGES` and specification approval events exist; there is no single
   enumerated product lifecycle. **Resolved**: the lifecycle is **derived** from existing stages through
   a documented, tested mapping (FR-036 to FR-038) — no new column, no replacement of the stage set, and
   no data migration, preserving database compatibility.
5. **Acceptance-report conditions.** The report's passes are explicitly local/fake-integration passes
   with 5 skips (browser/visual, real PostgreSQL contention, live providers). **Assumption**: those
   skips remain skips and are not treated as evidence of production readiness.
6. **No `[NEEDS CLARIFICATION]` markers are used.** All three substantive decisions are now recorded
   answers rather than defaults.

**Remaining assumptions with no decision required yet:**

- The eight allow-listed templates remain the supported generation set for this milestone; expanding it
  is not in scope.
- Generated applications continue to contain no payment, email, or third-party integration.

## Out of Scope

- Arbitrary application synthesis not expressible by the eight allow-listed templates.
- Generated payment collection, email delivery, or third-party integrations.
- Live hosting, DNS, TLS, infrastructure provisioning, or remote deployment.
- Automated marketplace listing or publication; external actions beyond a prepared, approved handoff.
- Live payments, refunds, or settlement.
- Executing generated code on the application host.
- Multi-tenant enterprise features (SSO, organizations, role hierarchies).
- Invented performance or throughput benchmarks.

---

## Dependencies

- Constitution `.specify/memory/constitution.md` (v0.1.0-draft) — governs status vocabulary, approval
  boundaries, and honesty requirements.
- Existing Product Specification Engine, factory/QA path, application generator, provider abstraction,
  storage abstraction, authorization and audit machinery.
- `docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md` and `docs/FEATURE_MATRIX.md` as the current evidence
  record, to be updated as capabilities change.
