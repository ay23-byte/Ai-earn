# API Contracts: Fit Evaluation and Generation Gate

**Feature**: 003-fit-evaluation-generation-gate | **Date**: 2026-12-11

Two additive routes on the existing workspace API, plus a behaviour change inside the existing factory gate.
Response envelopes follow the existing workspace convention (`ok`, `error`). All ownership is resolved
server-side from the session; no client-supplied owner is accepted.

Auth for every route below: the existing session-bound authorized transaction. Non-owner access is
indistinguishable from a nonexistent specification.

---

## 1. `GET /product-specifications/{id}/fit`

Returns the deterministic fit evaluation for the specification's **current** revision.

**Query parameters**: `revision_id` (optional) — evaluate a specific revision instead of the current one.
An unknown or non-owned revision is `404`, never a disclosure that it exists.

**200**:

```json
{"ok": true,
 "fit": {
   "specification_id": "…32 hex…",
   "revision_id": "…32 hex…",
   "revision_hash": "…64 hex…",
   "template_id": "online_course_platform",
   "rationale": "This template includes private user workflows and role checks, so it uses the supported WSGI + SQLite full-stack profile.",
   "evaluable": true,
   "blocking": true,
   "requirements": [
     {"requirement_id": "req-1", "text": "Weekly study plan", "status": "supported",
      "reason": "mapped to emitted workspace pages", "missing": "", "evidence": ["page:/learn"]},
     {"requirement_id": "req-2", "text": "Quiz grading", "status": "partially_supported",
      "reason": "coursework records exist", "missing": "Automatic grading and grade history are not emitted.",
      "evidence": ["record_kind:coursework"]},
     {"requirement_id": "req-3", "text": "Paid enrollment", "status": "unsupported",
      "reason": "no payment capability is emitted for any template",
      "missing": "All payment collection, checkout and settlement.", "evidence": []}
   ],
   "ai_assumptions": [], "unresolved": []}}}

```

**Status codes**: `200` · `404` not found / not owner · `409` no approved or evaluable revision ·
`503` evaluation unavailable.

**Contract rules**
- Read-only: this route never writes, never changes selection, never changes generated output.
- Deterministic: the same revision returns a byte-identical body.
- A non-evaluable revision returns `evaluable: false` and is **not** reported as `blocking: false`
  meaning *fully supported* — consumers must distinguish the two.

---

## 2. `POST /product-specifications/{id}/fit/proposal` *(optional, provider-backed)*

Requests an AI proposal. Separate from §1 on purpose: evaluation must stay deterministic and offline
(research R7).

**Request**:

```json
{"revision_id": "…32 hex…", "operation_key": "…8-128 chars…"}
```

**200**:

```json
{"ok": true,
 "proposal": {
   "revision_id": "…", "revision_hash": "…",
   "provider": "ollama", "generation_mode": "ollama",
   "verified": false,
   "unavailable": false,
   "requirements": [ … same shape as FitRequirement, bounded by emitted capability … ]}}
```

**When no provider is configured — `200` with an explicit unavailable outcome** (not an error, and never a
substituted classification):

```json
{"ok": true,
 "proposal": {"unavailable": true,
              "failure_reason": "No AI provider is configured.",
              "provider": null, "generation_mode": null,
              "verified": false, "requirements": []}}
```

**Status codes**: `200` (including the unavailable case) · `400` malformed request · `404` not found /
not owner · `409` no current revision.

**Contract rules**
- `verified` is always `false`.
- `provider` and `generation_mode` always name what was actually used, or are `null` when nothing was.
- A proposal never satisfies §3's gate. It is input to owner confirmation, nothing more.
- Provider failure, timeout, or schema-invalid output is surfaced as a labelled failure — never converted
  into a classification.

---

## 3. `POST /product-specifications/{id}/fit/acknowledge`

Records the owner's confirmation of the exact disclosed fit for an exact revision.

**Request**:

```json
{"revision_id": "…32 hex…",
 "content_hash": "…64 hex…",
 "blocking_requirements": [
   {"requirement_id": "req-2", "status": "partially_supported",
    "missing": "Automatic grading and grade history are not emitted."},
   {"requirement_id": "req-3", "status": "unsupported",
    "missing": "All payment collection, checkout and settlement."}],
 "confirmed": true,
 "operation_key": "…8-128 chars…"}
```

