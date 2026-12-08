"""Production configuration hardening — validates production env without leaking secrets.

Never exposes the SQLite database over the network. Production is local-offline
first; any future HTTP layer must bind 127.0.0.1, never 0.0.0.0, and must not
serve *.sqlite3 files. Database paths must be owner-only and never under a web root.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, urlsplit

from .config import ConfigurationError, load_settings, load_database_paths, load_storage_config
from .secrets import validate_secret

# Production allowlist — change requires security review
PRODUCTION_ALLOWED_ENV = "production"
PRODUCTION_REQUIRED_VARS = ("AI_EARN_AUTH_DB", "AI_EARN_STATE_DB")
# Secrets must be env-only, never committed, length validated per service
WEBHOOK_SECRET_MIN = 32
WEBHOOK_SECRET_MAX = 128

_STAGING_FORBIDDEN_SNIPPETS: tuple[str, ...] = (
    "staging_pg_app_pw",
    "staging_pg_admin_pw",
    "minio_staging_user",
    "minio_staging_secret_pw",
    "tracker-demo-sandbox",
)
_LOCAL_PG_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1", "postgres"})
_REQUIRED_PG_SSLMODES: frozenset[str] = frozenset({"require", "verify-ca", "verify-full"})
_ALLOWED_CLOUD_SSE: frozenset[str] = frozenset({"AES256", "aws:kms"})


@dataclass(frozen=True)
class ProductionCheck:
    id: str
    passed: bool
    detail: str


def _is_private_db_path(path: Path) -> bool:
    """Check path is absolute and parent is private without leaking value."""
    if not path.is_absolute():
        return False
    # Parent privacy is checked via existing storage gates; here we just ensure
    # path does not look like web-exposed (never under dashboard/, /var/www, etc.)
    # and never binds 0.0.0.0 / network.
    p = str(path).lower()
    forbidden_substrings = ("dashboard", "www", "htdocs", "public", "static")
    # Allow dashboard-snapshot beside private dir, but never DB under dashboard
    if any(x in p for x in forbidden_substrings):
        return False
    return True


def _check_no_network_db_exposure(environ: Mapping[str, str]) -> ProductionCheck:
    """Ensure DB is never exposed via network listeners."""
    # We scan environ for any var that looks like binding to 0.0.0.0 with DB path
    # and verify that dashboard server is documented to bind 127.0.0.1 only.
    # Code-level guard: never start HTTP server on 0.0.0.0 with DB files in web root.
    # This check is documentary; runtime check verifies DB parent is not web-accessible.
    try:
        paths = load_database_paths(environ)
        # If DB paths are under a temp web root, fail
        if not _is_private_db_path(paths.auth) or not _is_private_db_path(paths.state):
            return ProductionCheck(
                "no_network_db_exposure",
                False,
                "Database must reside in a private owner-only directory, never under a web root (dashboard/www). "
                "Bind any HTTP server to 127.0.0.1 only; never 0.0.0.0.",
            )
        # Ensure no 0.0.0.0 binding is configured via env
        bind = environ.get("AI_EARN_BIND", "127.0.0.1")
        if bind == "0.0.0.0":
            return ProductionCheck(
                "no_network_db_exposure",
                False,
                "Refusing to bind 0.0.0.0 with local SQLite — database would be network-exposed. Use 127.0.0.1 only.",
            )
        return ProductionCheck(
            "no_network_db_exposure",
            True,
            "Database is private and not network-exposed; any HTTP must bind 127.0.0.1.",
        )
    except ConfigurationError as exc:
        return ProductionCheck("no_network_db_exposure", False, f"Invalid {exc.variable}")


def validate_production(environ: Mapping[str, str]) -> list[ProductionCheck]:
    """Validate production hardening. Never raises with secret values."""
    checks: list[ProductionCheck] = []
    # 1. Environment must be explicitly production
    try:
        settings = load_settings(environ)
        if settings.environment != PRODUCTION_ALLOWED_ENV:
            checks.append(
                ProductionCheck(
                    "environment",
                    False,
                    f"Environment is {settings.environment}, not production. Set AI_EARN_ENV=production only after readiness review.",
                )
            )
        else:
            checks.append(ProductionCheck("environment", True, "Environment is production."))
    except ConfigurationError as exc:
        checks.append(ProductionCheck("environment", False, f"Invalid {exc.variable}"))
        return checks

    # 2. Database paths present, absolute, private, not web-exposed
    try:
        paths = load_database_paths(environ)
        checks.append(ProductionCheck("database_paths", True, "AI_EARN_AUTH_DB and AI_EARN_STATE_DB are absolute paths."))
        # Private directory checks are done by storage gates; we re-check exposure
        checks.append(_check_no_network_db_exposure(environ))
        # Auth and state must be distinct files in same private directory
        if paths.auth == paths.state:
            checks.append(ProductionCheck("distinct_dbs", False, "Auth and state must be distinct files."))
        else:
            checks.append(ProductionCheck("distinct_dbs", True, "Auth and state are distinct."))
        if paths.auth.parent != paths.state.parent:
            checks.append(
                ProductionCheck(
                    "same_private_parent",
                    False,
                    "Auth and state must share the same private directory for backup atomicity.",
                )
            )
        else:
            checks.append(ProductionCheck("same_private_parent", True, "Auth and state share private parent."))
    except ConfigurationError as exc:
        checks.append(ProductionCheck("database_paths", False, f"Invalid {exc.variable}"))
        return checks

    # 3. Log level not DEBUG in production (avoid verbose secret leakage)
    level = environ.get("AI_EARN_LOG_LEVEL", "INFO")
    if level == "DEBUG":
        checks.append(
            ProductionCheck(
                "log_level",
                False,
                "Production must not use DEBUG level — would increase log volume and risk secret verbosity. Use INFO/WARNING/ERROR.",
            )
        )
    else:
        checks.append(ProductionCheck("log_level", True, f"Log level {level} is production-appropriate."))

    # 4. No .env auto-load (must be env-only)
    if Path(".env").exists() or Path("dashboard/.env").exists():
        checks.append(
            ProductionCheck(
                "no_dotenv",
                False,
                ".env file found — production must use process environment only; do not commit secrets. Remove .env and use OS env.",
            )
        )
    else:
        checks.append(ProductionCheck("no_dotenv", True, "No .env auto-load; secrets are env-only."))

    # 4b. Storage backend selection (fail-closed; never silently falls back to SQLite)
    try:
        storage_cfg = load_storage_config(environ)
        checks.append(
            ProductionCheck(
                "storage_backend",
                True,
                f"Storage backend '{storage_cfg.backend}' validated.",
            )
        )
    except ConfigurationError as exc:
        checks.append(
            ProductionCheck(
                "storage_backend",
                False,
                f"Invalid or incomplete {exc.variable}; refusing to fall back silently to SQLite.",
            )
        )

    # 5. Production readiness — offline foundation ready when automated checks pass; live remains blocked.
    # This gate reflects whether the 11 readiness checks (production_readiness.evaluate) all PASS.
    # For offline/local deployment, production ready = all automated checks PASS; live payments still blocked per M11.
    try:
        from .production_readiness import evaluate as _eval_prod

        _prod_eval = _eval_prod(dict(environ))
        _all_automated_pass = bool(_prod_eval.get("production_ready"))
    except Exception:
        _all_automated_pass = False
    # Also require the 4 hardening checks above to pass (except this gate itself)
    _hardening_pass = all(c.passed for c in checks)
    if _all_automated_pass and _hardening_pass:
        checks.append(
            ProductionCheck(
                "production_ready_gate",
                True,
                "Offline production ready: all automated checks PASS; live payments still blocked until M11 manual sign-off (see docs/PRODUCTION_READINESS.md).",
            )
        )
    else:
        checks.append(
            ProductionCheck(
                "production_ready_gate",
                False,
                "Production not ready — complete 11 automated checks and reviews (see docs/PRODUCTION_READINESS.md). Offline ready requires all checks PASS; live requires M11 sign-off.",
            )
        )

    return checks


def production_summary(environ: Mapping[str, str] | None = None) -> dict:
    """Return JSON-serializable hardening summary. Never includes secret values."""
    if environ is None:
        environ = dict(os.environ)
    checks = validate_production(environ)
    # Production ready when all checks pass (including the gate which now reflects automated readiness).
    # Live remains blocked regardless (see production_readiness.live_blocked).
    return {
        "production_hardened": all(c.passed for c in checks if c.id != "production_ready_gate"),
        "production_ready": all(c.passed for c in checks),
        "checks": [{"id": c.id, "passed": c.passed, "detail": c.detail} for c in checks],
        "guidance": "Local SQLite is not network-exposed. Bind any HTTP to 127.0.0.1, never 0.0.0.0. See docs/DEPLOYMENT.md (Windows local first) and docs/PRODUCTION_READINESS.md (11-item gate). Offline production ready when automated checks PASS; live still blocked.",
        "note": "Never expose *.sqlite3, *.sqlite3-wal, or dashboard-snapshot-*.json over the network. Live payments blocked until M11.",
    }


def _parse_pg_dsn_meta(dsn: str) -> dict[str, Any]:
    """Parse PostgreSQL DSN structure without retaining passwords or credentials."""
    parts = urlsplit(dsn.strip())
    scheme_ok = parts.scheme in {"postgresql", "postgres"}
    host = (parts.hostname or "").strip().lower()
    user = (parts.username or "").strip()
    password = parts.password or ""
    qs = parse_qs(parts.query)
    sslmode = (qs.get("sslmode", [""])[0] or "").strip().lower()
    return {
        "scheme_ok": scheme_ok,
        "host": host,
        "user": user,
        "has_password": bool(password),
        "uses_staging_pw": any(s in dsn for s in _STAGING_FORBIDDEN_SNIPPETS)
        or password.lower() in {"postgres", "password", "changeme", "admin", "secret"},
        "sslmode": sslmode,
        "normalized_target": f"{parts.scheme}://{host}:{parts.port or 5432}{parts.path}",
    }


def _valid_s3_bucket_name(bucket: str) -> bool:
    if not 3 <= len(bucket) <= 63:
        return False
    if bucket.startswith(".") or bucket.endswith(".") or bucket.startswith("-") or bucket.endswith("-"):
        return False
    return all(ch.islower() or ch.isdigit() or ch in ".-" for ch in bucket) and ".." not in bucket


def validate_cloud_production(
    environ: Mapping[str, str],
    *,
    include_api_controls: bool = True,
) -> list[ProductionCheck]:
    """Validate Cloud API / Worker production deployment config without echoing secrets.

    API-only onboarding and ops-auth checks are enabled by default. Migration and
    worker roles can opt out because they do not serve registration or ops routes.
    """
    checks: list[ProductionCheck] = []

    # 1. Explicit production environment
    try:
        settings = load_settings(environ)
        env_ok = settings.environment == PRODUCTION_ALLOWED_ENV
        checks.append(
            ProductionCheck(
                "environment",
                env_ok,
                "Environment is production." if env_ok else f"Environment is {settings.environment}, expected production.",
            )
        )
    except ConfigurationError as exc:
        checks.append(ProductionCheck("environment", False, f"Invalid {exc.variable}."))

    # 2. Managed PostgreSQL backend & TLS
    storage_backend = environ.get("AI_EARN_STORAGE_BACKEND", "sqlite").strip()
    app_dsn = environ.get("AI_EARN_POSTGRES_DSN", "").strip()
    admin_dsn = environ.get("AI_EARN_POSTGRES_ADMIN_DSN", "").strip()
    allow_local_pg = environ.get("AI_EARN_ALLOW_LOCAL_PG_FOR_TEST", "").strip() == "1"

    if storage_backend != "postgres":
        checks.append(
            ProductionCheck(
                "storage_backend",
                False,
                "Cloud production requires AI_EARN_STORAGE_BACKEND=postgres; SQLite is not permitted for hosted production.",
            )
        )
        checks.append(ProductionCheck("postgres_tls", False, "PostgreSQL DSN not configured."))
        checks.append(ProductionCheck("postgres_role_separation", False, "PostgreSQL DSN not configured."))
        pg_provisioned = False
    elif not app_dsn:
        checks.append(
            ProductionCheck("storage_backend", False, "Missing AI_EARN_POSTGRES_DSN for managed PostgreSQL.")
        )
        checks.append(ProductionCheck("postgres_tls", False, "AI_EARN_POSTGRES_DSN is missing."))
        checks.append(ProductionCheck("postgres_role_separation", False, "AI_EARN_POSTGRES_DSN is missing."))
        pg_provisioned = False
    else:
        meta = _parse_pg_dsn_meta(app_dsn)
        pg_provisioned = bool(meta["scheme_ok"] and meta["host"])
        host_ok = bool(meta["host"]) and (allow_local_pg or meta["host"] not in _LOCAL_PG_HOSTS)
        creds_ok = bool(meta["user"]) and meta["has_password"] and not meta["uses_staging_pw"]
        if not meta["scheme_ok"] or not host_ok:
            checks.append(
                ProductionCheck(
                    "storage_backend",
                    False,
                    "AI_EARN_POSTGRES_DSN must point to an external managed PostgreSQL host (postgresql://...).",
                )
            )
        elif not creds_ok:
            checks.append(
                ProductionCheck(
                    "storage_backend",
                    False,
                    "AI_EARN_POSTGRES_DSN must use provisioned non-default credentials.",
                )
            )
        else:
            checks.append(
                ProductionCheck("storage_backend", True, "Managed PostgreSQL backend DSN validated.")
            )

        env_ssl = environ.get("AI_EARN_POSTGRES_SSLMODE", "").strip().lower()
        effective_ssl = meta["sslmode"] or env_ssl
        if effective_ssl in _REQUIRED_PG_SSLMODES:
            checks.append(
                ProductionCheck(
                    "postgres_tls",
                    True,
                    f"PostgreSQL TLS enforcement active (sslmode={effective_ssl}).",
                )
            )
        else:
            checks.append(
                ProductionCheck(
                    "postgres_tls",
                    False,
                    "PostgreSQL TLS is required in production (sslmode=require, verify-ca, or verify-full).",
                )
            )

        if meta["user"].lower() in {"postgres", "rdsadmin", "azure_superuser"}:
            checks.append(
                ProductionCheck(
                    "postgres_role_separation",
                    False,
                    "Runtime AI_EARN_POSTGRES_DSN must use a non-superuser app role (e.g., ai_earn_app with NOBYPASSRLS).",
                )
            )
        elif admin_dsn:
            admin_meta = _parse_pg_dsn_meta(admin_dsn)
            admin_ssl = admin_meta["sslmode"] or env_ssl
            if admin_dsn == app_dsn or (admin_meta["user"] and admin_meta["user"] == meta["user"]):
                checks.append(
                    ProductionCheck(
                        "postgres_role_separation",
                        False,
                        "AI_EARN_POSTGRES_ADMIN_DSN must be distinct from runtime AI_EARN_POSTGRES_DSN.",
                    )
                )
            elif admin_meta["uses_staging_pw"] or admin_ssl not in _REQUIRED_PG_SSLMODES:
                checks.append(
                    ProductionCheck(
                        "postgres_role_separation",
                        False,
                        "AI_EARN_POSTGRES_ADMIN_DSN must use non-default credentials and TLS sslmode.",
                    )
                )
            else:
                checks.append(
                    ProductionCheck(
                        "postgres_role_separation",
                        True,
                        "Distinct least-privilege runtime role and TLS admin migration DSN verified.",
                    )
                )
        else:
            checks.append(
                ProductionCheck(
                    "postgres_role_separation",
                    True,
                    "Runtime PostgreSQL DSN uses non-superuser app role.",
                )
            )

    # 3. Private S3 bucket, SSE/KMS encryption & TLS endpoint
    artifact_backend = environ.get("AI_EARN_ARTIFACT_BACKEND", "local").strip()
    bucket = environ.get("AI_EARN_S3_BUCKET", "").strip()
    s3_endpoint = environ.get("AI_EARN_S3_ENDPOINT_URL", "").strip()
    s3_sse = environ.get("AI_EARN_S3_SSE", "AES256").strip()
    kms_key_id = environ.get("AI_EARN_S3_KMS_KEY_ID", "").strip()

    s3_provisioned = artifact_backend == "s3" and bool(bucket)
    if artifact_backend != "s3":
        checks.append(
            ProductionCheck(
                "artifact_backend",
                False,
                "Cloud production requires AI_EARN_ARTIFACT_BACKEND=s3; local disk artifact storage is disallowed.",
            )
        )
    elif not _valid_s3_bucket_name(bucket) or bucket == "ai-earn-staging":
        checks.append(
            ProductionCheck(
                "artifact_backend",
                False,
                "AI_EARN_S3_BUCKET must be a valid non-staging private bucket name.",
            )
        )
    else:
        checks.append(ProductionCheck("artifact_backend", True, "Private S3 artifact bucket validated."))

    s3_endpoint_ok = (not s3_endpoint) or s3_endpoint.lower().startswith("https://")
    s3_sse_ok = s3_sse in _ALLOWED_CLOUD_SSE
    kms_ok = (s3_sse != "aws:kms") or (not kms_key_id) or (len(kms_key_id) >= 8 and not any(c.isspace() for c in kms_key_id))
    aws_key = environ.get("AWS_ACCESS_KEY_ID", "")
    aws_secret = environ.get("AWS_SECRET_ACCESS_KEY", "")
    s3_creds_ok = not any(s in f"{aws_key}:{aws_secret}" for s in _STAGING_FORBIDDEN_SNIPPETS)
    if not s3_endpoint_ok:
        checks.append(
            ProductionCheck(
                "s3_encryption_and_tls",
                False,
                "AI_EARN_S3_ENDPOINT_URL must use https:// in production.",
            )
        )
    elif not s3_sse_ok or not kms_ok:
        checks.append(
            ProductionCheck(
                "s3_encryption_and_tls",
                False,
                "Production S3 requires AI_EARN_S3_SSE=AES256 or aws:kms (with valid AI_EARN_S3_KMS_KEY_ID if provided).",
            )
        )
    elif not s3_creds_ok:
        checks.append(
            ProductionCheck(
                "s3_encryption_and_tls",
                False,
                "Staging MinIO/S3 credentials are not permitted in production.",
            )
        )
    else:
        checks.append(
            ProductionCheck(
                "s3_encryption_and_tls",
                True,
                f"Private S3 TLS transport and server-side encryption ({s3_sse}) validated.",
            )
        )

    # 4. Cloud HTTP Host/Origin/Cookie TLS security
    try:
        from .cloud_api.security import CloudSecurityError, load_cloud_security_config

        sec_cfg = load_cloud_security_config(environ)
        hosts_provisioned = bool(sec_cfg.allowed_hosts)
        checks.append(
            ProductionCheck(
                "cloud_http_tls_security",
                True,
                "Strict Host allowlist, HTTPS-only Origins, and __Host- session cookies validated.",
            )
        )
    except CloudSecurityError as exc:
        hosts_provisioned = False
        checks.append(ProductionCheck("cloud_http_tls_security", False, str(exc)))

    # 4b. Production API onboarding and ops-auth boundaries
    if include_api_controls:
        try:
            from .cloud_api.security import CloudSecurityError, load_pilot_access_config

            pilot_cfg = load_pilot_access_config(environ)
            if pilot_cfg.mode == "off":
                raise CloudSecurityError(
                    "AI_EARN_PILOT_MODE=off is not permitted in production; use invite_only or closed."
                )
            if pilot_cfg.mode == "invite_only" and pilot_cfg.max_users is None:
                raise CloudSecurityError(
                    "AI_EARN_PILOT_MAX_USERS is required when production registration is invite_only."
                )
            checks.append(
                ProductionCheck(
                    "cloud_pilot_policy",
                    True,
                    f"Bounded production onboarding policy '{pilot_cfg.mode}' validated.",
                )
            )
        except CloudSecurityError as exc:
            checks.append(ProductionCheck("cloud_pilot_policy", False, str(exc)))

        ops_token = environ.get("AI_EARN_OPS_TOKEN", "").strip()
        ops_token_ok = bool(ops_token) and 32 <= len(ops_token) <= 128
        if ops_token_ok and any(snippet in ops_token for snippet in _STAGING_FORBIDDEN_SNIPPETS):
            ops_token_ok = False
        if ops_token_ok:
            try:
                validate_secret("AI_EARN_OPS_TOKEN", ops_token)
            except ValueError:
                ops_token_ok = False
        ops_detail = (
            "Dedicated production ops bearer token validated."
            if ops_token_ok
            else "AI_EARN_OPS_TOKEN is required in production and must satisfy the 32..128 character secret policy."
        )
        checks.append(ProductionCheck("ops_auth", ops_token_ok, ops_detail))

    # 5. Secrets hygiene, logging & proxy binding
    level = environ.get("AI_EARN_LOG_LEVEL", "INFO").strip()
    bind = environ.get("AI_EARN_BIND", "127.0.0.1").strip()
    dotenv_present = Path(".env").exists() or Path("dashboard/.env").exists()
    secret_issues: list[str] = []
    if dotenv_present:
        secret_issues.append(".env file present on disk")
    if level == "DEBUG":
        secret_issues.append("AI_EARN_LOG_LEVEL=DEBUG disallowed")
    if bind == "0.0.0.0":
        secret_issues.append("AI_EARN_BIND=0.0.0.0 disallowed")
    for var_name in ("AI_EARN_WEBHOOK_SECRET", "AI_EARN_BACKUP_KEY", "AI_EARN_OPS_TOKEN"):
        val = environ.get(var_name, "").strip()
        if val:
            if any(s in val for s in _STAGING_FORBIDDEN_SNIPPETS):
                secret_issues.append(f"{var_name} uses staging default")
            else:
                try:
                    validate_secret(var_name, val)
                except ValueError:
                    secret_issues.append(f"{var_name} fails length/character policy")
    alert_webhook_url = environ.get("AI_EARN_ALERT_WEBHOOK_URL", "").strip()
    if alert_webhook_url:
        from .observability import validate_alert_webhook_url

        try:
            validate_alert_webhook_url(alert_webhook_url, allow_insecure_http_for_test=False)
        except ValueError as exc:
            secret_issues.append(f"AI_EARN_ALERT_WEBHOOK_URL invalid ({exc})")
    if secret_issues:
        checks.append(
            ProductionCheck("secrets_hygiene", False, "; ".join(secret_issues) + ".")
        )
    else:
        checks.append(
            ProductionCheck(
                "secrets_hygiene",
                True,
                "Process-env-only secrets, non-DEBUG logging, and secret hygiene validated.",
            )
        )

    # 6. Live payments remain blocked until M11
    live_flag = environ.get("AI_EARN_LIVE_PAYMENTS_ENABLED", "").strip().lower() in {"1", "true", "yes"}
    live_provider_blocked = False
    try:
        from .payment_providers import ProviderConfig, ProviderError

        try:
            ProviderConfig(provider="razorpay", mode="live", webhook_secret=b"x" * 32)
        except ProviderError:
            live_provider_blocked = True
    except Exception:
        live_provider_blocked = False

    if live_flag or not live_provider_blocked:
        checks.append(
            ProductionCheck(
                "live_payments_blocked",
                False,
                "Live payments cannot be enabled before M11 sign-off.",
            )
        )
    else:
        checks.append(
            ProductionCheck(
                "live_payments_blocked",
                True,
                "Live payments remain blocked in code (live_blocked: true) pending M11 sign-off.",
            )
        )

    # 7. Truthful infrastructure provisioning check (never claim unprovisioned infra is live)
    infra_provisioned = pg_provisioned and s3_provisioned and hosts_provisioned
    checks.append(
        ProductionCheck(
            "infra_provisioned",
            infra_provisioned,
            (
                "External managed PostgreSQL, private S3 bucket, and production HTTPS hosts are configured."
                if infra_provisioned
                else "Production cloud infrastructure is not yet provisioned in this environment."
            ),
        )
    )

    return checks


def cloud_production_summary(
    environ: Mapping[str, str] | None = None,
    *,
    include_api_controls: bool = True,
) -> dict[str, Any]:
    """Return a redacted Cloud Production deployment validation summary."""
    env = dict(os.environ) if environ is None else environ
    checks = validate_cloud_production(env, include_api_controls=include_api_controls)
    by_id = {c.id: c for c in checks}
    return {
        "ok": all(c.passed for c in checks),
        "infra_provisioned": bool(by_id.get("infra_provisioned") and by_id["infra_provisioned"].passed),
        "live_blocked": True,
        "checks": [{"id": c.id, "passed": c.passed, "detail": c.detail} for c in checks],
    }
