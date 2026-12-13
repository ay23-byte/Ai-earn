# Implementation Plan: AI Product Creation Engine (Feature 004, M1)

**Base**: `main` `04bc2a989b995437dcd10ec05e3f90ecd0fff1e2`
**Spec**: `spec.md` (this directory)
**Constitution**: `0.1.0-draft` — all seven principles checked in §7

---

## 1. Architectural position

The feature **extends** the existing generator rather than replacing it. Two generation paths coexist behind one
interface:

```
                     ┌───────────────────────────────┐
  approved spec ───► │  GenerationRequest             │
  fit acknowledged   │  (mode: template | ai)         │
                     └──────────────┬────────────────┘
                                    │
              ┌─────────────────────┴─────────────────────┐
              ▼                                           ▼
   ┌──────────────────────┐                  ┌────────────────────────┐
   │ TemplateGeneration    │                  │ AIGeneration           │
   │ (existing, unchanged) │                  │  plan → source         │
   │ ApplicationGenerator  │                  │  via ProviderBase      │
   └──────────┬───────────┘                  └───────────┬────────────┘
              │                                          │
              └──────────────┬───────────────────────────┘
                             ▼
              ┌──────────────────────────────┐
              │ ProjectValidator             │  paths, stdlib-only,
              │ (NEW, shared by both paths)  │  secrets, placeholders, size
              └──────────────┬───────────────┘
                             ▼
              ┌──────────────────────────────┐
              │ run_product_qa (existing)    │  static + sandbox exec
              │ _test_suite (existing)       │  unshare/chroot/rlimits
              └──────────────┬───────────────┘
                             ▼
              ┌──────────────────────────────┐
              │ RepairLoop (NEW, bounded)    │  retry → rebuild → retest
              └──────────────┬───────────────┘
                             ▼
              ┌──────────────────────────────┐
              │ Artifacts + History (NEW)    │  files, revisions, diffs
              └──────────────────────────────┘
```

**Why this shape.** The validator is placed after *both* paths because the invariants it enforces (stdlib-only,
no traversal, no secrets) are properties of a generated package regardless of who authored it. Putting it on
the AI path only would leave the template path unvalidated by the new rules and create two notions of a valid
project.

---

## 2. Component plan

| # | Component | File | Reuses | New responsibility |
|---|---|---|---|---|
| C1 | Provider adapter interface | `ai_earn/generation/providers.py` | `ai_assistant.ProviderBase`, `AIProviderConfig` | Thin adapter that shapes plan/source requests and normalises provider metadata. **No new transport.** |
| C2 | Generation plan model | `ai_earn/generation/plan.py` | — | Schema, validation, bounds. Rejects empty/oversized plans. |
| C3 | Project validator | `ai_earn/generation/validation.py` | `product_qa._secret_scan`, `_placeholder_scan`, `_declared_dependencies` | Path confinement, stdlib-only import gate, size/count bounds. |
| C4 | AI source generator | `ai_earn/generation/ai_generator.py` | `ProviderBase`, `_parse_model_output`-style bounded JSON parsing | Plan → source files, with mode labelling. |
| C5 | Build executor | `ai_earn/generation/build.py` | `product_qa._test_suite`, `_compile_project`, `_qa_resource_limits` | Build record with `passed`/`failed`/`not_executed`, timeout, cancellation. |
| C6 | Bounded repair loop | `ai_earn/generation/repair.py` | `product_qa.apply_safe_repair` (kept as one recipe), `add_repair_to_report` | Attempt limit, per-attempt diff, rebuild+retest, refusal on dependency/permission widening. |
| C7 | Artifact + history store | `ai_earn/generation/history.py` | `ArtifactStore` Protocol, existing event/audit tables | File listing, single-file read, revision enumeration, per-file diff. |
| C8 | Preview runner | `ai_earn/generation/preview.py` | `product_qa` sandbox helpers | Boot generated app in sandbox on loopback, lifetime, proxy-handler contract, explicit unavailability. |
| C9 | API routes | `ai_earn/workspace_api.py` | existing dispatch + error classifier | **Seven** routes: `POST /generation`, `GET /generation/{id}`, `GET …/files`, `GET …/files/{path}`, `GET …/preview`, `GET …/revisions`, `GET …/diff`, plus `POST …/cancel` (§2a) |
| C10 | Persistence | additive schema v38 (see §4) | migration chain, backup-then-migrate | Generation records and build attempts |
| C11 | Durable job adapter | `ai_earn/generation/jobs.py` | `CloudWorker.enqueue_job`, `SUPPORTED_JOB_TYPES`, `claim_next_job` | Generation enqueue/claim bridge (§3a) |

