# Ai-earn Phase 5 — Cloud Security Model & Trust Boundaries

**Baseline:** `main` (`1ea385cd0315e9af44ebdec9f98bae3ee7d16912`, `tools/security_check.py`, `local_server.py`, `postgres_adapter.py`)  
**Invariant:** Cloud deployment must preserve or strengthen all Phase 4 local security controls (`CSRF`, `Origin`/`Host`, `CSP`, `SSRF`, owner isolation, immutable `state_audit`, `live_blocked: true`).

---

## 1. Trust Boundaries Diagram

```text
[ZONE 0: UNTRUSTED INTERNET & BROWSER]
  - User browser, external marketplace webhooks/APIs, external RSS/opportunity sources
        |
        | (HTTPS TLS 1.3 only; Strict Host + Origin allowlist; rate limits)
        v
[ZONE 1: EDGE / CLOUD API (FastAPI Modular Monolith)]
  - Auth & Session boundary (__Host- cookie + CSRF header, 16 KB / 1 MB body caps)
  - SSRF outbound validator (`validate_public_fetch_url`) + external text sanitizer
  - Resolves verified `owner_id` -> NEVER trusts client-supplied owner_id
        |                                       |
        | (Pre-auth role: auth schema only)     | (App role: NOBYPASSRLS + SET LOCAL app.owner_id)
        v                                       v
[ZONE 2: PERSISTENCE BOUNDARY (Managed PostgreSQL + Private S3)]
  - `auth.*` isolated from business RLS tables
  - `FORCE ROW LEVEL SECURITY` on all owner-scoped tables
  - Append-only `state_audit` & `state_operations` (no UPDATE/DELETE privileges)
  - Private S3 bucket (public access blocked; presigned GET URLs only)
        ^
        | (VPC/TLS + DB lease fencing)
[ZONE 3: CLOUD WORKER BOUNDARY]
  - Claims durable `worker_jobs` via `FOR UPDATE SKIP LOCKED` + `lease_id`
  - Verifies human `approval_status == 'approved'` before consequential actions
        ^
        | (Outbound HTTPS/WSS ONLY from user machine; hashed revocable Agent Token)
[ZONE 4: OPTIONAL LOCAL AGENT & USER WORKSTATION]
  - Never opens public/LAN listening ports; never exposes local SQLite DBs
  - Scoped to explicit allowlisted folders + loopback Ollama (`127.0.0.1:11434`)
```

---

## 2. Authentication, Session & Web Security Hardening

1. **Loopback Server Protection Preserved:**
   - `EarnOSHTTPServer` (`ai_earn/local_server.py`) refuses any non-loopback bind (`127.0.0.1`, `localhost`, `::1`). It is **never** exposed behind a public tunnel or reverse proxy for multi-tenant cloud traffic.
