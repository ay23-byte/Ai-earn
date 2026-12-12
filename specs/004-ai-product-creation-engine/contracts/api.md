# API Contracts: AI Product Creation Engine (Feature 004, M1)

**Feature**: 004-ai-product-creation-engine | **Date**: 2026-12-11

Additive routes on the existing workspace API, under the existing prefix `/api/v1/workspace`.

**Envelope** (verified in `workspace_api.py:1293`, not assumed):

```json
{"ok": true,  "data": {…}, "error": null}
{"ok": false, "data": null, "error": {"code": "…", "message": "…"}}
```

Auth: the existing session-bound authorized transaction. Ownership is resolved server-side; **no
client-supplied owner is accepted**. Non-owner access is indistinguishable from a nonexistent resource.

---

## 1. `POST /product-specifications/{id}/generation`

Request AI-authored generation for the **acknowledged** revision.

**Request**

```json
{"mode": "ai", "operation_key": "…8-128 chars…", "max_repair_attempts": 3}
```

`mode` is `ai` (M1). `template` is **not** accepted here — it remains the existing factory path, and adding a
second way to request it would create two paths to the same artifact.

**202 Accepted**

```json
{"ok": true,
 "data": {"generation_id": "…32 hex…",
          "status": "queued",
          "specification_id": "…", "revision_id": "…", "revision_hash": "…64 hex…",
          "mode": "local", "provider": "ollama", "model": "…", "verified": false},
 "error": null}
```

`202` reflects that generation is queued work, not synchronous. It is a **new status for this surface** (§6).

**Status codes**: `202` queued · `200` idempotent replay for the same `operation_key` · `400` malformed
request · `404` not found / not owner · `409` `generation_revision_not_acknowledged` (the acknowledged revision
is not the current one) · `409` `generation_provider_unavailable` · `422` `generation_mode_unsupported` (e.g.
`template`) · `503` workspace unavailable.

---

## 2. `GET /generation/{generation_id}`

**200**

```json
{"ok": true,
 "data": {"generation_id": "…", "status": "ready",
          "mode": "local", "provider": "ollama", "model": "…", "verified": false,
          "revision_hash": "…",
          "build": {"outcome": "passed", "attempts": 2, "duration_ms": 4120,
                    "sandbox": "user,pid,mount,network namespace; read-only mounts"},
          "files": {"count": 18, "total_bytes": 61234},
          "failure": null},
 "error": null}
```

Failure variant — the two are **distinct and must not be conflated**:

```json
{"ok": true,
 "data": {"generation_id": "…", "status": "not_executed", "build": {"outcome": "not_executed", …},
          "failure": {"code": "sandbox_unavailable",
                      "message": "Execution isolation is not available on this host; the project was validated but not executed."}},
 "error": null}
```

`not_executed` returns **200** with an explicit body rather than an error: the generation succeeded in
producing a validated project, and what is missing is execution — reporting `503` would misdescribe it as an
outage. Consumers must read `build.outcome`, never infer success from `200`.

**Status codes**: `200` · `404` not found / not owner · `503` workspace unavailable.

---

## 3. `GET /generation/{generation_id}/files`

**200**

```json
{"ok": true,
 "data": {"generation_id": "…",
          "files": [{"path": "app/api.py", "size": 14810, "sha256": "…64 hex…", "language": "python"},
                    {"path": "tests/test_generated_application.py", "size": 10662, "sha256": "…", "language": "python"}],
          "truncated": false},
 "error": null}
```

Paths are normalised POSIX relative paths, sorted. `truncated` is `true` only if the configured listing cap was
hit; the cap is stated in the body rather than silently dropping entries.

**Status codes**: `200` · `404` not found / not owner · `409` `generation_not_ready` · `503`.

---

## 4. `GET /generation/{generation_id}/files/{path}`

Returns the **actual authored source**, served as text — this is the primary evidence that output is real code.

**200** — `Content-Type: text/plain; charset=utf-8`, `Content-Security-Policy: default-src 'none'; sandbox`,
`X-Content-Type-Options: nosniff`. Served as text, never as HTML, so a generated file cannot become a page on
this origin.

**Status codes**: `200` · `404` not found / not owner / no such file · `409` `generation_not_ready` ·
`413` `file_too_large` (above the per-file read cap) · `422` `invalid_path` (traversal, absolute, or otherwise
not a normalised relative path) · `503`.

---

## 5. `GET /generation/{generation_id}/preview`

Boots the generated application **inside the sandbox** on loopback and relays one request.

**200** — proxied body with the generated app's own content type, plus:

```
Content-Security-Policy: sandbox allow-same-origin; default-src 'none'; style-src 'self' 'unsafe-inline'
```

Scripts are dropped in the preview regardless of what the generated app serves. The preview is for visual
confirmation; it is not a way to exercise the generated app's JavaScript.

Unavailable — **explicit, never a host fallback**:

```json
{"ok": false, "data": null,
 "error": {"code": "preview_unavailable",
           "message": "Preview requires execution isolation, which is not available on this host. The project was not served."}}
```

