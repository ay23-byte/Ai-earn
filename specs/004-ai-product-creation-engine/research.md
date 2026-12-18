# Research: AI Product Creation Engine (Feature 004, M1)

Research questions are answered from **executed evidence at `04bc2a9`**, not from documentation.

---

## R1. Does the tree already generate working applications, or only mockups?

**Question**: The request forbids "static mockups or placeholder Python pages." Does that describe the current
state?

**Method**: generated a package in this checkout and inspected it.

```python
ApplicationGenerator().generate({"product_category": "online course platform", ...})
```

**Observed**: 24 files, ~86 KB.

```
app.py                    182   WSGI entry
app/server.py            9449   routing, security headers, error pages
app/api.py              14810   JSON API, CSRF, rate limiting, session auth
app/security.py          9772   PBKDF2 password hashing, hashed session tokens
app/frontend.py         16238   server-rendered pages
app/components.py        3800   nav/layout/status regions
app/database.py          3386   schema + connection
app/migrations/0001_initial.sql 2523
app/settings.py          1768   env-driven config
app/static/{app.js,styles.css} 17011
tests/test_generated_application.py 10662
README.md / LICENSE / ATTRIBUTION.md / product-manifest.json / pyproject.toml
requirements.txt / requirements.lock / .env.example / .gitignore
```

**Conclusion**: the tree already produces a real, runnable, tested application. The request's premise is
therefore partly already satisfied. Re-deriving it would violate constitution I. **The genuine gap is not
"working output" but "AI-authored, requirement-specific output beyond 8 fixed families."** This reframing is
the most important outcome of research and it changed the whole specification.

---

## R2. Does generated code actually execute, and is the execution isolated?

**Question**: Can the engine honestly claim "tests passed"?

**Method**: ran `product_qa._test_suite` on the generated package in this checkout.

**Observed**:
```
5 generated tests passed in 0.863s inside a Linux user, PID, mount, and network
namespace with read-only project/system/interpreter mounts.
```

Read from `product_qa.py`:
- `_SANDBOX_SETUP`: `mount --make-rprivate /`, tmpfs root (96 MB), `/usr /lib /lib64 /bin` bind-mounted
  **read-only**, project bind-mounted **read-only**, tmpfs `/tmp` (32 MB), `proc` with
  `nosuid,nodev,noexec,hidepid=2`, only `null/zero/urandom` in `/dev`, then `chroot` + `execv` with `-I -B`.
- `unshare` provides user, PID, mount and **network** namespaces.
- `_qa_resource_limits`: CPU 60 s, AS 768 MB, FSIZE 2 MB, NOFILE 64, CORE 0, NPROC 64.
- `_namespace_sandbox_unavailable` raises rather than degrading.

**Conclusion**: isolation is genuine and the claim "tests passed" is defensible. This is a **reusable asset**;
the plan reuses it instead of writing a second sandbox. Notably it is *stronger* than what a naive new
implementation would produce, and `set -eu` means preparation failure aborts rather than silently running
unconfined.

---

## R3. What does the AI provider seam actually allow?

**Observed** (`ai_assistant.py`): `ProviderBase` (abstract), `StubProvider` (deterministic offline),
`OllamaProvider` (loopback), `OpenAICompatibleProvider`, `HostedProvider`; `AIProviderConfig` persists
provider/model/base_url per owner and tracks usage.

Used by specification drafting (`_generate_product_specification`) — **not** by code generation. Nothing in
`app_generator/` references a provider.

**Conclusion**: the seam is adequate for a code-authoring adapter without new transport. Constitution V
requires AI to go through it, so the adapter must sit on top of `ProviderBase` and must not add a fifth
transport.

---

## R4. Repair: what exists, and is it enough?

**Observed**: `apply_safe_repair` supports **exactly one** `check_id` (`responsive_layout`) and appends a
bounded CSS media query; it refuses if already applied; `add_repair_to_report` records diff + retest result;
`repair_history` is part of the QA report.

**Conclusion**: not a general repair loop. There is no attempt limit, no loop, and no non-CSS repair. M1
implements a bounded loop that (a) keeps the existing recipe as one candidate, (b) can ask the provider for a
targeted patch, and (c) refuses any repair that would install a dependency or widen permissions.

---

## R5. Preview: what exists?

**Observed**: `ProductFactory.preview_job` returns product metadata and acceptance rows; for non-`website_asset`
types it decodes a packaged `preview.html` and enforces `≤24 000` bytes, no `script|iframe|object|embed|form`,
and requires `script-src 'none'` + `connect-src 'none'` CSP. The generated project itself ships
`entrypoint.py serve --host/--port` and `server.py serve()`, and its tests drive `application(environ,
start_response)` directly.

