# Implementation Plan: AI Product Factory Milestone

**Branch**: `spec/ai-product-factory-milestone` | **Baseline**: `main` `75892e3` (PR #136 merged, schema v36)

**Input**: [spec.md](./spec.md), [capability-matrix.md](./capability-matrix.md)

---

## Summary

Extend the existing factory rather than rebuild it. Three deliverables carry the milestone's value: an
**honest fit report** (what the generator can and cannot deliver for this brief), a **single owned
product lifecycle**, and a **coherent single journey** binding the existing steps together. Everything
else — specification model, approval binding, generator, QA, packaging, export — is reused unchanged.

## Technical Context

- **Language/runtime**: Python 3, stdlib-only; no new runtime dependency proposed (NFR-008).
- **Storage**: existing `StateStorage`, schema **v36**. **One additive migration (v37) is required** and
  was identified during Phase 0 research: `product_specification_events.event_type` carries an enumerated
  `CHECK` constraint (`ai_earn/migrations/v34.py`), so a new `fit_acknowledged` event type is rejected
  until the constraint is widened. This is the milestone's only schema dependency (research R3).
- **Interfaces**: `workspace_api.py` resource dispatch (`product-specifications`, `product-research`,
  `factory`, `deployments`, `marketplace`), `local_server.py` loopback server, dashboard SPA.
- **Generation**: `app_generator/` — 8 allow-listed templates, deterministic ZIP, stdlib WSGI runtime.
- **QA/execution**: `product_qa.py` namespace sandbox; `development_engine/` rootless Docker (opt-in).
- **Testing**: `unittest`, `unittest discover` in CI, `ruff`/`mypy`/`compileall`/`security_check`.
- **Providers**: offline stub always available; hosted/local model optional and unverified by default.
- **Baseline evidence**: `tests.test_product_specifications` 20 passed; `tests.test_app_generator`
  5 passed (2026-12-11).

## Constitution Check

| Principle | Status | Note |
|---|---|---|
| Honesty / no fabricated data | **PASS** | FR-005/FR-014 add mechanical fit reporting; SC-010 keeps docs aligned |
| Human approval for consequential actions | **PASS** | Reuses exact-revision/package binding; no new external action |
| Real validation, no false success | **PASS** | `unverified`/`skipped` preserved; no sandbox claim strengthened |
| Tenant isolation, server-side authz | **PASS** | New records owner-scoped like existing ones |
| Generated-code isolation | **PASS** | No host execution added; live preview explicitly out of scope |
| No new dependencies | **PASS** | Lifecycle + fit reporting are stdlib |
| Documentation reflects behavior | **PASS** | Matrix updated with each milestone PR |

## Architecture and Component Interaction

```
idea (natural language)
  │
  ▼
ProductSpecificationEngine.create ──► typed content + per-field provenance
  │                                        │
  │                        (optional draft provider: stub by default)
  ▼
[FIT EVALUATION]  ←── NEW (C17)
  │   requirement × template capability → implemented | approximated | unsupported
  ▼
patch / regenerate  ──► append-only revisions (content_hash)
  │
  ▼
approve(revision_id, content_hash)  ──► exact-revision binding
  │
  ├──► acknowledge_fit  ──► strict compare vs current fit (ids, statuses, missing)
  │                         any difference → 422, transaction rolled back, nothing stored
  │
  ▼
ProductFactory.queue_job / run_job   (verifies binding, fails closed)
  │
  ▼
ApplicationGenerator (template + config)  ──► project files
  │
  ▼
run_product_qa  ──► per-check report; unverified when sandbox absent
  │
  ▼
preview_job  ──► script-free snapshot (no generated code executed)
  │
  ├──► safe repair / allowed revision ──► exact diff + reapproval + retest
  │
  ▼
read_package_bytes(verify=True) ──► deterministic ZIP + manifest + docs
  │
  ▼
[PRODUCT LIFECYCLE] ←── NEW (C16)   one enumerated state + transition records
  │
  ▼
DeploymentEngine / MarketplaceEngine ──► manual-only, approval-gated handoff
                                          (never implies live publication)
```

**Reuse map** — do not reimplement:

| Need | Reuse |
|---|---|
| Typed spec + provenance | `product_specification_model.py` |
| Revisions/approval | `product_specifications.py` |
| Generation | `app_generator/` |
| QA + sandbox | `product_qa.py` |
| Packaging/export | `product_factory.py` |
| Preview | `preview_job` |
| Deployment/marketplace handoff | `deployment_engine.py`, `marketplace_engine.py` |
| Auth/audit/idempotency | `auth.py`, `state_authorization.py`, `state_audit.py` |

## Project Structure

### Documentation (this feature)

```
specs/002-ai-product-factory-milestone/
├── spec.md                  # this milestone's requirements
├── capability-matrix.md     # verified status per capability
├── plan.md                  # this file
├── threat-model.md          # factory-specific threats
├── milestones.md            # PR-sized roadmap
├── checklists/requirements.md
└── tasks.md                 # produced by /speckit.tasks, not here
```

### Source touchpoints (future PRs, not this one)

```
ai_earn/product_specifications.py     # M1: fit evaluation hook + acknowledge_fit
ai_earn/product_fit.py                # NEW (M1): requirement → template capability
ai_earn/product_factory.py            # M1: acknowledgment precondition in the hash gate
ai_earn/workspace_api.py              # M1: fit + acknowledge resources
ai_earn/product_lifecycle.py          # NEW (M2, not M1): derived lifecycle
dashboard/                            # surface fit report (M1)
ai_earn/state_storage.py              # v37 migration registration
ai_earn/migrations/v37.py             # NEW: widen event_type CHECK
```

## Complexity Tracking

| Decision | Justification | Rejected alternative |
|---|---|---|
| Fit evaluation as its own module | Used by specification *and* generation *and* reporting; a shared, testable unit | Inline keyword matching in factory (already the cause of silent mapping) |
| New lifecycle module rather than extending `_STAGES` | `_STAGES` is a job pipeline, not a product lifecycle; conflating them hides state | Renaming `_STAGES` (breaks existing bindings, no gain) |
| Served preview deferred | Requires containerized runtime and a new operational dependency; contradicts NFR-008 | Building a preview server now (unsupported, unsafe) |
| No new dependencies | Constitution and NFR-008 | Adding a runtime/browser stack for preview |
| Strict field-level 422 with transactional rollback | A lenient comparison would let a client-edited acknowledgment assert facts the owner never saw, defeating the purpose of the record (FR-008a) | Accepting a subset/superset, or normalising `missing` text before comparison — both allow the stored facts to drift from what was displayed |

## Milestone order (detail in milestones.md)

1. **M1 — fit evaluation + three-state reporting + acknowledgment gate** — the only milestone in this
   plan's immediate scope; carries the one additive migration (v37).
2. **M2 — product lifecycle** — derived mapping, tested, no schema change.
3. **M3 — coherent single journey** — API/UI binding the existing steps.
4. **M4 — revision path** — general user-requested revision as reviewable change set.
5. **AI-generation reliability milestone** — provider and generation-mode labeling (FR-010/FR-011),
   deferred out of M1 by decision.
6. **Deferred** — served preview, arbitrary synthesis, live deployment/marketplace.

## Open decisions requiring approval

1. **Nearest-template matching**: accept with disclosure, or refuse any brief lacking an exact template?
   Changes FR-005/FR-006 strictness and the fit module's contract.
2. **AI labeling**: must "AI-generated" require a configured provider, or is labeled fallback
   acceptable?
3. **Preview scope**: is the honest static preview sufficient for this milestone?