**Route count, corrected.** The first revision of this plan's table listed seven routes while
`contracts/api.md` and `tasks.md` T030 said "six". Both were wrong together: the contract section really defines
**seven read/write routes** (§1–§6, counting the two history endpoints separately), and with cancellation (§7)
the M1 total is **eight**. The authoritative count is the table in `contracts/api.md` §10.

---

## 3. Provider independence

`ProviderBase` already defines `generate(prompt) -> dict` plus `provider_info()`. The engine depends only on
that. Concretely:

- The adapter takes a **structured request** (plan schema + spec content) and returns **structured output**
  (validated JSON). No provider-specific parsing lives outside the adapter.
- Unknown provider classes are accepted if they satisfy the protocol; the engine never branches on provider
  name. A test asserts this with a synthetic provider that is not one of the five existing classes.
- Provider metadata (`provider`, `model`, `mode`) is persisted verbatim with `verified: false`.

**Explicit non-goal**: no prompt is trusted to define the output contract. The *engine* owns the schema; a
provider that returns something else is a malformed response, not an instruction.

---

## 3a. Durable worker integration (D3 and correction 1)

`202 Accepted` is only honest if the work is durable **before** the response is written. The seam already
exists: `CloudWorker.enqueue_job` (`cloud_worker.py:403`) inserts into `worker_jobs` in one transaction and
audits the enqueue; `claim_next_job` (`:550`) leases with `FOR UPDATE … SKIP LOCKED` on PostgreSQL and an
`IMMEDIATE` transaction on SQLite; `_finish_job_fenced` (`:724`) completes under `WHERE … AND status='leased'`.

### Sequence for acceptance

```
route:                      state transaction                           worker:
────────────────────────────────────────────────────────────────────────────────
1. authenticate, resolve owner
2. fit gate (_require_acknowledged_fit, unchanged)
3. write generation record (status='queued')  ──┐
4. enqueue_job(job_type='product_generation')  ─┤ same durable store
5. read back persisted status + generation_id  ─┘
6. commit            ← nothing is visible before this
7. return 202 {generation_id, status from step 5}
```

If step 4 raises, the transaction rolls back and the route returns `503 generation_enqueue_failed` — a `queued`
generation that no worker can ever see is precisely the failure FR-032 forbids.

### The one real constraint

`SUPPORTED_JOB_TYPES` (`cloud_worker.py:24`) is a frozenset of four types and `_validate_job_type` rejects
anything else, so a `product_generation` job type must be added there with a `_run_job_action` branch. That is
an **edit to the shared worker**, not a new queue — deliberate, because a second durable queue would violate
constitution I. Existing job types are untouched and their tests must stay green.

### Idempotency (D3)

`operation_key` maps onto the mechanism already used by `product_specification_events`:
`UNIQUE(owner_id, operation_key)` plus a `request_hash` column (`v37.py`). Replay with the same key and an
identical request hash returns the original generation; a differing hash is a conflict. This gives exactly-once
acceptance without an in-memory dedupe map that a restart would lose.

### Failure modes to test (correction 1)

| Scenario | Expected |
|---|---|
| Enqueue raises inside acceptance | rollback; `503`; no generation row; no job row |
| Crash after commit, before worker claim | generation is `queued`; worker claims and completes it after restart |
| Worker lease expires mid-generation | existing reclaim path requeues, up to `max_attempts` |
| Job completes but generation write fails | generation stays `generating`; reconciler marks it `failed`, not `ready` |
| Duplicate `operation_key` | one generation, one job |
| Worker claims a cancelled generation | cancels before any side effect; no artifact published |

---

## 3b. Cancellation (correction 2)

Externally available, not internal-only. Rationale: a generation spends provider quota and a sandbox CPU
budget, so cancellation is a cost-control guarantee for the owner, not an implementation detail. Reusing
`agent_hub.cancel_job`'s shape (`:620`) means no new concurrency model.

`POST /generation/{gid}/cancel` is added to the contract (a **new** route, hence 8 total). Enforcement is
deliberately **not** a `worker_jobs.status = 'cancelled'`:

- `worker_jobs` is provisioned by `ensure_worker_schema()` (`:234`) with `CREATE TABLE IF NOT EXISTS`, i.e.
  **outside** the migration chain, on a companion SQLite file or the shared Postgres database.