**Strict validation (FR-015)** — compared field-by-field against the current fit:

| Field | Rule | On violation |
|---|---|---|
| `revision_id` / `content_hash` | must equal the current revision | `409` |
| requirement id set | must equal the current blocking set exactly | `422` |
| `status` per entry | exact match (`partially_supported` ≠ `unsupported`) | `422` |
| `missing` per entry | exact string equality, no normalisation | `422` |
| unknown extra field or entry | rejected | `422` |

Any violation is atomic: **nothing is persisted** — no event row, no audit row — and generation stays
refused.

**201** created · **200** idempotent replay (same `operation_key`) · **409** `fit_revision_stale`
(stale revision/hash) · **409** `fit_evaluation_unavailable` · **409** `fit_evaluation_malformed` ·
**422** `fit_acknowledgement_mismatch` (any field mismatch) · **404** not found / not owner.

**422 body** names each diverging field so the caller can re-render the current fit:

```json
{"ok": false, "error": {"code": "fit_acknowledgement_mismatch",
 "revision_hash": "…64 hex…",
 "mismatches": [
   {"requirement_id": "req-2", "field": "status",
    "submitted": "unsupported", "current": "partially_supported"}]}}
```

**Why 422 and not the existing 400**: the shared handler maps domain errors to `400`. FR-015 requires the
mismatch to be *distinguishable* from a malformed request, so the owner can tell "your acknowledgment is out
of date, reload the fit" from "your request was invalid". See plan Complexity Tracking.

---

## 4. Behaviour change: the existing generation gate

This is the part that makes the disclosure a control rather than a consent screen. It is **not** a new route.

Generation of an approved revision — via the existing factory job creation path — now requires, for the same
`(specification_id, revision_id, content_hash)`:

1. a `revision_approved` event *(already required today)*, and
2. a `fit_acknowledged` event whose recorded classification set still matches the current evaluation.

**Refusal** when (2) is missing for a blocking revision:

```json
{"ok": false, "error": {"code": "fit_acknowledgement_required",
 "message": "This revision discloses undeliverable functionality. Acknowledge the fit before generating.",
 "revision_hash": "…64 hex…"}}
```

**Refusal** when the stored acknowledgment no longer matches the current fit — e.g. after an edit, or after a
template gained capability:

```json
{"ok": false, "error": {"code": "fit_acknowledgement_stale",
 "message": "The acknowledged fit no longer matches the current fit evaluation.",
 "mismatches": [ … same shape as §3 … ]}}
```

**Contract rules**
- The check lives *inside* the existing revision-approval verification path, not beside it (FR-025). A caller
  reaching the factory by any other route is refused too.
- A revision with **no blocking requirements** generates with no acknowledgment (FR-026).
- A **non-evaluable** revision is refused with `fit_evaluation_unavailable`, never treated as fully supported
  (research R6).
- Any error determining the current fit or the validity of an acknowledgment refuses generation — the gate
  fails closed (FR-027).
- Generation output for an unchanged specification is unchanged once the gate is satisfied (FR-028).

---

## 5. Error-type surface (C2)

The workspace API does **not** use `isinstance` to classify domain errors. It compares
`type(exc).__name__` against a hard-coded set of strings in `ai_earn/workspace_api.py`:

```python
if type(exc).__name__ in {..., "ProductSpecificationError", "ProductSpecificationValidationError", ...}:
    return 400, self._error("domain_validation", str(exc))
...
return 503, self._error("workspace_unavailable", "Workspace operation is temporarily unavailable.")
```

**Consequence verified on merged `main` (`59aa6c5`):** `FitAcknowledgmentMismatch` — added by PR #140 — is
**absent** from that set. Being a subclass of `ProductSpecificationError` does not help, because the check is
by name, not by MRO. Today a strict mismatch raised through the workspace API would therefore fall through to
the final branch and return:

```
503 workspace_unavailable — "Workspace operation is temporarily unavailable."
```

That is wrong in a way that matters: it tells the owner the service is briefly broken and invites a retry of a
request that can never succeed, while hiding the actual cause (their acknowledgment no longer matches).
Correcting this is C2, and it is **not** a weakening of existing handling.

### HTTP status novelty (verified, not assumed)

These status codes are **new to this surface**, and the review record states that plainly rather than implying
the mapping follows established precedent:

