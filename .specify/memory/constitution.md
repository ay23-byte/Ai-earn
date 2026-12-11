# Ai-earn Constitution

## Core Principles

### I. Coherent Operating System, Not Isolated Demos

Ai-earn MUST behave as one integrated business operating system whose domains share identity,
authorization, storage, audit, and financial semantics. A capability is complete only when it is
reachable through the authenticated application, bound to the owner-scoped data model, covered by
the shared audit and idempotency machinery, and consistent with adjacent domains.

- New capability MUST extend an existing domain module and the schema migration chain; it MUST NOT
  be delivered as a parallel demo, a static mock screen, or an unauthenticated side channel.
- Cross-domain flows MUST reuse the established seams (`DatabaseBackend`, `UnitOfWork`,
  `ArtifactStore`, `state_audit`, `state_operations`) instead of introducing a second persistence or
  authorization path.
- Where a domain is deliberately bounded (for example manual-only publication or local-only
  deployment handoff), the boundary MUST be visible in code, in the API response, and in the UI.
- Editors and reviewers MUST reject a feature whose only evidence is a screen that renders fixed
  data, a handler that reports success without performing the operation, or a button with no
  wiring.

Rationale: the repository already carries a large, tightly coupled domain surface where financial
and audit invariants span tables. Disconnected demonstrations have repeatedly been the source of
false progress signals in this project's own audits.

### II. Truthful Business Data

Ai-earn MUST never fabricate or imply revenue, customers, orders, payments, settlements,
marketplace activity, or business performance. Every figure shown to an operator MUST be
attributable to a stored record and MUST carry its verification state.

- The canonical distinction is: `sample`, `simulated`, `estimated`, `unverified`, `pending`,
  `verified`, and `production`. The existing field vocabulary (`verification`, `verified`,
  `cost_basis`, `estimated_only`, `manual_publication_required`, `draft_unverified`,
  `synthetic`) MUST be preserved in meaning wherever new code touches those records.
- A local record MUST NOT be presented as evidence that an external action occurred. A completed
  local task, a drafted proposal, a generated invoice PDF, or a synced marketplace order MUST NOT
  be described as delivered, sent, published, or settled.
- Financial aggregates MUST remain integer minor units (paise) with integer arithmetic only; no
  floating-point monetary value may be introduced into a ledger, invoice, settlement, or
  analytics path.
- Income MUST NOT be marked verified from a client-side success screen, a screenshot, a manual
  claim, a sandbox webhook, or a CSV match alone. Verification requires explicit operator
  confirmation against settled evidence.
- Demo or seed data MUST NOT be mixed into an operator's real records, and any sample surface MUST
  be labelled as such in the same view that renders it.
- Dashboards and reports MUST NOT present pipeline estimates, unverified sales, and settled cash in
  an undifferentiated total.

Rationale: settlement honesty is the project's central safety boundary. The codebase already
enforces it in places (explicit `verified` flags, evidence-bound verification, separation of
estimated and settled money); this principle makes that discipline mandatory rather than local.

### III. Human Approval and Irreversible Actions

No outward-facing or financially consequential action may be executed by Ai-earn without an
explicit, attributable human authorization bound to the exact artifact being acted on.

- Human approval MUST be required before: sending any external communication, listing or
  publishing a product or website, publishing to any marketplace, initiating a payment or refund,
  making a purchase, or executing any other irreversible external action.
- AI-generated drafts MUST NOT silently transition into external actions. A draft is an artifact
  for review, never a queued side effect.
- Approvals MUST be bound to the precise artifact revision (for example the approved specification
  revision, the QA-passing package hash, or the stored change set). If the underlying artifact
  changes after approval, the approval MUST become invalid and the action MUST fail closed.
- Consequential operations MUST be idempotent and recorded with an operation key and an audit
  entry, so that a retry cannot duplicate an external effect.