2. **Cloud HTTP & Cookie Hardening (FastAPI):**
   - Session cookie uses `__Host-ai_earn_session` (`HttpOnly; Secure; SameSite=Strict; Path=/`) with 256-bit opaque tokens stored only as SHA-256 digests in `auth.sessions`.
   - Password hashing preserves PBKDF2-HMAC-SHA256 (`600,000` iterations) with dummy-hash timing equalization on unknown usernames; recovery codes remain 43-char single-use tokens stored hashed.
   - **CSRF / Origin / Host:** State-changing `POST`/`PUT`/`PATCH`/`DELETE` requests require matching `X-CSRF-Token` plus validated `Host` and `Origin` against an explicit `AI_EARN_ALLOWED_ORIGINS` allowlist (no wildcard `*` CORS with credentials).
   - **Headers & Body Limits:** Preserve `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and `16 KB` / `1 MB` payload limits.
3. **Database-Backed Rate Limiting:**
   - Login, registration, password reset, and agent-pairing rate limits (`auth_attempts`) persist in PostgreSQL so multi-replica API containers share lockouts.

---

## 3. Tenant Isolation & Database Security

1. **Dual-Layer Owner Isolation:**
   - Application queries keep explicit `owner_id` predicates and `_authorized_transaction`-equivalent unit-of-work verification.
   - PostgreSQL adds mandatory **database-enforced** isolation: every business table carries `owner_id TEXT NOT NULL`, `ENABLE ROW LEVEL SECURITY`, and `FORCE ROW LEVEL SECURITY` using `owner_id = current_setting('app.owner_id', true)`.
2. **Least-Privilege Database Roles:**
   - **`ai_earn_migrator`:** Runs schema migrations only during deployment; never used by runtime API/worker containers.
   - **`ai_earn_auth`:** Limited strictly to `auth.accounts`, `auth.sessions`, `auth.auth_attempts`, `auth.auth_audit`. Cannot read or write business tables.
   - **`ai_earn_app`:** Non-superuser role with `NOBYPASSRLS`. Cannot `TRUNCATE`, `ALTER`, or `DELETE`/`UPDATE` `state_audit`.
3. **Fail-Closed Connection Policy:**
   - Missing `app.owner_id` causes RLS policies to return **zero rows** on `SELECT` and reject `INSERT`/`UPDATE`/`DELETE` via `WITH CHECK`.
   - Missing `AI_EARN_POSTGRES_DSN` in `postgres` mode fails startup immediately (never silently falls back to local SQLite).

---

## 4. Cloud Worker & Optional Local Agent Security

1. **Worker Identity & Lease Integrity:**
   - Cloud Workers authenticate to PostgreSQL over TLS using dedicated worker credentials (`ai_earn_app`) and **never** reuse a user's 30-minute browser session token.
   - Workers claim tasks with a cryptographic `lease_id` and `lease_until`; state commits require `WHERE id = %s AND lease_id = %s` so expired workers cannot overwrite newly leased runs.
2. **Local Agent Pairing & Authentication:**
   - Pairing requires an authenticated browser user to generate a short-lived single-use pairing code (5-minute TTL).
   - The Local Agent exchanges the pairing code for a scoped, revocable **Agent Token** (stored as SHA-256 digest in `local_agents`), bound strictly to `owner_id` and `agent_id`.
   - **Outbound-Only Communication:** The Local Agent initiates HTTPS/WSS connections to the Cloud API; it binds **zero** external ports and rejects requests if TLS certificate validation fails.
3. **Local Agent Execution Boundaries & Privacy:**
   - Only tasks with `execution_target = 'local'` and an allowlisted capability (`ollama_inference`, `approved_folder_read`, `approved_local_tool`) may run locally.
   - File access enforces canonical path normalization (`Path.resolve(strict=True)`) within user-configured local allowlist roots, rejecting symlinks/reparse points and never touching `AI_EARN_AUTH_DB` / `AI_EARN_STATE_DB` SQLite files.
   - Local Ollama calls are restricted to validated loopback `127.0.0.1:11434` / `localhost:11434`.

---

## 5. Artifact Storage, SSRF, Prompt Injection & Secrets

1. **Private Object Storage (S3-Compatible):**
   - Public bucket ACLs and bucket policies are disabled (`BlockPublicAcls`, `BlockPublicPolicy`).
   - Object keys are server-generated (`tenants/{owner_id}/artifacts/{type}/{uuid}`); client filenames are stored only as sanitized metadata.
   - Downloads require session authorization + owner check, returning short-lived presigned GET URLs (`<= 300s`) with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`.
2. **SSRF & Prompt-Injection Controls:**
   - Outbound opportunity/marketplace fetches in Cloud API and Cloud Worker continue passing through `validate_public_fetch_url()` (blocking private/loopback/link-local/metadata IPs like `169.254.169.254`, disabling open redirects to private nets).
   - External untrusted text continues passing through `sanitize_external_text()` before storage or AI prompt inclusion, and AI assistants cannot self-approve consequential actions.
3. **Secret Management & Live Payment Gate:**
   - Database DSNs, S3 keys, marketplace tokens, and AI provider keys are injected via platform secret management into environment variables at runtime—never `.env` files in production, never logged (`StructuredLogger` redaction), and never stored in Git (`tools/security_check.py`).
   - `ai_provider_configs` continues storing only SHA-256 key hashes when persisting metadata, or encrypted secret references if vault-backed execution is explicitly enabled later.
   - **Live Payments Remain Blocked:** `ProviderConfig(mode="live")` and `live_blocked: true` remain enforced until explicit M11 manual compliance/security sign-off.