- Its `CHECK(status IN (…))` constraint has six values and no `cancelled`; changing it needs a table rebuild
  that the migration chain does not manage for that table.
- It is shared by four unrelated job types; widening its status vocabulary for one feature would change the
  meaning of a shared table.

So cancellation is recorded on the **generation record** (migration-managed, owner-scoped, audited) and enforced
by the worker re-reading that record before each side effect plus the existing fenced-completion predicate. A
late completion finds `status='cancelled'` and discards its result. This satisfies FR-036..FR-038 without
touching a shared, unmigrated table.

---

## 4. Persistence: does this need a migration?

**Answered before designing it**, per the standing rule.

Required queryable state:

- generation record: id, owner, specification id, revision id, revision hash, mode, provider, model,
  status, created/updated
- build attempt: generation id, attempt number, outcome, error class, duration

The existing `product_specification_events` table stores JSON `details` and is queried by
`(owner, specification_id, revision_id, event_type)`. Build attempts need `attempt_number` and `outcome`
filterable per generation, and the repair bound must be enforced with a count that cannot race.

**Decision D1 — RESOLVED: add migration v38** with one table, `product_generation_attempts`, additive only,
following the established backup-then-migrate pattern. The zero-migration alternative (count rows in Python
under the write lock) is **rejected** because it provides no database-level bound and therefore cannot satisfy
the requirement to prove the cap under concurrent writers.

Consequences the implementation must not discover late:

- `LATEST_SCHEMA_VERSION` 37 → 38 (`state_storage.py:240`), plus a `migrate_to_v38` mirroring `migrate_to_v37`
  (`:2792`).
- `postgres_schema.py` / `build_postgres_schema()` must include **both** new tables (`product_generations` and
  `product_generation_attempts`), and `tests/test_pr105_postgres_persistence.py:173` asserts exactly **86** state
  tables — that count moves to **88** in the same commit. Both tables carry `owner_id`, so the RLS/tenant count
  also moves **84 → 86** (`test_pr121_e2e_journeys_and_schema_parity.py`). Relaxing either assertion instead
  would be weakening a parity gate. *(As implemented; an earlier revision of this plan said 86 → 87, having
  counted one table rather than two.)*
- No existing table is altered; the migration is create-only, so rollback is "drop the new table".
- Backup-before-migration is a **SQLite-only** guarantee (`backup_to` is on `StateStorage`; Postgres has no
  application-level backup step). Stated as a residual gap in §8, not glossed.

Atomic allocation, transaction and locking behaviour, concurrency proofs and the recovery contract are
specified in `spec.md` §11.

---

## 5. Execution safety

Reuse — do not re-implement — the sandbox at `product_qa._test_suite`:

- user, PID, mount and **network** namespaces; `chroot` into tmpfs; `/usr /lib /bin` read-only bind mounts;
  project and interpreter read-only; `proc` with `hidepid`; only `null/zero/urandom` in `/dev`; rlimits as
  already configured; `set -eu` so any preparation failure aborts.
- **Fail closed**: absent `unshare` or a denied user namespace ⇒ build outcome `not_executed`, never `passed`.

Preview reuses the same preparation but with a long-lived process:

- bind loopback inside the network namespace, ephemeral port, hard lifetime (default **300 s** per D4, configurable),
  `SIGTERM` then `SIGKILL`, and one live preview per owner at a time.
- the HTTP response is fetched **from the sandbox process over loopback** and relayed; the browser never
  reaches the sandbox directly, and no port is exposed beyond loopback.
- **one live preview per owner**; cleanup on expiry, cancellation and abnormal process failure; no reuse of an
  expired session or its port; **no session survives a restart** (D4, FR-019a–d).

---

## 6. API surface (detail in `contracts/api.md`)

| Method | Route | Purpose |
|---|---|---|
| POST | `/product-specifications/{id}/generation` | Queue AI-authored generation (gated by fit acknowledgment) |
| GET | `/generation/{gid}` | Status + provider/mode/verification + build outcome |
| GET | `/generation/{gid}/files` | File list (real paths, sizes) |
| GET | `/generation/{gid}/files/{path}` | Single file content, bounded |
| GET | `/generation/{gid}/preview` | Boot/relay sandboxed preview, or explicit unavailability |
| GET | `/product-specifications/{id}/generations` | History |
| GET | `/product-specifications/{id}/generations/{a}/diff/{b}` | Per-file diff between revisions |

