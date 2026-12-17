# Quickstart: AI Product Creation Engine (Feature 004, M1)

How a reviewer or owner exercises the feature **after** implementation. Until then, treat every step as
`NOT_IMPLEMENTED`.

---

## 1. Prerequisites

```bash
python3 --version          # 3.11+ ; local mode is stdlib-only (constitution VI)
python3 -m unittest discover -s tests -t .   # baseline must be green first
```

Optional, for `mode: external` / `mode: local` generation:

| Provider | Requirement | Reported mode |
|---|---|---|
| none | stub provider (offline) | `simulated` |
| Ollama | `ollama serve` on loopback + model pulled | `local` |
| OpenAI-compatible / hosted | configured base URL + key in existing config | `external` |

Configure through the existing AI provider settings — **not** a new config file. `mode` is derived from the
provider class, so a misconfigured remote provider cannot be reported as `simulated`.

---

## 2. Confirm execution isolation before trusting any result

```bash
unshare --user --map-root-user true && echo "isolation available"
```

- available → builds can report `passed` / `failed`
- unavailable → builds report **`not_executed`** and the feature says so explicitly; it does not fall back to
  running generated code on the host

Verified on this host at `04bc2a9`: available, and 5 generated tests executed inside the sandbox in 0.863 s.

---

## 3. Drive the lifecycle

```bash
# 1. a specification must exist and its current revision must be acknowledged (Feature 003 gate)
curl -s -X POST "$BASE/api/v1/workspace/product-specifications/$SPEC/generation" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"mode":"ai","operation_key":"demo-0001","max_repair_attempts":3}'
# → 202 {generation_id, status:"queued", mode, provider, verified:false}

# 2. poll status — read build.outcome, not the HTTP code
curl -s "$BASE/api/v1/workspace/generation/$GID" -H "Authorization: Bearer $TOKEN"

# 3. inspect the real source that was authored
curl -s "$BASE/api/v1/workspace/generation/$GID/files" -H "Authorization: Bearer $TOKEN"
curl -s "$BASE/api/v1/workspace/generation/$GID/files/app/api.py" -H "Authorization: Bearer $TOKEN"

# 4. see it run (sandboxed, loopback-only) — or get an explicit unavailability, never a host fallback
curl -s "$BASE/api/v1/workspace/generation/$GID/preview" -H "Authorization: Bearer $TOKEN"

# 5. cancel — owner-facing, idempotent, never reports a cancelled run as ready
curl -s -X POST "$BASE/api/v1/workspace/generation/$GID/cancel" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"operation_key":"demo-cancel-01"}'
# → 200 {status: "cancelling" | "cancelled", previous_status, artifacts_retained: true}

# 6. compare revisions
curl -s "$BASE/api/v1/workspace/product-specifications/$SPEC/generations" -H "Authorization: Bearer $TOKEN"
curl -s "$BASE/api/v1/workspace/product-specifications/$SPEC/generations/$A/diff/$B" -H "Authorization: Bearer $TOKEN"
```

---

## 4. What honest output looks like

| Observed | Correct interpretation | Incorrect interpretation |
|---|---|---|
| `mode: simulated` | deterministic stub output; proves the pipeline, **not** product quality | "AI generated my app" |
| `mode: local` / `external` | a real provider authored it; `verified` is still `false` | "verified" |
| `build.outcome: passed` | tests executed in isolation and passed | "production ready" |
| `build.outcome: failed` | authored source did not pass; see `error_class` | "the feature is broken" |
| `build.outcome: not_executed` | **nothing was executed** | "it passed" — this is the misreading to avoid |
| `verified: false` | AI output is unreviewed draft | "approved" |

Approval, publication, deployment and payment are **out of scope for M1** and still require the existing
owner-approved flows.

---

## 5. Troubleshooting

| Symptom | Cause | Action |
|---|---|---|
| `409 generation_revision_not_acknowledged` | current revision moved past the acknowledged one | re-run fit evaluation and re-acknowledge (Feature 003) |
| `503 generation_enqueue_failed` | the request could not be durably queued | nothing was created; retry — this is not a partial success |
| `409 operation_key_conflict` | same `operation_key`, different payload | use a new key per distinct request |
| `409 generation_not_cancellable` | terminal-success state cannot be withdrawn | use the existing approval flow, not cancellation |
| `409 generation_provider_unavailable` | no usable provider | configure a provider, or expect `simulated` with stub |
| `422 generation_invalid` | authored plan/source broke a structural rule (traversal, third-party import, oversize) | read `error.message`; it names the rule |
| `503 preview_unavailable` | no isolation on this host | expected on such hosts; preview is not faked |
| `429 preview_limit` | a preview is already live for this owner | wait for expiry (default 300 s, D4) |
| build `not_executed` | sandbox absent | install `unshare` capability; do **not** disable the check |

Never resolve any of these by weakening the validator, the sandbox, or a test.
