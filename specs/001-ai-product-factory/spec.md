# Feature Specification: AI Product Factory

**Feature Branch**: `spec/ai-product-factory`

**Created**: 2026-12-11

**Status**: Draft

**Input**: User description: "Transform Ai-earn into a genuinely useful AI-powered system capable of helping users plan, create, customize, validate, package, and prepare digital products for delivery or publication — a real end-to-end product creation workflow, not a collection of dashboard screens. Requirements definition only."

**Baseline**: `main` at `9763d92b4b3f4501f88bd592467c4b00fb2f3506` (constitution merged via PR #135). Schema v36, 35 migrations.

**Evidence convention**: every capability claim below is grounded in source, tests, or documents that were inspected. Where the repository's own documentation conflicts with the code, the conflict is recorded in *Assumptions and Open Questions* rather than resolved silently.

## Problem Statement

Ai-earn can already capture an idea, produce a typed product specification with provenance, approve an exact revision, queue a deterministic factory job, generate five package formats plus a runnable application scaffold, run a substantial automated QA battery, and emit an integrity-checked ZIP bound to an owner approval.

What it cannot yet do is operate as a **product factory a user can actually run end to end on demand**. The gap is not conceptual; it is these specific things:

1. **Generation is deterministic, not adaptive.** The application generator renders one of eight allow-listed templates from specification data. It does not interpret a user's request to modify generated code, and there is no conversational revision path against generated files.
2. **The factory job is manually driven.** Approved specifications are *queued*, and a job only advances when an owner or operator explicitly runs it. Nothing schedules, resumes, or reports progress for the user.
3. **The AI draft path is template-shaped.** Specification drafting flows through a draft provider callback, and the only provider that is always available is the deterministic offline stub. A configured hosted or local model is optional, and its output is unverified by definition.
4. **Preview is not a preview of the product.** The dashboard preview is explicitly *not* the generated application and not a deployment. There is no per-product rendering surface that shows what the buyer will receive.
5. **Publication stops at an export.** Marketplace and website distribution end at a manual export pack with `manual_publication_required` / `manual_export_ready`. No hosting provider is integrated.
6. **Capability status is currently misreported.** `docs/FEATURE_MATRIX.md` states the Product Specification Engine and the full website/SaaS generator are `NOT_IMPLEMENTED`; both have substantial passing test suites (verified below). Users and maintainers therefore cannot tell what actually works.

The factory must move from "a pipeline that can be driven by a developer" to "a workflow a user can drive," without inventing capability it does not have.

## Target Users

- **Solo operator / freelancer (primary).** Wants to turn an idea into a sellable digital product without assembling a toolchain. Cares about: does it finish, does the output work, is it honest about what it produced.
- **Small studio / two-to-five person team (secondary).** Wants repeatable output with review gates, and a record of what was approved and why.
- **Owner-operator acting as reviewer (all tiers).** Must be able to stop, inspect, reject, and re-run without trusting the system's self-report.

Non-users for this release: enterprise buyers requiring multi-tenant SSO, and anyone expecting the factory to publish, list, or sell on their behalf without an explicit approval step.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Author a product from an idea, and see exactly what the system understood (Priority: P1)

A user describes a product idea in plain language. The system produces a structured, typed specification: audience, problem, features, roles, journeys, technology considerations, complexity, and — critically — which statements are the user's own input, which are AI assumptions, and which are verified facts. Incomplete areas are listed as actionable gaps, not silently filled. The user edits the specification, sees a new revision rather than an overwrite, and approves one exact revision.

**Why this priority**: Everything downstream is bound to an approved revision. Without a trustworthy, reviewable specification there is no factory — only a generator of unaccountable output. This is also the step that makes the "truthful business data" principle operational.

**Independent Test**: Create a product from a one-paragraph idea. Confirm the specification carries provenance per field, lists missing information, refuses approval while required fields are incomplete, and that editing creates an append-only revision with a new content hash. No generation is required to test this.

**Acceptance Scenarios**:

1. **Given** a signed-in owner and a product-type of `pdf_ebook`, **When** they create a specification from a written idea, **Then** the system returns a specification with a revision number, a content hash, per-field provenance, and an explicit list of incompleteness warnings.
2. **Given** a specification with an incomplete required section, **When** the owner requests approval, **Then** approval is refused with the specific missing items named, and the revision remains unapproved.
3. **Given** an approved revision, **When** the owner edits any field, **Then** a new revision is created, the prior revision remains readable and unchanged, and the approval no longer applies to the new revision.
4. **Given** an AI-generated draft, **When** the owner has not supplied or confirmed it, **Then** every AI-originated field is labeled as an AI assumption or unverified, never as a verified fact.
5. **Given** a second owner account, **When** it attempts to read or edit the first owner's specification, **Then** access is denied.

---

### User Story 2 - Generate the product files and see honest validation results (Priority: P1)

From an approved revision, the user runs generation and receives actual product files for a declared product type. The system then validates what it produced — compilation, structure, manifest checksums, packaging, format validity, a secret and placeholder scan, and for application output, an automated test run in an isolated sandbox. The user sees a per-check report with pass, fail, not-applicable, not-run, or **unverified** status, and each failure carries a concrete suggested fix.

**Why this priority**: A package that was never validated is worthless and dangerous. The value of the factory is that it refuses to call something "ready" that it has not checked.

**Independent Test**: Generate from an approved revision of each supported product type. Confirm a package is produced, that the QA report enumerates individual checks with statuses, that a deliberately broken input yields `failed` with a suggested repair, and that a check which could not run is reported `not_run`/`unverified` rather than `passed`.

**Acceptance Scenarios**:

1. **Given** an approved specification, **When** generation runs, **Then** a package is produced containing the declared product type's files, a manifest with checksums, and documentation.
2. **Given** a generated package, **When** QA runs, **Then** the report lists each check by identifier with an explicit status and severity, and the overall result is only `failed` or `passed` — never an unstated third state.
3. **Given** a sandbox that is unavailable on the host, **When** application tests cannot execute, **Then** the affected checks are reported `not_run` or `unverified` with a reason, and the package cannot be approved on the strength of those checks.
4. **Given** a failed check with a known safe repair, **When** the user applies the offered repair, **Then** the repair is applied as an explicit, recorded diff and the affected checks are re-run.
5. **Given** a package containing what appears to be a private key or API token, **When** the secret scan runs, **Then** the check fails and the package cannot be approved or downloaded as a finished product.

---

### User Story 3 - Download a trustworthy, reproducible package (Priority: P1)

The user approves the exact validated package and downloads a ZIP. The archive is deterministic and bounded, contains no secrets or private environment values, includes installation instructions, and can be verified after the fact against the recorded hashes. Re-running generation on the same approved revision and inputs produces an identical archive.

**Why this priority**: The ZIP is the product. If it varies silently between runs, or carries a stray credential, the factory has produced a liability.

**Independent Test**: Approve a package and download it twice. Compare archive bytes and recorded hashes for equality. Confirm the archive's manifest validates, that no `.env` values or key material appear, and that extraction outside a sandbox is not performed by the system itself.

**Acceptance Scenarios**:

1. **Given** an approved, QA-passing package, **When** the user downloads it, **Then** the archive is returned with integrity verified at read time and an accompanying record of the approved revision and package hashes.
2. **Given** the same approved revision and generation inputs, **When** generation is repeated, **Then** the resulting archive is byte-identical.
3. **Given** a generated package, **When** it is inspected, **Then** it contains no private environment values, credentials, or private keys, and any documentation of configuration lists variable *names* only.
4. **Given** a package that changed after approval, **When** the user attempts to download it as approved, **Then** the download is refused and the approval is reported stale.

---

### User Story 4 - Drive the request through the AI provider abstraction, truthfully (Priority: P2)

A user with a configured model asks for a specification draft or a revision suggestion. The system reports which provider and model answered, whether that provider is actually available, and that the output is unverified until the user accepts it. If no provider is configured, the system says so plainly instead of silently substituting canned text.

**Why this priority**: The factory's intelligence is only credible if the user knows whether a real model or a deterministic stub produced the content. This is the difference between a product and a con.

**Independent Test**: Run the same request with no provider configured, with the offline stub, and with a configured hosted provider. Confirm the reported provider, availability, and verification state differ correctly, and that an unavailable provider is never reported as available.

**Acceptance Scenarios**:

1. **Given** no configured AI provider, **When** the user requests a draft, **Then** the response states that only the deterministic offline stub is available and marks the output unverified.
2. **Given** a configured provider that times out, **When** the user requests a draft, **Then** the request fails with an explicit provider error within the configured timeout and no partial output is persisted as a specification.
3. **Given** an AI-proposed change to a specification, **When** the user has not accepted it, **Then** the approved revision is unchanged.

---

### User Story 5 - Manage product state across sessions (Priority: P2)

A user returns later, sees their products with an honest status, and can resume, retry a failed run, or archive a product. Nothing claims to be published when it is not.

**Why this priority**: Without durable, honest state the factory is a one-shot script.

**Independent Test**: Close the application, reopen it, and confirm each product reports the state it actually reached; confirm a failed run can be retried without duplicating a package or an approval.

**Acceptance Scenarios**:

1. **Given** a product whose generation failed, **When** the user reopens the application, **Then** the product is shown as failed with the reason and an available retry, and no package is presented as existing.
2. **Given** a completed, approved product, **When** the user archives it, **Then** it is removed from the active list and its history remains readable.
3. **Given** a retry of a failed run with the same operation key, **When** the retry completes, **Then** no duplicate product, package, or audit entry is created.

---

### User Story 6 - Prepare a product for publication without publishing it (Priority: P3)

A user prepares a listing: title, description, category, and a pricing proposal, all derived from the approved specification and package. They review it and produce an export pack. The system records the pack as awaiting manual publication and never claims the product is listed.

**Why this priority**: Publication is the commercial endpoint but carries the most external risk. It belongs behind explicit approval and, for this release, ends at a manual export.

**Independent Test**: Prepare a listing from an approved package. Confirm the resulting status is a manual-publication state, that no external request is made, and that no field in the UI or API claims the product is live.

**Acceptance Scenarios**:

1. **Given** an approved package, **When** the user prepares a listing, **Then** a draft listing is produced with title, description, category, and price proposal, all traceable to the approved revision.
2. **Given** a prepared listing, **When** the user generates the export, **Then** the system records `manual_publication_required` and performs no external network action.
3. **Given** any product without a current passing QA report bound to its exact package, **When** the user attempts to prepare a listing, **Then** the attempt is refused.

---

### Edge Cases

- **Generation exceeds limits**: a specification or output larger than the factory's declared caps must fail with a named limit, not truncate silently or hang.
- **Provider returns malformed structured output**: rejected and reported; must not be partially persisted as a specification revision.
- **Revision changes mid-generation**: the run must fail closed rather than package files derived from a superseded revision.
- **Two concurrent generation requests for the same product**: the second must not produce a second package or a duplicate audit entry.
- **Sandbox unavailable** (no Docker daemon, denied user namespaces, non-root requirement unmet): application-level checks report `not_run`/`unverified`; the product must remain unapprovable on that basis.
- **Cancellation during generation**: the run reaches a terminal cancelled state, partial artifacts are not downloadable as a finished product.
- **Account deletion with products present**: specifications, revisions, packages, and artifacts are purged under the existing deletion safeguards, leaving a minimal audit record.
- **Restoring a stale backup**: must not revive revoked sessions or reinstate previously approved states as current.
- **Package tampered with after approval**: download refused; approval reported stale.
- **AI provider returns a secret or credential in generated content**: the secret scan blocks the package regardless of the model's confidence.

## Requirements *(mandatory)*

### Functional Requirements

**Specification authoring**

- **FR-001**: The system MUST let an owner create a product specification from a natural-language idea for each supported product type, and MUST record which product type was chosen.
- **FR-002**: Every specification field MUST carry provenance identifying it as the user's input, an AI assumption, a verified fact, or an owner decision.
- **FR-003**: The system MUST list missing or incomplete required information as actionable warnings, and MUST NOT silently invent content to satisfy a required field.
- **FR-004**: Editing a specification MUST create a new immutable revision; prior revisions MUST remain readable and MUST never be mutated in place.
- **FR-005**: Approval MUST bind to one exact revision and its content hash. If the revision changes, prior approval MUST no longer authorize generation.
- **FR-006**: The system MUST refuse approval while required fields are incomplete, naming each missing item.

**Generation**

- **FR-007**: Generation MUST run only against the current approved revision, verified by revision identity and content hash at run time.
- **FR-008**: The system MUST produce, for each supported product type, a package containing the product files, a manifest with per-file checksums, and documentation including installation instructions.
- **FR-009**: Generation MUST be deterministic: for an identical approved revision and identical inputs, the resulting archive MUST be byte-identical.
- **FR-010**: Generation MUST be bounded by declared limits on file count, per-file size, and total archive size, and MUST fail with the specific limit named when exceeded.
- **FR-011**: Generation MUST NOT include secrets, private environment values, credentials, or private keys in any produced artifact.
- **FR-012**: A generation run MUST be cancellable and MUST reach a terminal state of completed, failed, or cancelled.
- **FR-013**: Repeated or concurrent generation for the same product with the same operation key MUST NOT create duplicate packages or duplicate audit entries.

**AI assistance**

- **FR-014**: All AI access MUST go through the existing provider abstraction, and the system MUST report the provider identity, model, availability, and verification state with every AI-derived result.
- **FR-015**: When no capable provider is configured, the system MUST state that only the deterministic offline stub is available AND MUST mark all such output unverified.
- **FR-016**: AI calls MUST enforce a bounded timeout and MUST surface provider failure explicitly rather than returning substituted content.
- **FR-017**: AI-derived structured content MUST be schema-validated before persistence; invalid output MUST be rejected, not stored.
- **FR-018**: AI output MUST NOT advance a product to an approved, packaged, or published state without explicit human acceptance.

**Validation and quality**

- **FR-019**: The system MUST run a documented, enumerated set of quality checks and MUST report each check individually with an identifier, a status of passed, failed, not-applicable, not-run, or unverified, and a severity.
- **FR-020**: A check that could not be executed MUST be reported as not-run or unverified and MUST NOT be counted as passed.
- **FR-021**: Approval and download of a finished product MUST require a current passing QA report bound to the exact package being approved.
- **FR-022**: Every failed check MUST name the failing check and a concrete corrective action.
- **FR-023**: Where a safe automated repair exists for a failed check, applying it MUST be an explicit, recorded, reviewable change followed by re-running the affected checks.
- **FR-024**: The system MUST scan produced packages for credentials and for unresolved placeholder text, and MUST block approval on a hit.

**Packaging and delivery**

- **FR-025**: The system MUST produce a downloadable archive whose integrity is verified at read time.
- **FR-026**: The system MUST refuse delivery of a package that changed after the approval that authorized it.
- **FR-027**: The system MUST record, for each delivered package, the approved revision identity, revision content hash, and package hash.
- **FR-028**: The system MUST NOT itself extract generated archives onto the host filesystem as part of product delivery.

**Product lifecycle**

- **FR-029**: Each product MUST occupy exactly one lifecycle state at a time, drawn from: Draft, Planning, Generating, Validation, Needs Revision, Ready for Review, Approved, Packaged, Published, Archived, Failed.
- **FR-030**: The system MUST reject transitions that are not in the permitted transition set, and MUST record every transition with actor, timestamp, and reason.
- **FR-031**: `Published` MUST be reachable only through an explicit human approval bound to the exact package, and MUST NOT be inferred from a local status change or an export being prepared.
- **FR-032**: Preparing a listing or export pack MUST NOT, by itself, change a product's state to Published.
- **FR-033**: A failed run MUST be retryable without creating duplicate products, packages, or audit entries.

**Publication preparation**

- **FR-034**: The system MUST derive a draft listing — title, description, category, and a pricing proposal — from the approved revision and package.
- **FR-035**: The system MUST mark any export pack as requiring manual publication and MUST NOT perform an external listing action.
- **FR-036**: The system MUST refuse to prepare a listing for any product lacking a current passing QA report bound to its exact package.

**Security, privacy, and integrity**

- **FR-037**: Every factory operation MUST be authorized server-side against the authenticated owner, and client-supplied owner identity MUST be ignored.
- **FR-038**: Every product, specification, revision, package, and artifact MUST be owner-scoped and inaccessible to any other owner.
- **FR-039**: Generated code MUST NOT execute unrestricted on the host; any execution MUST occur in the isolated sandbox and MUST be reported as unverified when that isolation is unavailable.
- **FR-040**: Factory runs MUST be recorded in the audit trail, and API responses and logs MUST NOT expose credentials, tokens, or private environment values.
- **FR-041**: An emergency stop MUST halt consequential factory execution, MUST be auditable, and MUST require explicit authorized confirmation to clear.
- **FR-042**: Account deletion MUST purge factory-owned records and artifacts under the existing deletion safeguards while retaining a minimal audit record.
- **FR-043**: Restoring a stale backup MUST NOT revive revoked sessions or reinstate previously approved states as current approvals.

**Product types**

- **FR-044**: The system MUST support the product types it can actually generate and validate, and MUST refuse speculatively typed products rather than producing empty packages. Initial supported set: e-book (PDF), spreadsheet workbook, template pack, Python tool, and website/application asset.

### Key Entities

- **Product**: a user's product project; holds identity, owner, product type, current lifecycle state, and links to its specification and jobs.
- **Product Specification**: the intent for a product; carries the typed content, completeness state, and per-field provenance.
- **Specification Revision**: an immutable snapshot of a specification; carries a revision number, a content hash, provenance, and the approval state bound to that exact revision.
- **Generation Job**: one attempt to produce product files from an approved revision; carries stage, attempt count, cancellation state, and failure classification.
- **Quality Report**: the enumerated check results for one generated package; carries per-check identifier, status, severity, and suggested repair.
- **Package**: the produced deliverable for an approved revision; carries the manifest with per-file checksums, the archive hash, and the binding to the revision.
- **Listing Draft**: a publication proposal derived from an approved package; carries title, description, category, price proposal, and the manual-publication state.
- **Lifecycle Transition Record**: an audit entry for a state change, naming actor, timestamp, from-state, to-state, and reason.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A user can complete the full journey — idea, specification, approval, generation, validation, packaging, download — for at least one product type without any developer intervention or manual command-line step.
- **SC-002**: 100% of downloaded packages carry a passing quality report bound to the exact approved revision, and 0% of packages are deliverable without one.
- **SC-003**: Repeating generation for an identical approved revision and inputs yields byte-identical archives in 100% of attempts.
- **SC-004**: 100% of checks that could not run are reported as not-run or unverified; 0% are represented as passed.
- **SC-005**: 0% of AI-derived content reaches an approved or published product state without explicit human acceptance.
- **SC-006**: 0% of products are represented as Published without a human approval bound to the exact package.
- **SC-007**: A new user can reach a first approved specification without reading repository documentation, evidenced by a task-completion check with at least 4 of 5 first-time participants succeeding unaided.
- **SC-008**: Every product type the system advertises as supported can be generated, validated, and downloaded on the supported platform matrix; any type that cannot is not advertised.
- **SC-009**: No credential, private environment value, or private key appears in any generated package across the full regression suite.
- **SC-010**: `docs/FEATURE_MATRIX.md` states each factory capability's status in a way that matches the observed behavior of the corresponding tests, with zero known contradictions at release.

## Product Lifecycle States

Eleven states with a permitted transition set. Each transition is testable and recorded.

| State | Meaning | Permitted next states |
|---|---|---|
| **Draft** | Product exists with no usable specification yet | Planning, Archived |
| **Planning** | Specification being authored or revised | Draft, Ready for Review, Failed, Archived |
| **Generating** | Generation job running against an approved revision | Validation, Failed |
| **Validation** | Quality checks running on generated files | Ready for Review, Needs Revision, Failed |
| **Needs Revision** | Checks failed; repairs or specification changes required | Planning, Generating, Archived |
| **Ready for Review** | Files generated and checks passed; awaiting human acceptance | Approved, Needs Revision, Archived |
| **Approved** | An exact package accepted by the owner | Packaged, Needs Revision, Archived |
| **Packaged** | Downloadable archive produced and integrity-verified | Published, Archived |
| **Published** | Human-approved publication recorded; external listing remains manual | Archived |
| **Archived** | Retired from active use; history retained | *(terminal)* |
| **Failed** | A run failed; reason recorded; retry available | Planning, Generating, Archived |

Rules: exactly one state at a time; transitions outside the table are rejected; `Published` is unreachable without an approval bound to the exact package; preparing an export pack does not itself enter `Published`.

## Security and Approval Boundaries

- **Authentication and authorization**: factory operations require an authenticated session; authorization is enforced server-side from that session; client-supplied owner identity is ignored.
- **Tenant isolation**: every factory record is owner-scoped. Where the PostgreSQL backend is used, existing row-level security remains enabled and forced, with business queries running on a role that cannot bypass it.
- **Generation isolation**: generated code is never executed unrestricted on the host. Execution is confined to the isolated sandbox; if the sandbox is unavailable, dependent checks are `not_run`/`unverified` and the product cannot be approved on that basis.
- **Artifact storage**: artifacts are stored under server-derived, owner-scoped keys or paths. In cloud mode, private object storage is used and downloads are served only after authorization.
- **Archive safety**: archive creation rejects unsafe paths; the system does not extract generated archives onto the host as part of delivery. Any future extraction must be bounded and traversal-safe.
- **Resource limits**: file count, per-file size, total archive size, job attempts, specification size, and AI call timeout are all bounded and named on breach.
- **Dependency validation**: generated projects declare their dependencies; the system does not resolve or install third-party packages during generation, and dependency findings surface as check results.
- **Secret protection**: packages are scanned for credentials, private keys, tokens, and unresolved placeholders; a hit blocks approval.
- **Audit**: consequential actions (approval, generation, repair, download, state change, deletion) are recorded with actor, timestamp, and reason.
- **Approval-bound actions**: approval, download of an approved package, listing preparation, and any publication are bound to the exact package and revision; a changed artifact invalidates the approval.
- **Emergency stop**: a stop halts consequential factory and worker execution, is audited, is covered by an automated test, and requires explicit authorized confirmation to clear.
- **Backup and recovery**: factory records participate in the existing backup and restore procedures; a restored stale auth database must not revive revoked sessions.
- **Privacy and deletion**: retention follows the documented policy; users can export their data; account deletion purges factory records and artifacts while retaining a minimal audit record.

**Prohibited representations.** The system MUST NOT fabricate or imply: generated products that were not produced, successful builds that did not run, marketplace listings that do not exist, orders, customers, revenue, payments, or settlements. Simulated, pending, verified, blocked, and failed operations MUST be visibly distinguished.

## Error and Failure Scenarios

| Scenario | Required behavior |
|---|---|
| AI provider unavailable | Explicit statement that only the stub is available; output marked unverified |
| AI provider timeout | Bounded failure with provider error; no partial persistence |
| AI output fails schema validation | Rejected with the validation errors; specification unchanged |
| Specification incomplete at approval | Refused, naming each missing item |
| Revision changed during generation | Run fails closed; no package bound to a superseded revision |
| Generation exceeds a declared limit | Fail with the specific limit named |
| Sandbox unavailable | Dependent checks `not_run`/`unverified`; product not approvable on that basis |
| Package changed after approval | Download refused; approval reported stale |
| Generation cancelled | Terminal cancelled state; partial artifacts not deliverable |
| Duplicate/concurrent run | No duplicate package or audit entry |
| Secret detected in output | Check fails; approval and finished-product download blocked |
| QA report missing or stale | Listing preparation and approval refused |
| Emergency stop active | Consequential dispatch blocked and reported |
| Restore of stale backup | Session revocation required; stale approvals not treated as current |

## Data Integrity Requirements

- Revision content hashes MUST be stable and MUST change when any governed field, including provenance, changes.
- Approval MUST reference an exact revision identity and hash; hash mismatch MUST invalidate the approval.
- Package manifests MUST list per-file checksums, and verification MUST fail on any mismatch.
- Operation keys MUST make generation, repair, and approval idempotent under retry.
- Audit entries MUST be sufficient to reconstruct which revision, package, and approval produced a given deliverable.
- Lifecycle transitions MUST be individually recorded so that a product's history is reconstructible.
- Deletion MUST NOT leave a dangling reference that presents a deleted product as available.

## MVP Scope

The first release is a **single vertical slice for one product type**, proving the workflow end to end rather than demonstrating breadth.

**In scope**:

1. Product creation with a selected product type.
2. Idea-to-specification authoring with per-field provenance and completeness warnings.
3. Append-only revision history and approval bound to one exact revision.
4. Generation for **one** product type, starting with the e-book (PDF) path, which is deterministic and requires no sandbox execution to validate.
5. The enumerated QA battery with per-check statuses, and honest `not_run`/`unverified` reporting.
6. Package production with manifest checksums, secret and placeholder scanning, and a deterministic, bounded archive.
7. Approved, integrity-verified download.
8. Durable product state across restarts, with retry of a failed run.
9. Every requirement above enforced under owner-scoped authorization and audit.

**Explicitly deferred**: conversational modification of generated application code; multi-type generation beyond the chosen slice; scheduling and background progress reporting; publication and hosting integration; full application templates beyond what the chosen slice exercises.

## Out of Scope

- Conversational editing of generated application code, and any revision loop against generated source files.
- Generating arbitrary third-party dependencies into packages, or installing dependencies during generation.
- Live hosting, DNS, TLS, or deployment of generated applications; no hosting provider is integrated.
- Automated marketplace listing, publication, or sale, and any external network action to publish.
- Live payments, refunds, or settlement of any kind.
- Executing generated code on the host outside the isolated sandbox.
- Multi-tenant enterprise features: SSO, organization accounts, role hierarchies beyond owner.
- Performance benchmarks or throughput targets — no evidence exists to justify them.

## Dependencies

- **Constitution** (`.specify/memory/constitution.md`, v0.1.0-draft) — governance for this specification.
- **Existing specification engine** — typed model, provenance, append-only revisions, exact-revision approval.
- **Existing factory and QA path** — generation, the check battery, safe repair, packaging, approval binding.
- **Existing application generator** — allow-listed templates; used only to the extent the MVP slice requires it.
- **Existing provider abstraction** — offline stub plus optional hosted/local providers; the MVP must be fully exercisable with the stub alone.
- **Existing storage abstraction and schema migration chain** — SQLite local mode and optional PostgreSQL/S3 cloud mode.
- **Existing authorization and audit machinery** — owner scoping, operation keys, audit records.
- **Documentation correction** — `docs/FEATURE_MATRIX.md` must be reconciled with observed behavior (see Open Questions).

## Assumptions

- The product specification engine, exact-revision approval, factory generation, QA battery, packaging, and revision-bound approval described above exist. This is supported by source inspection and by **19 passing specification tests and 4 passing generator tests** executed against this baseline; it is *not* taken from documentation, which contradicts it in two places.
- The e-book (PDF) path is a suitable MVP slice because it is deterministic and its validation does not depend on a Docker sandbox.
- The user is an authenticated single owner operating a local-first deployment; multi-user concurrency at scale is not an MVP concern.
- A configured hosted or local model is optional; the factory's deterministic paths must produce a usable result without one.
- Existing rate limits, size caps, and timeouts are the appropriate default bounds; this specification does not invent new numeric performance targets.
- No new third-party runtime dependency is required for the MVP.

## Assumptions and Open Questions

Recorded rather than resolved, per the constitution's requirement that documentation reflect actual behavior.

1. **`docs/FEATURE_MATRIX.md` contradicts the code in two material rows.** It records *Structured, versioned Product Specification Engine* as `NOT_IMPLEMENTED` and *Full multi-page website or SaaS generator* as `NOT_IMPLEMENTED`. Against baseline `9763d92`, `tests.test_product_specifications` passes 19/19 (typed model with provenance, append-only revisions, completeness-gated approval, exact-revision factory binding) and `tests.test_app_generator` passes 4/4 (eight allow-listed templates building complete, launchable projects packaged by the factory). The addendum that contains these rows is dated against an earlier baseline (`d6802e0`), but it has not been superseded in the file. **Question**: should the matrix be corrected as part of this feature, and is that a permitted documentation change given the constitution now names `FEATURE_MATRIX.md` as canonical?
2. **`docs/WEBSITE_SAAS_GENERATOR.md` documents a capability the matrix calls absent.** The generator is real and tested, but it produces from an allow-list rather than from adaptive generation. **Question**: is the intended "AI Product Factory" defined by adaptive generation of arbitrary applications, or by a robust, trustworthy allow-listed generator with a conversational revision layer? This choice materially changes the MVP and should be settled in clarification.
3. **The sandbox requires privileged host configuration** (non-root POSIX user, Docker with a dedicated rootless socket, immutable image digest). On a typical local install these are absent, so application-level QA checks will report `unverified` for most users. **Question**: is "honest unverified reporting" acceptable as the MVP default for application products, or must the MVP require the sandbox for those checks?
4. **The AI draft path is a callback on the specification engine**, defaulting to the deterministic stub. The practical difference between "AI helped write this" and "a template was filled in" depends entirely on operator provider configuration. **Question**: should the MVP require a real provider for any user-visible "AI-generated" label, or is clearly labeled stub output acceptable?
5. **Factory job execution is initiated explicitly.** There is no scheduler in the local mode. **Question**: does "the factory runs" mean on-demand execution is sufficient for v1, with background scheduling deferred?
6. **`docs/KNOWN_LIMITATIONS.md` and `docs/THREAT_MODEL.md` retain historical statements** that no longer match current code (for example the threat model's "No emergency-stop mechanism exists yet", where an orchestrated emergency stop is now implemented and enforced in the cloud worker). Not resolved here; noted so that the spec does not inherit stale claims.

*No `[NEEDS CLARIFICATION]` markers are used: each open question has a defensible default documented above, and the substantive scope question (item 2) is raised for clarification rather than blocking the specification.*
