# Implementation Plan: Fit Evaluation and Generation Gate

**Branch**: `003-fit-evaluation-generation-gate` | **Date**: 2026-12-11 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `/specs/003-fit-evaluation-generation-gate/spec.md`

**Base**: merged `main` **`59aa6c545ecf4fe93ee040ad21a67652deaf87fc`** (`59aa6c5`), the PR #140 merge commit.
**Dependency**: PR #140 (migration v37 + acknowledgment persistence) is **merged**; this plan is written
against its merged shape, verified by inspection of `59aa6c5`.

## Summary

Make the product factory stop silently mapping an arbitrary brief onto one of eight templates. Add a fit
evaluation that classifies every specification requirement against what the selected template actually emits,
classify honestly as `supported` / `partially_supported` / `unsupported` with explicit missing-functionality
text, let the owner confirm that fit for an exact revision, and refuse generation until they have.

The technical approach is deliberately narrow: **one new pure module** for evaluation, **one new persistence
operation** in the existing specification engine (delivered by #140), **two routes** on the existing workspace
API, and **one precondition inserted inside the factory's existing revision-approval gate** — not a parallel
check. No new dependency, no new storage path, no new authorization mechanism.

AI participates only as a labelled, unverified proposal that the owner must confirm; the gate reads only
owner-confirmed fit. This is what keeps the feature inside Constitution Principle V.

## Technical Context

**Language/Version**: Python 3.11+, runtime is standard-library-only for local mode (Constitution VI).

**Primary Dependencies**: none added. Reuses the existing provider abstraction
(`ai_earn/ai_provider_config.py`, `ai_earn/ai_api.py`), the template registry
(`ai_earn/app_generator/templates.py`), and the app config builder
(`ai_earn/app_generator/selection.py:build_application_config`).

**Storage**: SQLite via the existing ordered migration chain; schema v37 arrives with #140. No new table and
no new column in this feature.

**Testing**: `unittest` (existing suite, `tests/`), plus `ruff`, `mypy`, `mypy --strict ai_earn/migrations`,
`compileall`, `tools.security_check` per `.github/workflows/tests.yml`.

**Target Platform**: local-first single-owner desktop/server; loopback-only (Constitution IV).

**Project Type**: modular monolith — new module beside existing domain modules, no service extraction.

**Performance Goals**: not a driver. Evaluation is O(requirements × emitted capability), bounded by existing
specification limits (≤8 features, ≤20 requirements per feature, ≤40 per requirement list). No target set
because no user-facing latency requirement exists; a full evaluation must however avoid network calls on the
owner's request path except when a proposal is explicitly requested.

**Constraints**:
- Deterministic evaluation for a given (revision, template): identical result twice (FR-009, SC-008).
- Evaluation must not alter selection or generated output (FR-009, FR-028, SC-009).
- Gate must fail closed on any evaluation or validity error (FR-027).
- No materiality/priority/severity field anywhere (FR-005).

**Scale/Scope**: 8 templates, one owner scope, one workspace API surface. Small N throughout.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked post-design below.*

| Principle | Gate | Verdict |
|---|---|---|
| **I. Coherent operating system** | Extends existing domain modules and the migration chain; reachable through the authenticated application; no parallel demo path | **PASS** — extends `workspace_api.py`, `product_factory.py`, `product_specifications.py`; new `product_fit.py` is a domain module, not a demo. No static mock. |
| **II. Truthful business data** | No fabricated revenue/activity; verification states preserved | **PASS** — this feature adds no business or financial data. It adds *capability* disclosure, which is the same honesty discipline applied to product fit. Verification vocabulary untouched. |
| **III. Human approval & irreversible actions** | Approval bound to exact artifact; fail closed on change; consent surfaces must actually gate | **PASS** — the whole feature is this principle applied to generation. Acknowledgment binds revision + hash (FR-014). Constitution explicitly warns that a consent surface changing no gate must be labelled consent-only — this plan exists to make it a real gate (FR-022, FR-025). |
| **IV. Security, tenant isolation** | Server-side authorization, owner isolation, deny by default, no client-supplied owner | **PASS** — both routes resolve owner from the session via the existing authorized-transaction seam; non-owner requests return the same response as nonexistent (FR-012). No new external ingress, no new secret handling. |
| **V. AI output untrusted** | AI never authorizes; labelled unverified; unconfigured surfaced, not emulated; schema-validated; bounded timeout | **PASS, by design** — this is the principle that shaped the Clarify decision. Proposal is labelled with provider + mode, is never authoritative (FR-032), gate reads only confirmed fit (FR-034), unconfigured fails explicitly rather than substituting the stub (FR-033), output shape-validated with bounded timeout. |
| **VI. Engineering, migrations, compatibility** | Additive migration with verified backup; no data reinterpretation; rollback plan documented; no speculative structural change | **PASS** — **no migration is introduced by this feature**; v37 belongs to #140 and is reviewed there. Public response shapes are additive only. Rollback: revert the two routes and the gate precondition; stored `fit_acknowledged` rows become inert history, no data loss. |
| **VII. Tests, quality gates, review** | Tests fail before / pass after; no gate weakened; evidence cited with commit | **PASS** — every FR gets a test; the gate's "fail before" state is demonstrable because generation currently succeeds without acknowledgment. No existing test is modified except version pins, which #140 already owns. |

**Violations requiring justification**: none.

### Re-check after Phase 1 design

Re-evaluated against the chosen design; one tension surfaced and resolved explicitly:

- *Tension*: FR-008 requires capability derived from emitted configuration, while an AI proposal (FR-031)
  introduces an untrusted classification source. Left unconstrained, a proposal could over-claim delivery and
  the two requirements would contradict.
- *Resolution*: the evidence bound is a hard ceiling on **every** classification source including AI
  (FR-008, amended). A proposal may only re-rank within what emitted configuration supports; it can never
  claim a capability absent from it. Recorded in `research.md` R3.

## Project Structure

### Documentation (this feature)

```text
specs/003-fit-evaluation-generation-gate/
├── spec.md              # 35 FRs, 10 SCs, 5 stories, 18 scenarios
├── plan.md              # this file
├── research.md          # Phase 0 decisions R1–R7
├── data-model.md        # FitEvaluation / FitRequirement / confirmed fit
├── contracts/api.md      # the two routes + gate refusal
├── quickstart.md        # how to verify each story by hand
├── checklists/
│   └── requirements.md
└── tasks.md             # generated next
```

### Source Code (repository root)

```text
ai_earn/
├── product_fit.py                  # NEW — pure evaluation + proposal shaping
├── product_specifications.py       # acknowledge/read + owner-confirmed fit (extends #140)
├── product_factory.py              # gate precondition INSIDE _approved_specification_snapshot
├── workspace_api.py                # GET fit, POST acknowledge, 422 mapping
└── app_generator/
    ├── templates.py                # source of emitted capability (read-only)
    └── selection.py                # build_application_config (read-only)

tests/
├── test_product_fit.py             # NEW — classification, determinism, evidence bound
└── test_product_specifications.py  # gate, 422, isolation, fail-closed
```

**Structure Decision**: single project, extending existing modules. `product_fit.py` is new because it is
shared by the specification surface, the generation gate, and (later) reporting — the same reasoning 002 used
for promoting fit out of the factory's inline keyword matching. No package, no sub-service.

## Risk Register

| Risk | Impact | Mitigation |
|---|---|---|
| **#140 merged in a shape that did not match this plan** | *Realized*, then corrected | #140 merged as `59aa6c5`. Inspection found the evaluator seam consumes a flat `list[dict]`, not `FitEvaluation`, and that `FitAcknowledgmentMismatch` is unmapped in the name-based API handler (would return 503). Both are now specified: adapter contract in `data-model.md` (C1), error taxonomy and mapping in `contracts/api.md` §5 (C2), with tasks T006a–c and T034–c. |
| Evaluator seam drift in a future #140 follow-up | The adapter would silently stop matching | T001 now asserts the exact seam behaviour; T006b round-trips through `_normalize_current_fit` itself rather than a copy of its rules. |
| Nearest-template matching may over-claim `supported` | Owner told a gap is fine when it is not | Evidence bound (FR-008) + conservative default to blocking when capability is not provable. Over-blocking is the safe direction. |
| AI proposal drifts from reality | False confidence in classification | Evidence ceiling; always unverified; owner confirmation required; gate ignores proposals. |
| Gate accidentally deployed as a parallel check | Bypassable via another route into the generator | FR-025: precondition must be *inside* `_approved_specification_snapshot`, and a test asserts a direct factory call is refused too. |
| Zero-requirement specification vacuously passes | Gate reports blocking=false while disclosing nothing | Explicit test: zero requirements is not "fully supported"; see `research.md` R6 and tasks. |

## Complexity Tracking

| Decision | Justification | Rejected alternative |
|---|---|---|
| New `product_fit.py` module | Shared by specification, gate, and reporting; inline matching in the factory is the existing defect | Keeping evaluation inline in `product_factory.py` (unreachable from the specification surface, and the cause of silent mapping) |
| Owner-confirmed fit layer between proposal and gate | Principle V forbids AI as authorization; a confirmed intermediate state is the smallest way to keep AI useful without letting it decide | AI proposal read directly by gate (violates Principle V) |
| No migration in this feature | v37 is #140's; adding schema here would couple two reviewable changes | Bundling acknowledgment storage into this feature |
| 422 distinguished from 400 | Spec FR-015 requires the mismatch to be distinguishable; existing shared handler maps domain errors to 400 | Reusing 400 (indistinguishable from a malformed request, so the owner cannot tell what to fix) |