**Gap**: nothing in Ai-earn ever boots the generated app. There is no running preview, no file inspection route,
no revision diff.

**Constraint from constitution IV**: loopback-only, no LAN bind, no tunnel, no reverse proxy in front of the
local server. So a "running preview" must be: sandboxed process bound to loopback + relay through the
authenticated owner-scoped route. It must **not** be a second public surface, and must not be achieved by
serving generated code on the host when the sandbox is unavailable.

---

## R6. Security analysis of the specific things this feature adds

The new attack surface is: **provider-authored text becoming executable code**. Existing surfaces (sandbox,
auth, storage) are reused unchanged, so analysis concentrates on the new path.

| # | Vector | Why it is new here | Control | Test |
|---|---|---|---|---|
| S1 | Path traversal (`../../x`) | Provider controls filenames | Normalise with `PurePosixPath`, reject `..`, absolute, drive letters, empty segments; confine under root via resolved-prefix check | T: traversal set rejected |
| S2 | Absolute host paths (`/etc/...`) | Provider may "helpfully" write absolute | Reject any path that is absolute or whose resolved form escapes root | T: absolute paths rejected |
| S3 | Symlink escape | Provider cannot create symlinks via our writer, but archives could | Reject non-regular entries on read; writer refuses symlink targets | T: symlink entry rejected |
| S4 | Dependency smuggling (`import requests`) | Would require install → supply chain | AST import scan against `sys.stdlib_module_names`; reject with module named | T: third-party import rejected |
| S5 | Dynamic import bypass (`__import__("req"+"uests")`) | Static import scan is insufficient alone | Combined: AST scan **and** sandbox has no site-packages and no network, so a dynamic import fails at runtime inside the sandbox | T: sandboxed dynamic import fails; document residual risk |
| S6 | Secret injection into generated code | Provider prompted with user content could echo secrets | Secrets are never placed in the generation prompt; `_secret_scan` runs before execution | T: secret patterns rejected |
| S7 | Resource exhaustion (huge files / many files) | Provider controls size | Bounds on file count, per-file size, total size; reject before writing | T: oversize plan rejected |
| S8 | Prompt injection via specification text | Spec is owner-authored but may contain pasted content | Generation output is schema-bound and never decoded as instructions; no tool execution during generation | T: injected instruction does not alter control flow |
| S9 | Fork bomb / infinite loop in generated code | New code shapes | Existing rlimits (NPROC 64, CPU 60 s) + wall-clock timeout | T: timeout honoured, state terminal |
| S10 | Preview fallback executing on host | The tempting "if sandbox fails, serve directly" | Explicit unavailability; no host fallback path exists | T: forced sandbox-unavailable ⇒ route reports unavailable |
| S11 | Cross-owner preview/file access | New read routes | Owner-scoped transaction; second owner gets `AccessDenied` → `404` | T: isolation |
| S12 | Approval bypass via new route | New generation route could skip the gate | Route calls the same `_require_acknowledged_fit` gate as template generation | T: unacknowledged blocking revision refused |

**Residual risk accepted and documented**: a determined provider could construct a module name at runtime that
passes the AST scan. It cannot succeed *in practice* because the sandbox has no network and no third-party
site-packages, so the import raises. This is defence-in-depth, not a guarantee; it is recorded rather than
claimed as airtight.

---

## R7. Does this need a schema migration?

**Considered**: reuse `product_specification_events.details_json` for everything.

**Finding**: the repair bound needs an atomic per-generation attempt count. Counting rows in Python inside the
existing write lock is correct for SQLite single-writer but weak under PostgreSQL concurrency, and the existing
`worker_jobs` table already models `attempts`/`max_attempts` as columns — so columns are the established
pattern for bounds that must not race.

**Decision**: additive migration **v38**, one table `product_generation_attempts`, following the existing
backup-then-migrate contract. Generation records reuse the event stream. **Alternative (zero migration) is
stated in `plan.md` §4 and left as an explicit review decision**, because the constitution requires
justification rather than concealment for schema changes.

---

## R8. What must not be claimed

- A configured external provider has **not** been exercised against a live remote service in this work unless a
  test shows it; provider paths are `/ UNVERIFIED LIVE` unless proven.
- `simulated` output must never be described as production-ready.
- Passing CI means the checks pass; it does not mean the generated products are commercially viable.
- The unified lifecycle (request Phase 2) is M2 and will be `NOT_IMPLEMENTED` in the matrix for M1.

---

## R9. Is there a durable worker to accept a generation? (D3, correction 1)

**Question**: `202 Accepted` is only honest if a restart does not lose the request. Is there a durable job store?

**Observed** (`ai_earn/worker/cloud_worker.py`):
- `enqueue_job` (`:403`) inserts into `worker_jobs` inside one transaction, validates `job_type` against
  `SUPPORTED_JOB_TYPES` (`:24`, four values), rejects generic consent records as authorization, and audits the
  enqueue.