**Status codes**: `200` relayed · `404` not found / not owner · `409` `generation_not_ready` ·
`503` `preview_unavailable` · `429` `preview_limit` (one live preview per owner).

The route **never** binds a public interface, never opens a tunnel, and never proxies to a host-run process.

---

## 6. History and diff

### `GET /product-specifications/{id}/generations`

```json
{"ok": true, "data": {"generations": [
  {"generation_id": "…", "revision_id": "…", "revision_hash": "…", "status": "ready",
   "mode": "local", "provider": "ollama", "verified": false,
   "build_outcome": "passed", "created_at": "2026-12-11T…Z"}]}, "error": null}
```

### `GET /product-specifications/{id}/generations/{a}/diff/{b}`

```json
{"ok": true,
 "data": {"from": "…", "to": "…",
          "summary": {"added": 2, "removed": 0, "modified": 3, "unchanged": 13},
          "files": [{"path": "app/api.py", "status": "modified",
                     "old_sha256": "…", "new_sha256": "…",
                     "added_lines": 14, "removed_lines": 3,
                     "diff": "…unified diff, bounded…"}]},
 "error": null}
```

`diff` is present only for `modified` files and is truncated at the configured byte cap with `diff_truncated:
true`. Both generations must belong to the caller and to the same specification.

**Status codes**: `200` · `404` (either generation missing/not owned) · `409` `diff_generation_mismatch`
(different specifications) · `503`.

---

## 7. Status-code novelty (verified, not assumed)

| Status | Prior usage on this surface | Introduced here? |
|---|---|---|
| `202 Accepted` | Not used by the workspace API; it returns 200/201/400/404/405/503 today. | **Yes — new.** |
| `409` | Introduced to this surface by Feature 003 (`fit_*`). | Reused — not new. |
| `422` | Introduced to this surface by Feature 003 (`fit_acknowledgement_mismatch`). | Reused — not new. |
| `413` | **None** found in `workspace_api.py`. | **Yes — new.** |
| `429` | **None** found in `workspace_api.py`. | **Yes — new.** |

No existing status code, message, or error `code` string changes.

---

## 8. Error-type surface — the dispatch trap

The workspace API classifies by **name**, not MRO:

```python
if type(exc).__name__ in {"ProductSpecificationError", …}:
```

Feature 003 documented this (`contracts/api.md` §5) and fixed the fit types. **The same trap applies here**:
any new exception subclassing a handled type but not listed by name falls through to `503
workspace_unavailable`, which misstates a client error as an outage and invites a futile retry.

Required narrow types, each added to the dispatch set in the same commit:

| Type | Parent | Raised when | HTTP | `code` |
|---|---|---|---|---|
| `GenerationRevisionNotAcknowledged` | `ProductSpecificationError` | acknowledged revision ≠ current | 409 | `generation_revision_not_acknowledged` |
| `GenerationProviderUnavailable` | `ProductSpecificationError` | no usable provider configured | 409 | `generation_provider_unavailable` |
| `GenerationModeUnsupported` | `ProductSpecificationError` | `mode` not supported on this route | 422 | `generation_mode_unsupported` |
| `GenerationValidationError` | `ProductSpecificationError` | plan/source violates a structural rule | 422 | `generation_invalid` |
| `GenerationNotReady` | `ProductSpecificationError` | artifact inspected before `ready` | 409 | `generation_not_ready` |
| `GenerationPathInvalid` | `GenerationValidationError` | traversal/absolute/abnormal path | 422 | `invalid_path` |
| `GenerationFileTooLarge` | `GenerationValidationError` | file above read cap | 413 | `file_too_large` |
| `PreviewUnavailable` | `ProductFactoryError`* | isolation unavailable for preview | 503 | `preview_unavailable` |
| `PreviewLimit` | `ProductFactoryError`* | owner already has a live preview | 429 | `preview_limit` |
| `DiffGenerationMismatch` | `ProductSpecificationError` | generations from different specs | 409 | `diff_generation_mismatch` |

\* `PreviewUnavailable`/`PreviewLimit` subclass `ProductFactoryError` because preview is a factory-adjacent
capability; both must still be listed by name, since the existing `{"ProductFactoryError", "ArtifactStoreError"}`
branch maps to `400` and would otherwise misclassify `503`/`429` as `400`.

**Verification requirement**: a test asserts every type above maps to its documented status through
`workspace_api`, so a future rename or an omitted set entry fails CI rather than silently degrading to `503`.

---

## 9. Contract-level guarantees

1. **No route here publishes, deploys, or charges.** Approval and publication remain on existing paths.
2. `verified` is `false` on every AI generation; no request field can set it.
3. `mode` is derived from the provider instance, never from response text.
4. `build.outcome` is one of `passed` / `failed` / `not_executed`; absent execution is `not_executed`.
5. File routes never render generated content as HTML on this origin.
6. Preview never falls back to host execution.
7. Non-owner access returns `404` identically to nonexistent.
