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
