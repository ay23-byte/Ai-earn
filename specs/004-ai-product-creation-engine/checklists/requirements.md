# Requirements Checklist & Decision Record: AI Product Creation Engine (Feature 004, M1)

Review gate. An item is checked only when an artifact **evidences** it.

---

## 1. Decision record — D1–D4 RESOLVED

| ID | Decision | Resolution | Where it is enforced |
|---|---|---|---|
| **D1** | Migration v38 with `product_generation_attempts` | **APPROVED — v38 adopted.** Zero-migration alternative rejected: no database-level bound, so the cap could not be proven under concurrency. | `plan.md` §4, `data-model.md` §3, `spec.md` §11, tasks T017–T025 |
| **D2** | One PR or two | **APPROVED — two PRs.** PR A = Phases A–D (engine, no public surface). PR B = Phases E–H (inspection, preview, API, docs). M1 complete only when both merge and §13 passes. | `tasks.md` header + count table, `plan.md` §9, `spec.md` FR-039 |
| **D3** | `202 Accepted` | **APPROVED — 202 with durability precondition.** Persist generation + durable job before responding; stable `generation_id`; `operation_key` idempotency; status read back from storage; `503` on enqueue failure, never a `queued` ghost. | `contracts/api.md` §1, `plan.md` §3a, `spec.md` FR-032..FR-035, tasks T026–T033 |
| **D4** | Preview lifetime | **APPROVED — 300 s** hard lifetime, **one** live preview per owner, inside the existing sandbox, cleanup on expiry/cancel/process failure, no reuse of an expired session, restart creates a new isolated session, never host execution. | `spec.md` FR-019..FR-019d, plan §5, `data-model.md` §5, tasks T048–T056 |

**Resolved by reviewer on 2026-12-12.** Four further decisions were also closed:

| ID | Question | Resolution |
|---|---|---|
| D5 | Route count (was "six" vs seven in a table) | **Corrected — 8 routes**, inventoried in `contracts/api.md` §11, with a test (T060) that fails if the count drifts again |
| D6 | Cancellation: external or internal-only? | **External.** `POST /generation/{id}/cancel`, justified by cost control; internal-only rejected because a generation spends provider quota and sandbox CPU |
| D7 | How to represent cancellation given `worker_jobs` is outside the migration chain | **On the generation record**, enforced by the existing lease fence. No schema change to the shared `worker_jobs` table (FR-038) |
| D8 | Backup-before-migration for PostgreSQL | **Accepted as a residual gap.** SQLite is guaranteed; PostgreSQL has no application-level backup in this repo, mitigated by v38 being create-only. Recorded, not claimed as parity |

---

## 2. Mandatory corrections from review

| # | Correction | Status | Evidence |
|---|---|---|---|
| 1 | Explicit durable worker integration tasks and acceptance scenarios | **Done** | `tasks.md` Phase C″ (T026–T033), `spec.md` §13 A3/A4, `plan.md` §3a failure-mode table |
| 2 | Cancellation semantics + API contract + tests, **or** documented internal-only justification | **Done — chosen external** | `spec.md` §8 + FR-036..FR-038, `contracts/api.md` §7, `tasks.md` Phase D′ (T038–T043), `plan.md` §3b |
| 3 | Prove the DB-level atomic attempt cap under concurrent SQLite and PostgreSQL | **Done** | `spec.md` §11.3–§11.4, `tasks.md` T019–T025 (threads, separate connections, PG, retry, duplicate, per-generation, cancelled) |
| 4 | Correct the route-count inconsistency | **Done** | `contracts/api.md` §11 (authoritative 8), `plan.md` §2 (C9 + note), `tasks.md` T057/T060 |
| 5 | Update checklist and decision record to show D1–D4 resolved | **Done** | This section |

---

## 3. Specification quality

- [x] User stories have actors, flows and acceptance criteria (US1–US5, `spec.md` §4)
- [x] Every functional requirement is numbered and testable (**FR-001..FR-039**)
- [x] Non-functional requirements stated (NFR-001..006)
- [x] Success criteria measurable (SC-001..SC-009)
- [x] Scope boundaries explicit, including deferrals (M2 unified lifecycle, §3 and §9)
- [x] End-to-end acceptance gate defined for "M1 complete" (`spec.md` §13, FR-039)
- [x] Terminology matches the codebase (fit, acknowledgment, revision, build, sandbox, lease, fence)