- Consent records that merely record intent are insufficient: an approval surface that changes no
  execution gate MUST be labeled as consent-only and MUST NOT be described as execution.

Rationale: the repository already implements revision-bound approval for product factory
publication and deployment, and keeps generic business-tool approvals consent-only with execution
disabled. This principle locks in that pattern for all future consequential actions.

### IV. Security, Privacy, and Tenant Isolation

Ai-earn MUST deny by default, authorize server-side, and isolate every record by owner.

- Authentication and session handling MUST use the existing local auth model (salted password
  hashing, digest-only session tokens, HttpOnly/SameSite cookies, CSRF protection) or a strictly
  stronger cloud equivalent. Session and rate-limit state MUST NOT be bypassed by new endpoints.
- Authorization MUST be enforced server-side from the authenticated session. Client-supplied owner
  identifiers MUST be ignored. In PostgreSQL mode, row-level security MUST remain enabled and
  forced, and business queries MUST run on a role that cannot bypass it.
- The local server MUST remain loopback-only. No change may introduce a LAN bind, tunnel, reverse
  proxy, or public exposure of the local application, its SQLite files, or its private directory.
- Secrets, tokens, credentials, API keys, and private keys MUST NOT be committed, logged, embedded
  in the UI, returned in API responses, or written to artifacts. Configuration MUST be read from
  the environment, and diagnostics MUST redact sensitive values.
- All outbound fetches to user-influenced URLs MUST pass the existing SSRF guard semantics:
  canonicalization, rejection of loopback, private, link-local, multicast, reserved, and
  metadata addresses, including checks on resolved addresses, with redirects not followed into
  private space.
- Inputs MUST be validated at the domain boundary with bounded lengths, enumerated states, and
  explicit error types. File handling MUST be bounded by size and type and MUST resolve paths
  inside an approved root without traversal.
- Card data MUST NOT be stored. Payment integration MUST remain sandbox-only until the live gate is
  separately authorized.
- Audit records MUST capture consequential state changes, and logs MUST NOT become a leakage
  channel for personal data or secrets.
- Hosted and backup encryption MUST rely on managed KMS or an equivalent approved mechanism; the
  in-repo PBKDF2 keystream wrapper is a local stdlib mitigation and MUST NOT be represented as
  production-grade encryption.

Rationale: these controls exist and are exercised in the current tree. Restating them as
non-negotiable prevents a future change from quietly widening the trust boundary.

### V. AI Output Is Untrusted Until Validated

Every AI-produced value MUST be treated as untrusted input to the system, never as a fact and
never as an authorization.

- AI access MUST go through the provider abstraction (`AIProviderConfig` / `ProviderBase`), which
  supports the deterministic offline stub, an optional loopback Ollama endpoint, and configured
  hosted providers. New AI features MUST NOT call a provider directly.
- Provider status, availability, and verification state MUST be reported explicitly to the caller
  and to the operator. An unconfigured provider MUST be surfaced as unconfigured, not silently
  emulated as success.
- Every AI call MUST have a bounded timeout, MUST handle transport and schema failure explicitly,
  and MUST degrade to a clearly labeled failure rather than a fabricated answer.
- AI output MUST be schema-validated and content-checked before it is persisted as a structured
  record, and it MUST be labeled as AI-generated and unverified unless independent evidence is
  attached.
- Untrusted text (fetched pages, feeds, user documents) MUST be treated as data and sanitized
  before it reaches a prompt, so that instructions embedded in source content cannot alter tool
  behavior.
- AI MUST NOT claim that an action was completed when only a draft was produced, and AI MUST NOT
  be granted the ability to execute consequential operations without the approval gate in
  Principle III.

Rationale: the current implementation deliberately labels stub and provider output as
`draft_unverified` and keeps tool execution separate from chat. That separation is a feature to be
preserved, not a limitation to be optimized away.

### VI. Engineering, Data, and Operability Standards

The existing architecture MUST be respected and extended, not replaced.

