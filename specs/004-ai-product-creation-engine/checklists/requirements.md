# Requirements Checklist: AI Product Creation Engine (Feature 004, M1)

Review gate. An item is checked only when the artifact **evidences** it.

## Specification quality

- [x] User stories have actors, flows and acceptance criteria (US1–US5 in `spec.md` §4)
- [x] Every functional requirement is numbered and testable (FR-001..FR-031)
- [x] Non-functional requirements are stated (NFR-001..006)
- [x] Success criteria are measurable (SC-001..SC-009)
- [x] Scope boundaries are explicit, including what is **deferred** (M2 unified lifecycle, §3 and §9)
- [x] No requirement depends on an unstated capability
- [x] Terminology matches the codebase vocabulary (fit, acknowledgment, revision, build, sandbox)

## Grounding in the real repository

- [x] Baseline measured, not claimed: `Ran 1424 tests in 980.435s` → `OK (skipped=50)` at `04bc2a9`
- [x] Current generator behaviour verified by execution, not reading (24 files / ~86 KB emitted)
- [x] Sandbox availability verified by execution (`unshare` present; 5 tests ran in 0.863 s)
- [x] Provider abstraction read at source (`ProviderBase` + 4 implementations)
- [x] Repair capability read at source (one allow-listed recipe, not a loop)
- [x] Preview capability read at source (static, script-disabled, ≤24 000 B — not a running app)
- [x] Error-dispatch mechanism verified by source (`type(exc).__name__` name matching)

## Constitution (`0.1.0-draft`)

- [x] I — no parallel path: extends `app_generator`, `product_qa`, `product_factory`, `workspace_api`
- [x] II — truthful data: `simulated`/`local`/`external` persisted; `not_executed` is first-class;
      `verified: false` on all AI output
- [x] III — approval: no new publish/deploy/pay path; existing revision-bound approval reused
- [x] IV — security: sandbox reused not weakened; loopback-only preview; owner scoping; no host fallback
- [x] V — AI untrusted: schema-bound output, never decoded as instructions, executed only in sandbox
- [x] VI — local mode stays stdlib-only; additive migration with backup; fail-closed storage
- [x] VII — quality: every FR has a failing-first test; full matrix required

## Security analysis

- [x] Threat table present with twelve vectors (S1–S12), each with a control **and** a test
- [x] Residual risk stated honestly (dynamic import via AST bypass) rather than claimed closed
- [x] Preview fallback to host explicitly forbidden and separately tested (FR-020)
- [x] Cross-owner access covered for every new read route
- [x] No secret can enter the generation prompt by design
- [x] Generated files never rendered as HTML on this origin

## Honesty checks

- [x] Simulated output is described as pipeline evidence, not product quality
- [x] Passing CI is not presented as viability
- [x] External-provider paths are marked unverified unless a test proves them
- [x] M2 is marked `NOT_IMPLEMENTED` rather than implied complete
- [x] No success claimed for anything not executed

## Open decisions for the reviewer (recorded, not silently resolved)

- [ ] **D1** — migration v38 vs. zero-migration attempt counting (`plan.md` §4)
- [ ] **D2** — single PR (36 tasks) vs. two merges: A–D engine, then E–H API/preview (`tasks.md`)
- [ ] **D3** — `202 Accepted` on generation: acceptable first use, or prefer `200` + status field?
- [ ] **D4** — preview lifetime default (60 s) and one-session-per-owner limit

## Sign-off

- [ ] Spec reviewed
- [ ] Plan reviewed
- [ ] Decisions D1–D4 resolved
- [ ] Implementation authorised to begin