| Status | Prior usage in this repository | Introduced here? |
|---|---|---|
| **422 Unprocessable Entity** | **None.** Zero occurrences across `workspace_api.py`, `local_server.py`, and `cloud_api/app.py`. | **Yes — first use in the codebase.** |
| **409 Conflict** in `workspace_api.py` | **None.** The workspace API currently returns only 200, 201, 400, 404, 405 and 503. | **Yes — first use in the workspace API.** |
| **409 Conflict** elsewhere | One precedent: `cloud_api/app.py:1160` and `:1194`, both `lease_conflict`. | Reused pattern, different resource. |

**Why introduce them intentionally rather than fold into the existing `400 domain_validation`:**

- `422` distinguishes *"your acknowledgment no longer matches the current fit"* from *"your request was
  malformed"*. The owner's corrective action differs — reload the current fit and re-acknowledge, versus fix a
  bad payload — and collapsing both into `400` removes the only signal that tells them which. This is FR-015's
  requirement, not a stylistic preference.
- `409` distinguishes *"the state you acted on has changed"* (stale revision, unavailable or malformed
  evaluation) from *"the request was invalid on its face"*. Retrying a `400` is futile; retrying a stale-hash
  `409` after reloading is the correct action, and conflating them produces a misleading retry hint.

Both codes are additions to the workspace API's vocabulary. **No existing status code, message, or error `code`
string changes**, and the four fit-specific mappings are checked before the generic
`ProductSpecificationError` branch so no other domain's behaviour shifts.

### Required narrow error types

Three distinct outcomes must survive to the HTTP boundary. Subclassing `ProductSpecificationError` preserves
every existing `except` clause, so nothing is weakened:

| Type | Parent | Raised when | HTTP | `code` |
|---|---|---|---|---|
| `FitAcknowledgmentMismatch` | `ProductSpecificationError` | ids/statuses/missing text differ from the current fit (exists in #140) | **422** | `fit_acknowledgement_mismatch` |
| `FitEvaluationUnavailable` | `ProductSpecificationError` | no evaluator installed, or zero classifiable requirements | **409** | `fit_evaluation_unavailable` |
| `FitEvaluationMalformed` | `ProductSpecificationError` | evaluator returned the wrong shape, raised, or produced an invalid entry | **409** | `fit_evaluation_malformed` |
| `FitRevisionStale` | `ProductSpecificationError` | submitted `revision_id`/`content_hash` is not the current revision | **409** | `fit_revision_stale` |

`FitRevisionStale` is required because `acknowledge_fit` currently raises a plain `ProductSpecificationError`
for stale input (observed on merged `main`), which is indistinguishable from a malformed request once mapped to
400. Introducing the narrower type is additive.

### Mapping rules

Add the four names to the existing name set with explicit status codes, checked **before** the generic
`ProductSpecificationError` branch so the more specific outcome wins:

```
FitAcknowledgmentMismatch  -> 422  fit_acknowledgement_mismatch   (+ mismatches[])
FitEvaluationUnavailable   -> 409  fit_evaluation_unavailable
FitEvaluationMalformed     -> 409  fit_evaluation_malformed
FitRevisionStale           -> 409  fit_revision_stale
```

Every other existing mapping is left untouched. No existing status code, code string, or message changes.

### Fail-closed requirement

`FitEvaluationMalformed` must also be raised — and must therefore map to a refusal — when the evaluator
returns `None`, a non-list, a non-dict entry, an unknown status, or a blocking entry with empty `missing`.
Malformed evaluator output must never be interpreted as "nothing blocks". The gate treats
`FitEvaluationMalformed` and `FitEvaluationUnavailable` identically: **refuse generation** (FR-027).

## Compatibility

| Surface | Change |
|---|---|
| Existing `/product-specifications*` routes | unaffected; no response field removed or renamed |
| Existing factory job creation | **behaviour change**: may now refuse with a new error code for blocking revisions |
| Schema | **no change in this feature** (v37 is #140's) |
| Generated artifacts | unchanged for the same specification |
| Error envelope | unchanged; new `code` values added, existing ones untouched |

The gate refusal is an intentional breaking behaviour change for one specific case — generating a blocking
revision without acknowledgment — and it is the point of the feature. It is recorded here explicitly rather
than shipped silently.
