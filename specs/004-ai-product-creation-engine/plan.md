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
| C9 | API routes | `ai_earn/workspace_api.py` | existing dispatch + error classifier | `POST /generation`, `GET /generation/{id}/files`, `GET …/files/{path}`, `GET …/preview`, `GET …/revisions`, `GET …/diff`. |
| C10 | Persistence | additive schema v38 (see §4) | migration chain, backup-then-migrate | Generation records and build attempts. |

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

## 4. Persistence: does this need a migration?

**Answered before designing it**, per the standing rule.

Required queryable state:

- generation record: id, owner, specification id, revision id, revision hash, mode, provider, model,
  status, created/updated
- build attempt: generation id, attempt number, outcome, error class, duration

The existing `product_specification_events` table stores JSON `details` and is queried by
`(owner, specification_id, revision_id, event_type)`. Build attempts need `attempt_number` and `outcome`
filterable per generation, and the repair bound must be enforced with a count that cannot race.

**Decision: add migration v38** with one table, `product_generation_attempts`, additive only, following the
established backup-then-migrate pattern. Generation records themselves reuse the existing event stream, so only
attempts get a table (they are the thing that needs atomic counting).

If review prefers zero migration, the fallback is storing attempts in `details_json` and counting in Python
under the existing write lock — correct but weaker (no DB-level bound). **This is a decision point for the
reviewer**; the plan defaults to v38 and states the alternative rather than hiding it.

---

## 5. Execution safety

Reuse — do not re-implement — the sandbox at `product_qa._test_suite`:

- user, PID, mount and **network** namespaces; `chroot` into tmpfs; `/usr /lib /bin` read-only bind mounts;
  project and interpreter read-only; `proc` with `hidepid`; only `null/zero/urandom` in `/dev`; rlimits as
  already configured; `set -eu` so any preparation failure aborts.
- **Fail closed**: absent `unshare` or a denied user namespace ⇒ build outcome `not_executed`, never `passed`.

Preview reuses the same preparation but with a long-lived process:

- bind loopback inside the network namespace, ephemeral port, hard lifetime (default 60 s, configurable),
  `SIGTERM` then `SIGKILL`, and one live preview per owner at a time.
- the HTTP response is fetched **from the sandbox process over loopback** and relayed; the browser never
  reaches the sandbox directly, and no port is exposed beyond loopback.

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
| Migration v38 disagreement | Medium | Rework | Surfaces the alternative in §4 and marks it a review decision |
| `not_executed` misread as success in UI/docs | Medium | False readiness | Distinct enum value + docs + test |

---

## 9. Sequencing (detail in `tasks.md`)

1. Validator + path/stdlib gates (pure, fast, test-first)
2. Plan model + provider adapter
3. AI generator + mode labelling
4. Build executor with `not_executed`
5. Bounded repair
6. Artifact/history + diffs
7. Sandboxed preview
8. API routes + error mapping
9. Docs, feature matrix, full matrix run
