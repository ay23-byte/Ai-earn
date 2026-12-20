# Security Threat Analysis — AI Product Factory Milestone

Scope: threats specific to the factory pipeline. General application threats are covered by the
repository's existing `docs/THREAT_MODEL.md` and are not restated here.

**Method**: derived from source inspection at `main` `5e1c928`. Each entry states the current control,
the residual risk, and what this milestone must not weaken.

---

## 1. Generated-code execution

| Threat | Control (verified) | Residual | Milestone rule |
|---|---|---|---|
| Untrusted generated code runs on host | `product_qa._test_suite` executes only via `unshare` user/mount/PID/net with `resource` limits; returns `unverified` with a reason when unavailable | Linux-only; sandbox absent elsewhere | **Do not** add any host-execution path. Preview must stay non-executing (FR-024) |
| Docker escape via mutable base image or socket | `DockerSandboxRunner` rejects mutable tags, requires digest-pinned image, rootless `unix://` socket, `--network=none`, `--cap-drop=ALL`, `--no-new-privileges`, non-root uid | **No test starts a live container** — control is unexercised in CI | Do not present the Docker path as validated; keep status `EXPERIMENTAL` |
| Host secrets leaked into build container | `_minimal_env` allow-list; test asserts host canaries absent | New env vars could bypass if added carelessly | No new env forwarding |

## 2. Silent capability overstatement

| Threat | Control | Residual | Milestone rule |
|---|---|---|---|
| User believes a requirement was implemented when it was approximated | **None today** — this is the gap C17/FR-005 | High | M1 must make every requirement's outcome explicit and auditable |
| Docs claim a capability the code lacks | Constitution vocabulary; corrected matrix (PR #137) | No automated consistency check | Each milestone PR updates the matrix with test evidence (SC-010) |
| Preview mistaken for the running product | `preview_job` states it "does not run generated project code" and returns its mode | Low | Preserve the mode field verbatim |

## 3. Approval and authority

| Threat | Control | Residual | Milestone rule |
|---|---|---|---|
| Generation from an unapproved or stale revision | Hash comparison; approval event looked up by `content_hash`; fails closed | Low | Lifecycle must not create a path that skips binding (FR-010) |
| AI output authorizes an action | Tool dispatch gated; approvals require explicit owner action tied to exact package | Low | Model output stays input, never authority (FR-040) |
| Rejected change still applied | `apply_safe_repair` requires exact-diff approval | Low | M4 preserves this pattern |
| Emergency stop bypassed | `emergency_stop`/`is_stopped`; `blocked_emergency` in orchestrator/worker | Low | Do not add a dispatch path that skips the check |

## 4. Tenant isolation and data

| Threat | Control | Residual | Milestone rule |
|---|---|---|---|
| Cross-owner access to specs/packages | Owner-scoped queries; server-side authz from session; client identity ignored | RLS exercised only in the PostgreSQL gate | New tables owner-scoped identically (FR-034/FR-035) |
| Artifact path traversal | Server-derived keys; archive creation rejects unsafe paths; no host extraction during delivery | Low | Fit report and lifecycle records follow the same rule |
| Deleted account retains artifacts | Deletion purges factory records, minimal audit retained | Low | New records must participate in deletion (FR-039) |

## 5. Package and artifact integrity

| Threat | Control | Residual | Milestone rule |
|---|---|---|---|
| Credential in generated package | `_SECRET_PATTERNS` + `_PLACEHOLDER_LEAK_RE` block approval | Regex-based; novel formats may evade | Do not relax on fit-report integration |
| Package swapped after approval | `read_package_bytes(verify=True)`; manifest SHA-256 per file | Low | Export path unchanged |
| Non-deterministic artifact | Fixed ZIP timestamps | Low | Fit report must be deterministic or excluded from the hash |

## 6. Data integrity

| Threat | Control | Residual | Milestone rule |
|---|---|---|---|
| Revision mutated in place | Append-only revisions; `content_hash` | Low | Lifecycle transitions are also append-only |
| Duplicate package/audit on retry | Stable operation keys, durable Product Factory artifact-effect receipt, atomic write-once artifact creation, and SHA-256 reconciliation | Arbitrary external-provider effects remain at-least-once; no exactly-once claim | New endpoints reuse the same pattern; refuse digest conflicts |
| False "completed" after interruption | Durable artifact receipt plus lease fencing and worker/factory heartbeat/reclaim | PostgreSQL CI tests queue contention/reclaim/RLS, but artifact-acceptance crash injection is SQLite/fake-store only | Lifecycle state must reflect artifacts that exist (FR-033) |

---

## Threats explicitly **not** introduced

- No new external network egress (no hosting/provider calls added).
- No new credentials or secret storage.
- No new runtime dependency.
- No change to payment or authentication code.
- No host filesystem extraction of generated archives.

## Requirement cross-reference

FR-024/025/026 (preview), FR-034/035/036 (authz/isolation/execution), FR-037/038 (audit/emergency),
FR-039 (deletion), FR-040 (AI distrust), SC-003/004/008/009 (truthfulness).
