# Feature Specification: AI Product Creation Engine (Provider-Driven Generation)

**Feature Branch**: `feature/004-ai-product-creation-engine`
**Base**: merged `main` **`04bc2a989b995437dcd10ec05e3f90ecd0fff1e2`** (`04bc2a9`, PR #141 merge)
**Status**: M1 design/implementation record; M2 was explicitly approved and has completed its local acceptance gate on the current branch. Exact evidence and environment skips are recorded in `tasks.md`.
**Owner**: product owner (human)
**Constitution**: `.specify/memory/constitution.md` `0.1.0-draft`

---

## 0. Why this document leads with what already exists

The request asks for an "AI Product Creation Engine" that produces business websites, SaaS applications,
AI-powered web applications, digital tools and downloadable products, and states that these must not be
"a collection of static mockups or placeholder Python pages."

Repository inspection at `04bc2a9` shows that statement describes **something the tree already partly
does**. An organisation that re-derives the existing capability would duplicate it, which the constitution
forbids (Principle I). This specification therefore states the baseline from observed evidence, and scopes the
new work to the real gap. Every claim in section 1 was executed in this checkout, not inferred from
documentation.

---

## 1. Verified existing capability (measured at `04bc2a9`)

| Capability | Observed evidence | What it actually is |
|---|---|---|
| Deterministic application generator | `ai_earn/app_generator/` — 8 template families; a generated `online_course_platform` package is **24 real files, ~86 KB** | Real runnable source: WSGI app, JSON API, SQLite schema + migration, session/password security, responsive frontend, 5 test files. Not a mockup. |
| Parameterisation surface | `selection.py:build_application_config`, `templates.py:ApplicationTemplate` (`auth_enabled`, `roles`, `pages`, `record_kinds`, `record_permissions`) | One family is selected and re-parameterised. The *structure* of each family is fixed in Python; it is not authored per product. |
| Isolated execution of generated code | `product_qa.py:_test_suite` | `unshare` user+PID+mount+net namespace, `chroot` from tmpfs, read-only binds of `/usr /lib /bin`, project and interpreter mounted `ro`, `hidepid` proc, rlimits (CPU 60s, AS 768 MB, FSIZE 2 MB, NOFILE 64, NPROC 64), no inherited secrets. **Fails closed** when the sandbox is unavailable. |
| Generated-behaviour testing | observed run in this checkout | `5 generated tests passed in 0.863s inside a Linux user, PID, mount, and network namespace with read-only project/system/interpreter mounts.` |
| QA reporting | `run_product_qa`, `qa_report_valid_for_approval`, `update_browser_checks` | Static checks, secret scan, placeholder scan, broken-link check, dependency declaration check, reproducible package + manifest hashes, acceptance-criteria hydration. |
| Deterministic repair | `apply_safe_repair`, `add_repair_to_report` | **Exactly one** allow-listed repair (`responsive_layout` CSS append), with retest and repair history. |
| Preview | `ProductFactory.preview_job` | Transparent product metadata, acceptance rows, and for non-website types a **static, script-disabled** `preview.html` enforced at ≤24 000 bytes with `script-src 'none'` / `connect-src 'none'`. |
| Approval + release binding | `ProductFactory`, `product_specifications.py` | Revision-bound approval, QA digest binding, `ready_to_sell`, marketplace publication behind owner approval, deployment handoff manual-only. |
| Approval-first generation gate | `product_factory.py:_require_acknowledged_fit` (merged #141) | Generation of a blocking revision refused until the owner acknowledges the exact disclosed fit for the exact revision id **and** content hash. Fails closed. |
| AI provider abstraction | `ai_assistant.py`: `ProviderBase`, `StubProvider`, `OllamaProvider`, `OpenAICompatibleProvider`, `HostedProvider`, `AIProviderConfig` | Provider selection, `provider_info()`, `draft_unverified` labelling. Used by drafting, **not** by code generation. |
| Durable queue | `worker/cloud_worker.py` — lease, heartbeat, retry/backoff, reclaim | Worker infrastructure exists and is lease-fenced. |
| Storage seams | `DatabaseBackend` Protocol, `ArtifactStore` Protocol (`LocalArtifactStore`, `S3ArtifactStore`) | Dual-mode persistence exists. |

**Baseline suite**: `Ran 1424 tests in 980.435s` → `OK (skipped=50)`.

---

## 2. The actual gap

The gap is **not** "generate a working product." It is that the generator's *structure* is fixed in Python and
the AI provider is not involved in producing code. Consequently:

1. **Generation is not AI-authored.** Only 8 hardcoded families exist. A product whose requirements do not fit
   one of them cannot be produced at all — it can only be scored `unsupported` by Feature 003's evaluator.
   Nothing in the tree asks a provider to write application code, and nothing validates AI-authored code if it
   did.
2. **Repair is not general.** One CSS append is not a bounded repair loop. A build that fails for any other
   reason has no automated path.
3. **Preview is not running.** There is no way to boot the generated app and inspect it over HTTP. The
   generated project *does* ship a `serve` subcommand and passing WSGI tests, but nothing in Ai-earn starts it.
4. **Source inspection and generation history are absent.** Generated files exist inside an archive; there is
   no API to read them, diff two revisions of generated source, or list what was generated when.
5. **Lifecycle is partial.** Factory stages (`idea → … → ready_to_sell`) cover the post-specification half.
   Requirements capture, specification authorship, fit, acknowledgment and generation are separate subsystems
   with no single validated state machine.

---

## 3. Scope decisions (each one is a deliberate boundary, not an omission)

### 3.1 The AI authors *code*, but the engine remains the authority on what is safe to run

A provider may propose source files. It may never decide that those files are safe, may never widen the
sandbox, and may never mark its own output as verified. AI-authored output is `draft_unverified` until the
isolated sandbox and static analysis have actually run it. This is Principle V applied to code, and it is the
central design commitment of this feature.

### 3.2 Local mode stays Python-standard-library-only

The generated project runs in local mode. Therefore generated projects MUST remain stdlib-only and MUST NOT
require a package install to boot. **Consequence:** "dependency management" means *declaration, restriction
and verification*, not `pip install` of arbitrary packages. `ai_earn/app_generator/tests.py` already emits
`requirements.txt` / `requirements.lock`, and QA already checks declared dependencies.

### 3.3 Running preview is scoped to the isolated sandbox, loopback-only

Principle IV forbids LAN binds, tunnels and proxies in front of the local server. A "running preview" is
implemented as: boot the generated WSGI app **inside the existing namespace sandbox**, bound to loopback, and
proxy it to the authenticated Ai-earn session through an owner-scoped route with a hard lifetime. It is never
exposed beyond loopback and is never a second public surface. Where the sandbox is unavailable, the preview
MUST report itself unavailable rather than silently falling back to serving generated code on the host.

### 3.4 Two milestones, because this is too large to land honestly in one reviewable change

| Milestone | Contents | Rationale |
|---|---|---|
| **M1 (prior milestone)** | Provider-independent generation *engine*: adapter, plans, AI-authored source, static analysis, sandbox execution, bounded repair, file inspection, revision history and diff, running preview | Implemented as the prior milestone; its historical tasks and evidence remain below |
| **M2 (approved/current)** | Unified durable product lifecycle spanning idea → release approval | Product owner approved implementation; T067–T078 and the local acceptance gate are complete on the current branch. The exact run record and unconfigured-PostgreSQL skip are in `tasks.md` |

M1 deliberately left the persistent lifecycle out. The product owner **approved M2 implementation**; lifecycle
service, API integration, recovery, and v39 parity have now passed the local acceptance gate on the current branch.
The exact test counts and the explicit absence of live PostgreSQL evidence are recorded in the M2 section of
`tasks.md`; no cross-platform CI or external pentest is claimed here.

### 3.5 No live infrastructure, no spending, no deploy, no publish

Unchanged from prior features and restated because the request touches creation: no live provisioning, no
payment processing, no production deployment, no external publishing without separate explicit authorization.

---

## 4. User stories

### US1 — The owner can generate a product the templates cannot express (P1)

As an owner whose product does not fit one of eight families, I want the engine to author real source for my
requirements, so that the factory can build what my specification actually describes.

**Acceptance scenarios**

1. **Given** an approved specification whose requirements are not satisfied by the selected template, **When**
   the owner requests AI-authored generation, **Then** the engine produces a structured plan first, and only
   after the plan validates does it produce source files.
2. **Given** a provider returns source that would import a third-party package, **When** the engine validates
   it, **Then** the generated project is rejected with a named dependency violation and nothing is executed.
3. **Given** a provider returns a file path containing `..` or an absolute path, **When** the engine
   normalises it, **Then** the project is rejected and no file is written outside the workspace root.
4. **Given** a provider returns a project, **When** generation completes, **Then** the result is labelled with
   the provider, model, generation mode, and `verified: false`, and the label is persisted.

### US2 — Generated code is executed only inside the sandbox, and its results are real (P1)

As an owner, I want to know the product actually builds and its tests actually pass, so that "generated" is not
a euphemism for "wrote some text."

**Acceptance scenarios**

1. **Given** a generated project, **When** the engine builds and tests it, **Then** the tests execute inside the
   existing namespace sandbox and the report records the real output.
2. **Given** the sandbox cannot start, **When** the engine tries to execute, **Then** the build is reported
   **not executed** and the product cannot advance — never reported as passed.
3. **Given** generated code attempts to open a socket, **When** it runs, **Then** it fails inside the network
   namespace and the failure is attributed to the generated code.

### US3 — Repair is bounded and cannot loop forever (P2)

As an owner, I want a failing build retried automatically a bounded number of times, so that trivial failures
are fixed without my involvement and pathological ones reach me instead of burning resources.

**Acceptance scenarios**

1. **Given** a failed build with a repairable error, **When** the engine repairs, **Then** it applies at most
   the configured number of attempts, each repair is recorded with a diff, and each is followed by a full
   rebuild and retest.
2. **Given** the attempt limit is reached, **When** the engine stops, **Then** the product is `failed` with the
   last error preserved and no further attempt is made automatically.
3. **Given** a repair would require installing a dependency or widening permissions, **When** the engine
   evaluates it, **Then** the repair is refused.

### US4 — The owner can inspect and run the product before approving it (P1)

As an owner, I want to read the generated source and open the running product, so that approving is an informed
act rather than a formality.

**Acceptance scenarios**

1. **Given** a generated package, **When** the owner lists files, **Then** they see the real paths and sizes,
   and can read any single file.
2. **Given** the owner opens the preview, **When** the app boots, **Then** it serves over loopback inside the
   sandbox and the response is proxied into the authenticated owner-scoped session.
3. **Given** a second owner requests the preview, **When** they authenticate, **Then** they receive the same
   `404` as a nonexistent product.
4. **Given** the preview exceeds its lifetime or the sandbox is unavailable, **When** the owner opens it, **Then**
   the response states it is unavailable rather than serving unsandboxed code.
5. **Given** two generated revisions, **When** the owner requests a diff, **Then** per-file additions and
   deletions are returned and no content outside those revisions is included.

### US5 — Approval remains the only path to release (P1)

As an owner, I want AI never to release anything on its own, so that "AI built it" can never become "AI shipped it."

**Acceptance scenarios**

1. **Given** a QA-passing package, **When** the engine finishes, **Then** the product is in review, not
   released, and no marketplace, deployment or payment action has occurred.
2. **Given** an approved package, **When** the underlying artifact changes, **Then** the prior approval is
   invalid and the release action fails closed.
3. **Given** any engine path, **When** release is attempted without explicit owner approval, **Then** it is
   refused with a distinct code.

---

## 5. Functional requirements

### Generation engine

- **FR-001**: Generation MUST be driven by a provider adapter conforming to the existing `ProviderBase` seam. No
  new provider path may be introduced (constitution V).
- **FR-002**: The engine MUST produce a **structured generation plan** before source, validate it, and refuse
  to generate source from an invalid plan.
- **FR-003**: The plan MUST be schema-validated: bounded counts, bounded file sizes, declared file roles, and an
  explicit empty-plan rejection.
- **FR-004**: The engine MUST distinguish and persist `simulated`, `local` (deterministic template), and
  `external` (configured provider) generation modes, and MUST NOT present one as another.
- **FR-005**: With no provider configured, AI-authored generation MUST report an explicit unavailable outcome
  and MUST NOT substitute template output while claiming it is AI-generated.
- **FR-006**: The engine MUST support both the deterministic template path (existing, unchanged) and the
  AI-authored path, selected explicitly by the caller, never silently switched.

### Safety of AI-authored code

- **FR-007**: Every generated file path MUST be normalised and confined to the workspace root. Traversal,
  absolute paths, symlinks, and duplicate normalised paths MUST be rejected.
- **FR-008**: Generated projects MUST be stdlib-only. Any import outside the standard library MUST be rejected
  with the offending module named.
- **FR-009**: Generated code MUST NOT contain secrets, credentials, or references to host paths, and the secret
  scan MUST run before execution.
- **FR-010**: Generated code MUST be executed only inside the sandbox described in §1, and the engine MUST fail
  closed when that sandbox is unavailable.
- **FR-011**: The engine MUST NOT pass any production credential, user secret, or private project file into the
  generation workspace or the sandbox.
- **FR-012**: Static analysis (compile + import-graph check + secret scan + placeholder scan) MUST run before
  the sandbox executes anything.

### Build, test, repair

- **FR-013**: A build MUST record actual outcomes: `passed`, `failed`, or `not_executed`, with the raw output
  retained and bounded.
- **FR-014**: A build that did not execute MUST NOT be reported as passed, and MUST NOT permit the product to
  advance.
- **FR-015**: Repair MUST be bounded by a configured attempt limit, MUST record each attempt with a diff, and
  MUST rebuild and retest after each attempt.
- **FR-016**: Repair MUST NOT install dependencies, widen sandbox permissions, or modify files outside the
  generated project.
- **FR-017**: Build and preview execution MUST honour a wall-clock timeout and MUST be cancellable, leaving the
  product in a terminal state rather than half-applied.

### Preview and inspection

- **FR-018**: The owner MUST be able to list generated files with real paths and sizes, and read a single file's
  content, bounded by size.
- **FR-019**: A running preview MUST boot the generated app inside the sandbox, bound to loopback, with a hard
  lifetime, and MUST be reachable only through an authenticated owner-scoped route. The default hard lifetime
  is **300 seconds** (resolved decision D4).
- **FR-019a**: At most **one live preview per owner** MAY exist at a time. A second request while one is live
  MUST be rejected with `429 preview_limit` rather than silently replacing the running session.
- **FR-019b**: A preview MUST be cleaned up — process terminated, port released, session removed — on
  **expiration, explicit cancellation, and abnormal process failure**. Cleanup MUST leave no orphaned child
  process and no listening socket.
- **FR-019c**: An expired or cancelled preview MUST NOT be reused. A request after expiry MUST start a new
  isolated session with a new session id and a new port.
- **FR-019d**: A process restart MUST invalidate all preview sessions; no session survives restart, and no
  previously used port MAY be reused for a different generation.
- **FR-020**: Where the sandbox or preview cannot run, the route MUST report unavailability explicitly; it MUST
  NOT serve generated code on the host as a fallback, and MUST NOT retry with host execution.
- **FR-021**: The owner MUST be able to diff generated output between two revisions, per file, with additions
  and deletions bounded.
- **FR-022**: Generation history MUST be readable: when, by which provider/mode, and with which QA outcome.

### Approval and release

- **FR-023**: Nothing in this feature may publish, deploy, purchase, subscribe, spend, or send externally.
  Those actions remain behind the existing owner-approval gates and are out of scope here.
- **FR-024**: AI-authored output MUST be labelled `draft_unverified` until sandbox execution passes, and MUST
  carry its generation metadata in every API response that returns it.
- **FR-025**: Approval MUST remain bound to the exact artifact revision; a change after approval MUST invalidate
  it and fail release closed (existing behaviour, reasserted as a regression requirement).
- **FR-026**: The feature MUST reuse the existing approval gate rather than introducing a second one.

### Durable acceptance and cancellation (resolved decisions D3, and correction 2)

- **FR-032**: A generation request MUST be accepted only after **both** the generation record and its durable
  worker job are committed. If enqueue fails, the route MUST fail with `503 generation_enqueue_failed` and MUST
  NOT return `202`. A `queued` status may never be observed for a job that was not durably enqueued.
- **FR-033**: A generation MUST have a stable `generation_id` that is returned on the initial `202` and on every
  identical replay, and MUST be usable to read status before the worker has started.
- **FR-034**: `operation_key` MUST make acceptance idempotent: an identical replay (same key, same request hash)
  MUST NOT create a second generation or a second worker job, and MUST return `200` with the original
  `generation_id`. A replay with the same `operation_key` but a differing request payload MUST be rejected as a
  conflict rather than silently accepted.
- **FR-035**: The `202` body's status MUST be a **persisted** value read back after commit, not a literal
  echoed to the caller. Actual progress MUST be exposed by the generation status endpoint.
- **FR-036**: Generation MUST be cancellable. Cancellation semantics are defined in §12 and follow the existing
  `agent_hub.cancel_job` precedent: `queued` → terminal `cancelled` immediately; `leased`/running →
  `cancelling`, settled by the worker at either a heartbeat or the fenced completion write, so a fenced
  completion can never resurrect a cancelled generation.
- **FR-037a**: `ready` MUST be derived from persisted evidence, never from a worker's return value. A generation
  may be `ready` only if its attempt ledger holds a `passed` attempt, meaning the generated tests actually executed
  and passed inside the sandbox. `not_executed`, failed, cancelled and orphaned work MUST NOT become `ready`, and a
  refused readiness claim MUST fail closed with the reason recorded on the job. `verified` is set only on that
  evidence-backed path.
- **FR-037**: Cancellation MUST be owner-scoped and audited (who, what, when), MUST be idempotent, and MUST NOT
  delete artifacts already produced — it marks them unusable for approval rather than erasing evidence.
- **FR-038**: Cancellation MUST NOT require a schema change to `worker_jobs`. That table is provisioned outside
  the migration chain by `ensure_worker_schema()` (`cloud_worker.py:234`) and is shared with four unrelated job
  types, so cancellation is represented in the generation record and enforced by the existing lease-fencing
  predicate (`AND status='leased'`), not by adding a status value to a shared, unmigrated table.

### Integration

- **FR-027**: Generation MUST remain gated by the Feature 003 fit acknowledgment: an unacknowledged blocking
  revision cannot be generated by the AI path either.
- **FR-028**: Owner isolation MUST apply to every new read and write path, enforced server-side.
- **FR-029**: The existing deterministic generation output MUST remain byte-identical for an unchanged
  specification (no behavioural change for existing products).
- **FR-030**: No new runtime dependency may be added to local mode; optional dependencies stay in their
  existing separate requirement files.

### Lifecycle (M2 — approved; implementation complete on the current branch)

- **FR-031**: M1 MUST NOT claim the unified lifecycle was implemented. M2 is approved and in scope for the
  current work; its status is recorded in `tasks.md`. No partial foundation or individual transition may be
  represented as completion.
- **FR-040**: Persist the §9 lifecycle state and append-only transition history. Every transition MUST use the
  allow-listed graph, validate its evidence, and atomically write the current snapshot and event. Invalid or
  failed transitions MUST write no advanced state.
- **FR-041**: `FIT_ACKNOWLEDGED` MUST bind to the exact current specification revision ID and content hash, and
  MUST reuse the existing owner acknowledgment rather than accepting a client assertion. `OWNER_RELEASE_APPROVED`
  MUST require an explicit owner action bound to the exact previewed artifact digest and revision.
- **FR-042**: Repairs MUST be bounded by the persisted per-lifecycle budget and recorded durably in sequence;
  attempts MUST NOT be inferred from truncated QA history or mutable process memory.
- **FR-043**: New lifecycle routes MUST use the existing workspace authentication, response envelope, and
  server-derived owner. All lifecycle reads and writes MUST be owner-isolated; cross-owner access is not-found.
- **FR-044**: Nonterminal lifecycle work MUST recover deterministically after restart from persisted lifecycle,
  generation/factory, and job evidence. SQLite and PostgreSQL schemas, constraints, indexes, and owner/RLS scope
  MUST remain at parity.
- **FR-039**: M1 MUST NOT be reported complete on the strength of one merged PR. M1 is complete only when
  **both** PR A (Phases A–D) and PR B (Phases E–H) are merged **and** the end-to-end acceptance scenarios
  (§11) pass against the merged result.

---

## 6. Non-functional requirements

- **NFR-001**: Local mode remains stdlib-only at runtime (constitution VI).
- **NFR-002**: All new persistence is additive; a migration is added only if a genuinely new queryable column
  or constraint is required, and its absence/presence is justified in the plan.
- **NFR-003**: Every consequential state change is audited with actor, artifact and time.
- **NFR-004**: New API responses use the existing `{ok, data, error}` envelope and existing status vocabulary.
- **NFR-005**: Full suite must pass across the supported matrix; current Windows 3.13 split behaviour must not
  be reduced.
- **NFR-006**: Quality gates (`ruff`, `mypy` + strict scope, `compileall`, `tools.security_check`, dependency
  audit) must pass without weakening or narrowing scope.

---

## 7. Success criteria

- **SC-001**: For a specification not satisfiable by any of the 8 templates, a configured provider yields a
  project that passes sandbox execution, and the report shows real test output. *Measured, not asserted.*
- **SC-002**: 100% of path-traversal, absolute-path and symlink attempts are rejected, proven by tests.
- **SC-003**: 100% of third-party import attempts are rejected with the module named.
- **SC-004**: The engine never reports `passed` for a build that did not execute; proven by forcing sandbox
  unavailability.
- **SC-005**: Repair never exceeds the configured attempt limit; proven by a permanently failing build.
- **SC-006**: Preview is unreachable to a second owner, and unreachable when the sandbox is unavailable.
- **SC-007**: Existing deterministic generation is byte-identical for a fixed specification (regression).
- **SC-008**: Fit acknowledgment still gates AI-authored generation (integration regression).
- **SC-009**: Full suite green across the matrix with skips reported as skips.

---

## 8. Out of scope

M2 does not authorize deployment, live hosting, payment, marketplace publishing, spending, or external
communications. Disclosure UI (deferred by Feature 003) and any second auth/storage/payment path also remain
out of scope.

---

## 9. M2 specification — unified lifecycle (approved; locally implemented and accepted)

### 9.1 States

```
IDEA → REQUIREMENTS → SPECIFICATION → FIT_EVALUATED → FIT_ACKNOWLEDGED
     → GENERATION_QUEUED → GENERATING → BUILT → TESTED
     → [REPAIRING → BUILT → TESTED]* → PREVIEW_READY → OWNER_RELEASE_APPROVED
```

Terminal: `REJECTED`, `FAILED`, `CANCELLED`.

### 9.2 Rules

- Every transition is validated against the persisted allow-list; an invalid transition raises a typed error
  and writes nothing. Snapshot and append-only event history are committed atomically.
- A failed operation never advances the lifecycle; it records a bounded failure against the current state.
- `FIT_ACKNOWLEDGED` is reachable only when the existing Feature 003 acknowledgment matches the exact current
  revision ID and content hash. `OWNER_RELEASE_APPROVED` requires an explicit owner action bound to that same
  revision and the exact artifact digest that reached `PREVIEW_READY`.
- Generation and factory evidence, not caller-supplied status, drives `GENERATION_QUEUED`, `GENERATING`,
  `BUILT`, and `TESTED`. Owner isolation is preserved across all source records and lifecycle routes.
- Repair loops are bounded by the persisted lifecycle budget; each attempt and transition is durably recorded.
- The state machine is recoverable after restart. Migration-derived SQLite and PostgreSQL schemas must have
  parity, including owner scope and PostgreSQL row-level security.

### 9.3 M1 seams M2 consumes

M2 consumes the existing revision-bound specification/fit operations, durable generation and attempt evidence,
factory/QA package bindings, owner-scoped workspace API, and storage abstraction. These seams are evidence
sources, not replacements for lifecycle transitions: M2 must record its own durable state and repair ledger.

---

## 10. Security and failure analysis (summary; detail in `research.md` §R6)

| Threat | Control | Failure mode if control fails |
|---|---|---|
| Provider writes `../../etc/passwd` | Path normalisation + root confinement (FR-007) | Arbitrary host write |
| Generated code imports `requests` / `boto3` | Stdlib-only import gate (FR-008) | Dependency install, supply-chain exposure |
| Generated code opens a socket | Network namespace (existing) | Data exfiltration |
| Generated code reads host files | chroot + read-only binds (existing) | Secret disclosure |
| Generated code forks/loops | rlimits + wall-clock timeout (existing) | Resource exhaustion |
| Provider returns infinite output | Bounded plan/file counts and sizes (FR-003) | Storage exhaustion |
| Provider injected instructions in spec text | Generation plan is schema-bound; no tool execution from generation | Privilege escalation |
| Preview served to another owner | Owner-scoped route + AccessDenied (FR-019) | Cross-tenant disclosure |
| Sandbox unavailable, preview falls back to host | Explicit unavailability (FR-020) | **Unrestricted code execution on host** |
| Repair loop never terminates | Bounded attempts (FR-015) | Cost/DoS |
| AI output presented as verified | `draft_unverified` + metadata (FR-024) | Owner approves unreviewed code |

**Highest-severity risk** is the preview fallback path (FR-020): a well-meaning "if the sandbox fails, just
serve it directly" would convert an availability problem into arbitrary code execution. The specification
forbids it explicitly and requires a test that forces sandbox unavailability.

---

## 11. Concurrency: the atomic repair-attempt cap (resolved decision D1)

Decision D1 approved migration v38 with `product_generation_attempts`. "Bounded repair" is only a guarantee if
the bound holds under concurrency, so it is specified as a database invariant rather than a Python check.

### 11.1 The invariant

> For any `generation_id`, at most `max_repair_attempts` non-cancelled attempt rows may exist, irrespective of
> the number of concurrent writers, backends, or retried transactions.

Attempt numbers are allocated **by the database inside the writing transaction**, never by the caller. A caller
that computes `next = max(attempt_number) + 1` in Python and then inserts has already lost the race — that
pattern is explicitly rejected.

### 11.2 Schema-level enforcement

```sql
CREATE TABLE product_generation_attempts (
    id             TEXT    NOT NULL PRIMARY KEY,
    generation_id  TEXT    NOT NULL,
    attempt_number INTEGER NOT NULL CHECK(attempt_number BETWEEN 1 AND 10),
    kind           TEXT    NOT NULL CHECK(kind IN ('initial','repair')),
    outcome        TEXT    NOT NULL CHECK(outcome IN ('passed','failed','not_executed','cancelled')),
    error_class    TEXT,
    duration_ms    INTEGER,
    detail         TEXT,
    created_at     INTEGER NOT NULL,
    UNIQUE(generation_id, attempt_number)
);
```

- `UNIQUE(generation_id, attempt_number)` makes two writers allocating the same number a **constraint
  violation**, not a silent double-insert. This is the primary defence and it works on both backends.
- `CHECK(attempt_number <= 10)` bounds the row itself even if a caller passes a nonsense limit.
- The configured `max_repair_attempts` (default 3, ≤10) is enforced per generation by the allocation statement
  in §11.3, not by the CHECK, because the cap is per-generation configuration.

### 11.3 Allocation statement (both backends)

SQLite and PostgreSQL do not share one syntax for an atomic "insert if under cap" statement, so the allocation
is expressed once per backend, each inside a single transaction:

**PostgreSQL** — conditional insert, atomic on its own:

```sql
INSERT INTO product_generation_attempts
       (id, generation_id, attempt_number, kind, outcome, error_class, duration_ms, detail, created_at)
SELECT %(id)s, %(gid)s, COALESCE(MAX(attempt_number), 0) + 1, %(kind)s, 'failed', NULL, NULL, NULL, %(ts)s
  FROM product_generation_attempts
 WHERE generation_id = %(gid)s
HAVING COALESCE(MAX(attempt_number), 0) < %(cap)s;
```

Zero rows affected ⇒ the cap is reached ⇒ the caller returns "cap reached" and performs no build. Because
`INSERT … SELECT` takes its snapshot under the transaction and the `UNIQUE` constraint arbitrates any tie, a
concurrent writer can only produce a constraint violation (retried or surfaced), never an extra row. For
read-then-write paths that must be strictly serialized, the implementation additionally takes
`SELECT pg_advisory_xact_lock(hash)`, the same mechanism already used at `postgres_backend.py:301`.

**SQLite** — `BEGIN IMMEDIATE` (already the transaction mode for state writes, `auth_storage.py:141`) takes the
write lock *before* reading, so the max-and-insert below is serialized by the database, not by Python:

```sql
INSERT INTO product_generation_attempts (...)
SELECT ?, ?, COALESCE(MAX(attempt_number), 0) + 1, ?, ...
  FROM product_generation_attempts WHERE generation_id = ?
HAVING COALESCE(MAX(attempt_number), 0) < ?;
```

`BEGIN IMMEDIATE` is what makes this correct: under SQLite's default deferred transaction the read would take a
shared lock and a concurrent writer could invalidate it (`SQLITE_BUSY` on upgrade). The existing
`transaction()` path already begins immediate, so v38 inherits that behaviour rather than needing to add it.

### 11.4 Proven bound under concurrency

The claim "concurrent attempts cannot exceed the cap" is **not** asserted from reading the SQL. It requires
tests that actually race writers on both backends:

| Test | Backend | Method | Pass criterion |
|---|---|---|---|
| Cap under concurrent threads | SQLite | N threads insert as fast as possible against one generation, cap 3 | exactly 3 rows; the rest observe "cap reached" or a handled constraint error; **no** 4th row, no unhandled exception |
| Cap under concurrent connections | PostgreSQL | N connections in parallel | identical, asserted against `SELECT COUNT(*)` |
| Cap under transaction retry | PostgreSQL | inject a serialization failure and retry | retry re-runs allocation; total still ≤ cap |
| Duplicate number rejected | both | force two writers to the same `attempt_number` | `UNIQUE` violation raised and handled; no partial row |
| Cap is per-generation | both | concurrent writes across two generations, cap 3 each | 3 rows each, proving the bound is not global |

Where PostgreSQL is unavailable in a given environment, the SQLite test still must pass and the PostgreSQL test
must **skip explicitly and report as skipped** — it must never be reported as passing (consistent with the
standing rule that local `OK (skipped=N)` is not evidence for DSN-gated tests).

### 11.5 Migration, backup and recovery (D1 requirement)

v38 follows the established chain exactly, as implemented for v37 at `state_storage.py:2792`:

1. `migrate_to_v38(backup, confirmed=True)` refuses without explicit confirmation.
2. Inside `self.transaction()` (write lock held from validation through commit): validate current version is
   **37**; if not, raise and migrate nothing.
3. `self.backup_to(backup, confirmed=True)` — a verified, non-overwriting copy **before** any write. This is
   SQLite-only: PostgreSQL has no application-level backup step in this repository
   (`backup_to` lives on `StateStorage`; `postgres_backend.py` contains no backup call). §11.6 states that gap
   plainly rather than implying parity.
4. `_apply_v38(conn)` → create table + index. Additive only: **no** `ALTER` of an existing table, no data
   rewrite, no constraint widening of existing tables.
5. Re-validate version is 38, then `_check_integrity(conn)` before the commit is allowed to stand.
6. `LATEST_SCHEMA_VERSION` becomes 38 and `postgres_schema.py` / `build_postgres_schema()` must gain the table.

**Recovery**: if any step fails, the transaction rolls back and the backup remains for inspection — the
v2–v37 behaviour, inherited rather than re-implemented. Recovery is exercised by a test that forces a failure
mid-migration and asserts the database is still at 37 and still readable.

### 11.6 Known asymmetry, stated rather than hidden

`tests/test_pr105_postgres_persistence.py:173` asserts exactly **86** state tables, and `:174` asserts the
Postgres schema version equals `LATEST_SCHEMA_VERSION`. v38 creates **two** tables, so that count becomes **88**
(and the RLS-scoped tenant set **84 → 86**, both tables carrying `owner_id`). Adding v38 therefore requires
updating the compiled Postgres schema **and** those counts in the same commit, or the parity gate fails. That is
a real, expected consequence — not a test to be relaxed.

The asymmetry that remains: migration backup-before-apply is a SQLite-only guarantee today. For PostgreSQL the
mitigation is that v38 is purely additive (**two** new tables), so the rollback risk is contained: dropping both
restores the prior state, and no existing row is touched. This is recorded as a **residual gap** in the
risk register rather than smoothed over.

**Update (post-review):** PostgreSQL attempt-cap concurrency is no longer an unverified claim. The PostgreSQL 16
CI job runs `tests.test_generation_attempt_cap` with `AI_EARN_REQUIRE_POSTGRES=1`, so it cannot skip there.
Measured against real PostgreSQL 16.2, 24 concurrent workers over 12 rounds: the cap was never exceeded and
attempt numbers were always dense. The remaining asymmetry is that a READ COMMITTED tie aborts a worker's
transaction even when a lower number is free, so a run can finish *below* the cap; the guarantee is the bound,
not a quota.

---

## 12. Cancellation semantics (correction 2 — externally available, contract-tested)

Cancellation is **owner-facing**, not internal-only. The justification for adding it rather than hiding it:
a generation can consume a provider quota and a 60 s sandbox CPU budget, so an owner who cannot stop it cannot
be said to control their own spend. Reusing the existing precedent also means no new concurrency model.

### 12.1 Precedent reused

`agent_hub.cancel_job` (`ai_earn/agent/agent_hub.py:620`) already implements exactly this shape:
`queued` → `cancelled`; `leased` → `cancelling`, with `complete_job` computing
`final_status = "cancelled" if cur_status == "cancelling" else status` under a status-fenced `UPDATE`. Generation
cancellation mirrors it rather than inventing a variant.

### 12.2 State rules

| Current | Cancel request | Result | Worker behaviour |
|---|---|---|---|
| `queued` | accepted | → `cancelled` (terminal) | never leased; the durable job is marked so `claim_next_job` skips it |
| `planning`/`generating`/`validating`/`building`/`repairing` | accepted | → `cancelling` | observes at heartbeat; aborts before the next attempt; the **fenced** completion write (`WHERE … AND status='leased'`, `cloud_worker.py:724`) cannot resurrect it |
| `ready` | accepted | → `cancelled`; artifacts retained but unusable for approval | nothing running |
| `failed`/`not_executed` | idempotent no-op | unchanged | nothing running |
| `cancelled` | idempotent | unchanged, `200` | nothing running |

### 12.3 Rules

- Cancellation is **idempotent**: cancelling an already-cancelled generation returns `200` and changes nothing.
- Cancellation is **owner-scoped**; a non-owner receives `404`, identical to a nonexistent id.
- Cancellation is **audited**: actor, generation id, prior status, timestamp.
- Cancellation **does not delete** produced artifacts. Deleting evidence of a cancelled run would make the
  history unusable for review; artifacts are retained and marked non-approvable.
- Cancellation **does not** modify `worker_jobs` schema (FR-038). The durable job is neutered by the generation
  record the worker re-reads before each side effect.
- A cancelled generation MUST NOT become `ready` afterwards; a late worker completion is discarded and recorded
  as a superseded finish.

### 12.4 Race that must be tested

The dangerous interleaving is: worker finishes successfully **at the same moment** the owner cancels. Required
test: with the completion write and the cancel request racing, the final state is deterministic —
`cancelled` — and no `ready` artifact is published as approvable. This exercises the fenced update directly and
is the cancellation analogue of the sandbox-unavailable preview test: it targets the one transition that would
silently defeat the owner's intent.

---

## 13. End-to-end acceptance scenarios (gate for declaring M1 complete — FR-039)

M1 is not complete until both PRs are merged **and** these pass end to end:

1. **A1 — Authoring**: a specification that no template family can express, acknowledged under Feature 003,
   generates a project whose files are real source, listed and readable through the API.
2. **A2 — Execution truth**: the same project's build outcome is `passed` with real sandbox output, or the run
   reports `failed`/`not_executed` — never `passed` without execution (forced-unavailability variant included).
3. **A3 — Durable acceptance**: killing the process immediately after `202` leaves a generation that a restarted
   worker still completes; an enqueue failure returns `503` and never a `queued` ghost.
4. **A4 — Idempotency**: replaying the same `operation_key` yields one generation and one job.
5. **A5 — Cancellation**: cancelling at each status produces the §12.2 result, including the completion race.
6. **A6 — Bounded repair**: a permanently failing project stops at the cap with every attempt recorded, and the
   cap holds under concurrent writers (SQLite; PostgreSQL where configured).
7. **A7 — Inspection**: files, history and diffs reflect actual content, and a second owner sees `404`
   everywhere.
8. **A8 — Preview**: the app boots in the sandbox, is relayed loopback-only, expires at 300 s, cleans up on
   expiry/cancel/failure, and reports explicit unavailability instead of falling back to host execution.
9. **A9 — No regression**: deterministic template output stays byte-identical; the full matrix is green with
   skips reported as skips.