Status codes follow the existing vocabulary plus the additions Feature 003 introduced (409 conflicts for
state/refusal cases, 422 for semantically-invalid-but-well-formed requests). Any *new* status code will be
listed explicitly in `contracts/api.md` §5 with its precedent, as Feature 003 did.

---

## 7. Constitution compliance

| Principle | How this plan satisfies it |
|---|---|
| I — integrated OS | Extends `app_generator`, `product_qa`, `product_factory`, `workspace_api`; reuses `DatabaseBackend`, `ArtifactStore`, event/audit tables, queue. No parallel demo path. |
| II — truthful data | `simulated`/`local`/`external` modes persisted and surfaced; `verified: false` on AI output; `not_executed` is a first-class outcome, never flattened to `passed`. |
| III — approval | No publish/deploy/pay path added; existing revision-bound approval reused; product stops at review. |
| IV — security | Sandbox reused and strengthened, loopback-only preview, owner-scoped routes, secrets never enter workspace, path confinement. |
| V — AI untrusted | Provider output is `draft_unverified`, schema-validated, executed only in the sandbox, never an authorization. |
| VI — engineering | Stdlib-only local mode; additive migration with backup; fail-closed storage; typed errors; no speculative architecture change. |
| VII — quality | Every FR gets a test that fails before and passes after; full matrix; no scope narrowing. |

---

## 8. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| AI-authored projects rarely pass the sandbox on first attempt | High | Feature looks ineffective | Plan is scored before source; repair loop bounded but real; success criterion measured honestly (SC-001), and a low pass rate is reported, not hidden |
| Scope is very large for one review | High | Unreviewable diff | Two milestones; M1 only |
| Temptation to relax stdlib-only to let AI use frameworks | Medium | Breaks constitution VI | Rejected by design; violation is a named test |
| Preview fallback to host serving | Low | Arbitrary execution | FR-020 + forced-failure test |
| Migration v38 disagreement | **Resolved (D1)** | — | Approved: v38 with `product_generation_attempts`, atomic cap |
| `not_executed` misread as success in UI/docs | Medium | False readiness | Distinct enum value + docs + test |
| **Postgres parity counts (86 → 88 state, 84 → 86 RLS) overlooked** | Medium | CI parity gate fails late | Called out explicitly in §4 with the exact test lines; must move in the same commit |
| **No backup step for PostgreSQL migrations** | Certain (existing gap) | No point-in-time restore for v38 on PG | v38 is create-only, so the failure surface is "drop the new table"; recorded as a residual gap, not claimed as parity |
| **Shared `worker_jobs` modified for a new job type** | Medium | Could destabilise four unrelated job types | Add one `SUPPORTED_JOB_TYPES` entry + one branch; existing job-type tests must stay green; no schema change to that table |
| **Cancellation races a successful completion** | Medium | Cancelled generation publishes a `ready` artifact | Fenced update + §12.4 race test; final state forced to `cancelled` |
| **`202` returned for a generation no worker sees** | Medium | Silent forever-pending work | Acceptance and enqueue in one durable write; `503` on enqueue failure; crash-after-commit test |
| AI-authored project passes but is low quality | High | Owner over-trusts `passed` | `verified: false`, `draft_unverified`, docs distinguish "executed" from "viable" |
| Two-PR split leaves M1 half-merged | Medium | Feature reported as done prematurely | FR-039 + §13 acceptance gate; M1 not marked complete until both merge |

---

## 9. Sequencing — two reviewable PRs (D2, resolved)

**PR A — engine (Phases A–D).** No public generation API, no preview exposure.
Validator and path/stdlib gates → plan model and provider adapter → AI source generation with mode labelling →
sandboxed build with `not_executed` → bounded repair including **migration v38** and the durable-job bridge.
Delivered and reviewed with internal service and security tests only.

**PR B — surface (Phases E–H).** Artifact inspection, generation history, revision diffs, sandboxed preview
(D4 lifetime), workspace API integration including `POST …/cancel`, error-dispatch mappings, docs and the full
matrix run. Completes the externally usable M1 workflow.

**M1 is complete only when both are merged and `spec.md` §13 scenarios pass** (FR-039). Neither PR alone may be
described as "Feature 004 M1 done".

Rationale for the cut point: PR A can be fully verified without exposing anything to a caller, so its review is
about safety and correctness of execution; PR B is about surface and lifecycle, where the interesting risks are
the dispatch trap, cross-owner isolation and preview containment. Mixing them would put sandbox execution and
new public routes in one unreviewable diff.