**Architecture.** The system remains a modular monolith with a local-first SQLite mode and an
optional PostgreSQL/S3 cloud mode. Microservice extraction, a message broker, and an ORM rewrite
are out of scope unless a future amendment justifies them with evidence. Local mode MUST remain
Python-standard-library-only at runtime; optional cloud and Postgres dependencies stay in their
separate requirement files.

**Compatibility.** Public CLI commands, HTTP response envelopes, environment variable names, and
stored record shapes MUST remain backward compatible, or the change MUST ship with an explicit
migration and a documented breaking-change note. Storage backend selection MUST fail closed:
selecting PostgreSQL or S3 MUST never silently fall back to SQLite or local disk.

**Migrations.** Every schema change MUST be an additive, ordered migration that first takes a
verified non-overwriting backup and holds a write lock through validation and commit. A migration
MUST NOT destroy or silently reinterpret existing operator data. Downgrades are not assumed; a
rollback plan MUST be documented.

**Data integrity.** Cross-domain writes MUST occur inside one transaction with the audit and
operation records that describe them. Client-supplied identity MUST never seed an authorized
transaction.

**Workers.** Background work MUST run on the durable, lease-fenced queue rather than an in-process
thread holding a user session. A worker MUST claim with an atomic lease, heartbeat, classify
failures, retry with backoff, and reclaim expired leases. Any external side effect MUST be
idempotent and fenced by lease identity.

**Failure handling.** Errors MUST be typed and actionable. Startup MUST fail closed on missing
credentials, unreachable storage, or schema mismatch. Graceful shutdown MUST drain in-flight work.

**Operations.** Observability MUST remain read-only and secret-free, with structured logs and the
existing ops endpoints. Backup, restore, and recovery procedures MUST be documented and
rehearsable; a backup that has never been restored is not evidence of recoverability.

Rationale: ADR-001 through ADR-008 in `docs/ARCHITECTURE_DECISIONS.md` record these choices.
Elevating them prevents churn and constrains future speculative rewrites.

### VII. Development Workflow, Quality Gates, and Review

**Tests.** Every behavior change MUST ship with automated tests that fail before the change and
pass after. The suite already spans domain units, HTTP API, security, migration, backup/restore,
and cross-platform cases; new work MUST extend the relevant layer rather than relying on manual
verification. Where a database, provider, or platform is unavailable, the test MUST skip
explicitly and the limitation MUST be reported, never silently converted into a pass.

**Quality gates.** The gates are `ruff`, `mypy` (including the configured strict scope),
`compileall`, `tools.security_check`, the dependency audit, and the full unittest suite, on both
Ubuntu and Windows across supported Python versions. Tests MUST NOT be weakened, skipped, or
rewritten to obtain a passing pipeline. The lint and type scope is intentionally incremental;
scope may be expanded as modules are cleaned, and MUST NOT be narrowed.

**Evidence.** A passing CI run establishes that the software builds and its automated checks pass.
It does NOT establish production readiness, deployment, payment enablement, user acceptance, or
income. Release claims MUST cite the exact commit and the actual observed results.

**Workflow.** Work proceeds on a focused branch through a pull request with review. History
MUST NOT be rewritten and force-pushes to shared branches are prohibited. Commits MUST be scoped
and reviewable.

**Spec-driven change.** Materially new requirements, designs, and task breakdowns SHOULD be
produced through the Spec Kit workflow (`/speckit.specify`, `/speckit.plan`, `/speckit.tasks`,
`/speckit.implement`) so that intent, design, and tasks stay traceable. The constitution governs
those artifacts and MUST be consulted before planning.

**Documentation.** Documentation MUST describe actual behavior. When behavior changes, the
affected document, the feature matrix status, and any release checkpoint MUST be updated in the
same change. Dated reports are historical evidence and MUST NOT be presented as current state.