- `claim_next_job` (`:550`) leases with `FOR UPDATE … SKIP LOCKED` on PostgreSQL and an `IMMEDIATE` transaction
  on SQLite, and recovers expired leases up to `max_attempts`.
- `_finish_job_fenced` (`:724`) completes with `WHERE id=? AND owner_id=? AND lease_id=? AND status='leased'`,
  returning `False` when the fence no longer holds.
- `_run_job_action` (`:671`) already dispatches `product_build` to `ProductFactory.run_job` — a synchronous,
  API-called path today.

**Conclusions that changed the design**:
1. A durable queue exists and is reusable, so `202` is legitimate — but only if the generation record **and** the
   job are committed before the response. Hence FR-032 and the `503 generation_enqueue_failed` path.
2. `product_generation` is **not** in `SUPPORTED_JOB_TYPES`, so the worker needs one added type and one branch.
   That is an edit to shared code with four other tenants, so it is called out as a risk and bounded: no schema
   change to `worker_jobs`, existing job-type tests must stay green.
3. The fenced completion is the mechanism that makes cancellation safe without a schema change (§R10).

---

## R10. Can cancellation be expressed without altering `worker_jobs`? (correction 2)

**Observed**:
- `worker_jobs` is created by `ensure_worker_schema()` (`:234`) with `CREATE TABLE IF NOT EXISTS` on a
  **companion** SQLite file (`<state>.worker.sqlite3`) or the shared PostgreSQL database — it is **outside** the
  migration chain entirely.
- Its status `CHECK` lists six values and contains no `cancelled`.
- `agent_hub.py` already implements cancellation for `local_agent_jobs` with a `cancelling` → `cancelled`
  shape: `cancel_job` (`:620`) flips `queued`→`cancelled` and `leased`→`cancelling`; `heartbeat_job` (`:735`)
  reports `cancelled: True`; `complete_job` (`:792`) computes
  `final_status = "cancelled" if cur_status == "cancelling" else status`.

**Conclusion**: adding `cancelled` to `worker_jobs` would require a table rebuild that the migration chain does
not manage, on a table shared by four unrelated job types — a constitution I violation and a stability risk.
Instead, cancellation is recorded on the **generation record** and enforced by (a) the worker re-reading it
before each side effect and (b) the existing lease fence. This satisfies FR-036..FR-038 with no change to the
shared table. The `agent_hub` implementation is reused as the *pattern*, not by sharing the table.

**Chosen answer to correction 2**: cancellation is **externally available** (`POST /generation/{id}/cancel`),
not internal-only. The justification for exposing it is that a generation spends provider quota and a sandbox
CPU budget; hiding cancellation would leave the owner unable to control their own spend. It is one extra route,
fully specified and tested, rather than an undocumented internal escape hatch.

---

## R11. Where is the atomic attempt cap actually enforced? (D1)

**Question**: can "bounded repair" be proven under concurrency, on both backends?

**Observed**:
- SQLite state writes begin with `BEGIN IMMEDIATE` (`auth_storage.py:141`), so the write lock is taken before
  the read — a conditional insert is serialised by the engine, not by Python.
- PostgreSQL exposes `pg_advisory_xact_lock` already in use (`postgres_backend.py:301`) for the pilot
  registration path, giving a precedent for transaction-scoped serialisation.
- `worker_jobs` models `attempts`/`max_attempts` as columns protected by the claim predicate — the established
  repository pattern is to enforce bounds in the database, not in Python.
- PostgreSQL schema is compiled by `build_postgres_schema()` with `state_version=LATEST_SCHEMA_VERSION`, and
  `tests/test_pr105_postgres_persistence.py:173` asserts **exactly 86** state tables.

**Conclusions**:
1. The cap must be a `UNIQUE(generation_id, attempt_number)` constraint plus a conditional insert, not a Python
   `max()+1`. Otherwise a race produces an extra attempt and "bounded" is unproven.
2. v38 costs more than one file: `LATEST_SCHEMA_VERSION`, `migrate_to_v38`, `postgres_schema.py`, and the
   86→**88** state-table count (plus 84→86 RLS-scoped tables) — it creates two tables, not one. An earlier draft
   of this line said 86→87. Recording the exact line numbers now prevents a late CI failure being "fixed" by relaxing the
   parity assertion.
3. **Asymmetry found and not smoothed over**: `backup_to` is a `StateStorage` method; `postgres_backend.py`
   contains no application-level backup. So backup-before-migration is a SQLite guarantee only. For PostgreSQL
   the mitigating fact is that v38 is create-only, bounding rollback to `DROP TABLE`.
