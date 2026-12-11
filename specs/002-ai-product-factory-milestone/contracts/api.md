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
     "missing": "", "evidence": ["route:/learn", "feature:onboarding"]},
    {"requirement_id": "req-2", "text": "Coursework submission with grading",
     "status": "partially_supported",
     "reason": "Coursework records and route are generated.",
     "missing": "No grading, marks or instructor feedback model is generated.",
     "evidence": ["route:/coursework", "record:coursework"]},
    {"requirement_id": "req-3", "text": "Card payments",
     "status": "unsupported",
     "reason": "Generated applications contain no payment integration.",
     "missing": "All payment collection, checkout and settlement.",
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
- `blocking == true` iff any requirement is `partially_supported` **or** `unsupported`.
- Every non-`supported` entry has a non-empty `missing` describing the functionality that cannot be
  delivered, and a non-empty `reason`.
- No materiality or scoring field is returned; blocking is a pure function of the three states.

---

## 2. Acknowledge unsupported requirements — M1

`POST /api/v1/product-specifications/{specification_id}/fit/acknowledge`

```json
{
  "revision_id": "…32 hex…",
  "revision_hash": "…64 hex…",
  "acknowledged": [
    {"requirement_id": "req-2", "status": "partially_supported",
     "missing": "No grading, marks or instructor feedback model is generated."},
    {"requirement_id": "req-3", "status": "unsupported",
     "missing": "All payment collection, checkout and settlement."}
  ],
  "operation_key": "…8–128 chars…"
}
```

**Behavior**
- Requires `revision_id` + `revision_hash` to match the current revision; otherwise `409`.
- `acknowledged` MUST cover exactly the current blocking set — every `partially_supported` **and**
  `unsupported` requirement. A missing or extra id is `422`, which prevents blanket acknowledgement of
  requirements the owner did not review.
- Each entry MUST carry the requirement's `missing` text and status, so the record proves *what* the
  owner was told was undeliverable; an omitted or mismatched `missing` is `422`.
- Writes one `fit_acknowledged` event bound to `content_hash`, idempotent on `operation_key`.
- Editing the specification creates a new hash; the prior acknowledgment no longer matches, so
  generation is blocked again (no explicit invalidation logic needed).

**Status codes**: `201` created · `200` idempotent replay · `409` stale revision/hash ·
`422` id set mismatch · `403` not owner.

---

## 3. Lifecycle state (read-only, derived) — **M2, not M1**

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
| Any `partially_supported` or `unsupported` requirement AND no matching `fit_acknowledged` event for this hash | **`409` with `code: "fit_acknowledgement_required"`** |
| Acknowledgment matches current hash | proceeds (unchanged) |
| Every requirement `supported` | proceeds (unchanged) |

This is the **single** generation gate; no parallel check is added elsewhere (research R4).

---

## 5. AI labeling (response fields, not an endpoint) — **deferred, AI-generation reliability milestone**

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
- The only new failure mode is `409 fit_acknowledgement_required`, which fires when any requirement is
  partially supported or unsupported — previously such a brief proceeded silently, which is the defect
  being fixed.
- Existing tests that generate from fully-supported specifications are unaffected.