**User experience.** The product MUST provide a consistent, responsive, accessible experience.
Fake controls, dead links, hardcoded success states, unexplained empty panels, and dashboards that
imply data they do not have are defects, not placeholders. Loading, empty, and error states MUST
be explicit. Accessibility regressions against the existing automated audit are blocking; automated
audit results do not substitute for human keyboard and screen-reader acceptance.

## Status Vocabulary

Every capability claim in code, documentation, and review MUST use this vocabulary, and MUST NOT
upgrade a capability without evidence. This vocabulary grades *capability maturity*; it is distinct
from the *data verification states* in Principle II (`sample`, `simulated`, `estimated`,
`unverified`, `pending`, `verified`, `production`), which grade the trustworthiness of a stored
record. A capability and the records it produces MUST each be labelled on their own scale.

- **Verified** — implemented, reachable, and covered by automated tests with evidence recorded
  against an exact commit.
- **Implemented, insufficiently tested** — code exists and works in observed use but lacks
  meaningful automated coverage for the claimed behavior.
- **Partial** — some acceptance criteria are met and others are not; the gap MUST be stated.
- **Experimental** — disposable or pre-release; MUST NOT be relied on for real records or money.
- **Planned / documented only** — designed or described, not built.
- **Blocked** — requires an external actor, credential, approval, or infrastructure.

## Development and Review Standards

**Required.** Correctness against this constitution, tests for new behavior, owner-scoped
authorization on every new data path, auditability of consequential actions, and migration safety
for schema changes.

**Required disclosure in a pull request.** Which principles are touched; what data classification
applies (sample, simulated, unverified, verified); whether any new external side effect exists and
how it is approved and made idempotent; what tests were run with actual results; and what remains
unverified.

**Mandatory refusal.** A reviewer MUST block a change that: presents unverified data as revenue;
lets AI output trigger an external action without approval; introduces a second auth, storage, or
payment path; weakens a security control or a test to obtain green checks; introduces
floating-point money; or claims production, deployment, or payment readiness without evidence.

**AI agent obligations.** An agent working in this repository MUST read this constitution before
planning or implementing, MUST NOT invent capabilities, MUST NOT describe unimplemented behavior as
complete, MUST NOT fabricate test results, MUST NOT enable live payments, and MUST leave
consequential external actions to human approval. When a requested change conflicts with a
principle, the agent MUST stop and report the conflict rather than proceed.

## Governance

This constitution supersedes conflicting local convention and ad-hoc practice. Where a document,
comment, or habit contradicts it, the constitution prevails and the other artifact should be
corrected.

**Amendment procedure.** Any contributor may propose an amendment through a pull request that
changes only this file and states the motivation, the affected principles, and a migration or
compliance impact assessment for existing code. An amendment requires maintainer review and
explicit approval before merge. Amendments MUST NOT be bundled with feature implementation.

**Versioning.** Semantic versioning applies to this document. MAJOR for removal or incompatible
redefinition of a principle, MINOR for a new principle or materially expanded obligation, PATCH for
clarification and wording. Every amendment MUST update the version line and add an Amendment Log
entry naming the change.

**Compliance review.** Reviewers MUST verify compliance as part of normal code review. Complexity,
scope expansion, or a new architectural seam MUST be justified against this document. Repeated
violation of a principle indicates the principle or the practice is wrong and MUST be resolved by
explicit amendment, never by silent drift.

**Ratification.** This document is `0.1.0-draft`. It is not ratified. The `Ratified` field MUST
remain `pending` until a named maintainer records an explicit approval, at which point the
ratification date and the approved version are set together in one amendment.

**Amendment Log.**

| Version | Date | Change | Approval |
|---|---|---|---|
| 0.1.0-draft | 2026-12-11 | Initial project constitution replacing the Spec Kit template; drafted from repository inspection at `main` `3794b89`. | Pending maintainer ratification |

**Version**: 0.1.0-draft | **Ratified**: pending | **Last Amended**: 2026-12-11
