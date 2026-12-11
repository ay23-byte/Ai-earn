# Interface Contracts — AI Product Factory Milestone

Contracts for the **new** surfaces only. Existing resources (`product-specifications`, `factory`,
`deployments`, `marketplace`) are unchanged except where noted.

All endpoints follow existing conventions: authenticated session → server-side authorization, owner
scoping from the session (never from the payload), standard `{...}` response envelope, bounded JSON,
`operation_key` idempotency where a write can be retried.

---

## 1. Fit evaluation (read-only) — M1

`GET /api/v1/product-specifications/{specification_id}/fit`

Returns the fit evaluation for the **current** revision.

```json
{
  "revision_id": "…32 hex…",
  "revision_hash": "…64 hex…",
  "template_id": "online_course_platform",
  "rationale": "Matched on coursework, students and assignments.",
  "blocking": true,
  "requirements": [
    {"requirement_id": "req-1", "text": "Student onboarding",
     "status": "supported", "reason": "Template exposes /learn and a signup flow.",
     "evidence": ["route:/learn", "feature:onboarding"]},
    {"requirement_id": "req-2", "text": "Coursework submission",
     "status": "supported", "reason": "Coursework route and record kind generated.",
     "evidence": ["route:/coursework", "record:coursework"]},
    {"requirement_id": "req-3", "text": "Card payments",
     "status": "unsupported",
     "reason": "Generated applications contain no payment integration.",
     "evidence": []}
  ],
  "ai_assumptions": ["Assumed single-institution deployment."],
  "unresolved": ["Whether parents need read-only access."],
  "acknowledged": false
}
```

**Status codes**: `200` ok · `401` unauthenticated · `403` not owner · `404` unknown specification ·
`409` no current revision.

**Guarantees**
- Read-only; performs no generation and mutates nothing.
- Deterministic for the same revision + template.
- `blocking == true` iff any requirement is `unsupported`.
- Every `unsupported` entry has empty `evidence` and a non-empty `reason`.

---

## 2. Acknowledge unsupported requirements — M1

`POST /api/v1/product-specifications/{specification_id}/fit/acknowledge`

```json
{
  "revision_id": "…32 hex…",
  "revision_hash": "…64 hex…",
  "unsupported_requirement_ids": ["req-3"],
  "operation_key": "…8–128 chars…"
}
```

**Behavior**
- Requires `revision_id` + `revision_hash` to match the current revision; otherwise `409`.
- `unsupported_requirement_ids` MUST equal exactly the current unsupported set; a missing or extra id is
  `422` (prevents blanket acknowledgement of requirements the owner did not review).
- Writes one `fit_acknowledged` event bound to `content_hash`, idempotent on `operation_key`.
- Editing the specification creates a new hash; the prior acknowledgment no longer matches, so
  generation is blocked again (no explicit invalidation logic needed).

**Status codes**: `201` created · `200` idempotent replay · `409` stale revision/hash ·
`422` id set mismatch · `403` not owner.

---

## 3. Lifecycle state (read-only, derived) — M2

`GET /api/v1/factory/jobs/{job_id}/lifecycle`

```json
{
  "job_id": "…32 hex…",
  "state": "Ready for Review",
  "derived_from": {"stage": "quality_review", "approval": "none", "qa": "passed", "package": true},
  "history": [{"from": "Validation", "to": "Ready for Review", "at": 1765000000,
               "reason": "QA report passed"}]
}
```

**Guarantees**
- Exactly one `state`.
- `state` is derived, never persisted; no new column (decision 4).
- An unknown pipeline stage returns `500` with a diagnostic rather than defaulting to a state.
- `Published` is only reachable with an approval bound to the exact package.

**Status codes**: `200` · `403` not owner · `404` unknown job.

---

## 4. Generation gate (behavioral contract, no new endpoint) — M1

`POST /api/v1/factory/jobs` (existing) gains one precondition, evaluated at the same point as the
existing hash check:

| Condition | Result |
|---|---|
| Revision/hash mismatch | `409` (unchanged) |
| Any `unsupported` requirement AND no matching `fit_acknowledged` event for this hash | **`409` with `code: "fit_acknowledgement_required"`** |
| Acknowledgment matches current hash | proceeds (unchanged) |
| No unsupported requirements | proceeds (unchanged) |

This is the **single** generation gate; no parallel check is added elsewhere (research R4).

---

## 5. AI labeling (response fields, not an endpoint) — M1

Wherever specification or draft content is returned, responses include:

```json
{"generation_method": "structured_template",
 "provider": {"name": "stub", "mode": "deterministic", "verification": "draft_unverified"}}
```

`generation_method` reuses the existing four values (`model_structured`, `structured_template`,
`owner_edit`, `evidence_research`). Contract rule: a response claiming AI assistance MUST report
`model_structured` **and** a non-stub provider; `structured_template` MUST NOT be described as
AI-generated (FR-010, FR-011, SC-012).

---

## Backward compatibility

- No existing request shape changes; no existing response field is removed.
- The only new failure mode is `409 fit_acknowledgement_required`, which fires solely when unsupported
  requirements exist — previously such a brief proceeded silently, which is the defect being fixed.
- Existing tests that generate from fully-supported specifications are unaffected.