## 4. Grounding in the real repository

- [x] Baseline measured: `Ran 1424 tests in 980.435s` → `OK (skipped=50)` at `04bc2a9`
- [x] Generator behaviour verified by execution (24 files / ~86 KB emitted)
- [x] Sandbox verified by execution (`unshare` present; 5 tests in 0.863 s)
- [x] Provider abstraction read at source (`ProviderBase` + 4 implementations)
- [x] Repair capability read at source (one allow-listed recipe, not a loop)
- [x] Preview capability read at source (static, script-disabled, ≤24 000 B — not a running app)
- [x] Error dispatch verified by source (`type(exc).__name__` name matching)
- [x] **Durable queue verified by source** (`enqueue_job:403`, `claim_next_job:550`, `_finish_job_fenced:724`)
- [x] **`worker_jobs` confirmed outside the migration chain** (`ensure_worker_schema:234`)
- [x] **Cancellation precedent verified by source** (`agent_hub.cancel_job:620`, `complete_job:792`)
- [x] **`BEGIN IMMEDIATE` precedent verified** (`auth_storage.py:141`)
- [x] **`pg_advisory_xact_lock` precedent verified** (`postgres_backend.py:301`)
- [x] **Postgres parity count verified** (86 tables asserted at `test_pr105_postgres_persistence.py:173`) —
  **as implemented this becomes 88**, because v38 creates two tables (`product_generations` and
  `product_generation_attempts`); the RLS-scoped tenant count becomes 86. Verified via `build_postgres_schema()`,
  not from memory.
- [x] **Postgres backup asymmetry verified** (`backup_to` on `StateStorage` only)

## 5. Constitution (`0.1.0-draft`)

- [x] I — no parallel path: extends existing generator, sandbox, queue, storage, API; one queue, not two
- [x] II — truthful data: `simulated`/`local`/`external`; `not_executed`; `cancelled`; `verified: false`
- [x] III — approval: no new publish/deploy/pay path; existing revision-bound approval reused
- [x] IV — security: sandbox reused unweakened; loopback-only preview; owner scoping; no host fallback
- [x] V — AI untrusted: schema-bound output, never decoded as instructions, executed only in sandbox
- [x] VI — local mode stdlib-only; additive v38; fail-closed storage
- [x] VII — quality: every FR has a failing-first test; full matrix; no scope narrowing

## 6. Security and failure analysis

- [x] Twelve threat vectors (S1–S12) with control **and** test (`research.md` §R6)
- [x] Residual risk stated honestly (dynamic import via AST bypass)
- [x] Preview host fallback forbidden and separately tested (FR-020, T048)
- [x] Cross-owner access covered for every new route including cancel (T047)
- [x] Cancellation race tested deterministically (T040)
- [x] Enqueue-failure ghost state forbidden and tested (T027)
- [x] No secret can enter the generation prompt by design
- [x] Generated files never rendered as HTML on this origin
- [x] Shared `worker_jobs` not modified structurally (T043 guards it)

## 7. Honesty checks

- [x] Simulated output described as pipeline evidence, not product quality
- [x] Passing CI is not presented as viability
- [x] External-provider paths marked unverified unless a test proves them
- [x] At the M1 review snapshot, M2 was marked `NOT_IMPLEMENTED`; current M2 implementation and acceptance status are recorded separately in `tasks.md`.
- [x] PostgreSQL-only concurrency tests required to **skip visibly**, not to pass silently
- [x] Postgres backup asymmetry recorded as a gap rather than implied parity
- [x] "M1 complete" explicitly gated on both PRs plus §13

## 8. Sign-off

- [x] Spec reviewed
- [x] Plan reviewed
- [x] **D1–D4 resolved** (2026-12-12)
- [x] Corrections 1–5 applied
- [ ] **Implementation authorised** — awaiting explicit go-ahead for PR A / Phase A
