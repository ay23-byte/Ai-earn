"""Owner-bound disclosure and consent for configured generation providers.

The fingerprint never stores or returns credentials. For an external API key it
includes only a one-way credential digest inside the composite configuration hash,
so key rotation, endpoint, model, or policy changes cannot reuse prior consent.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from .provider_events import MAX_PROVIDER_CALLS_PER_GENERATION

DISCLOSURE_VERSION = "provider-disclosure-v1"
OUTPUT_TOKEN_CEILING = 1024


def output_token_ceiling(config: Any) -> int:
    """The per-call output ceiling actually sent to this configured provider."""
    value = getattr(config, "max_output_tokens", OUTPUT_TOKEN_CEILING)
    if type(value) is not int or value < 1:
        raise ProviderConsentError("Provider output token ceiling is invalid.")
    return value


class ProviderConsentError(ValueError):
    """Consent was absent, stale, revoked, or mismatched."""


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _safe_endpoint(config: Any, provider: str) -> tuple[str, str]:
    raw = str(getattr(config, "base_url", "") or "")
    if not raw:
        raw = "http://127.0.0.1:11434" if provider == "ollama" else "https://api.openai.com"
    try:
        parsed = urlsplit(raw)
        hostname = (parsed.hostname or "").lower()
        if not hostname or parsed.scheme.lower() not in {"http", "https"}:
            raise ValueError("missing host or unsupported scheme")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("credentials in endpoint URLs are not allowed")
        if parsed.fragment:
            raise ValueError("endpoint fragments are not allowed")
        if parsed.query:
            raise ValueError("endpoint query parameters are not supported")
        port = parsed.port
    except ValueError as exc:
        raise ProviderConsentError("Provider endpoint identity is invalid.") from exc
    host_label = hostname if port is None else f"{hostname}:{port}"
    path = parsed.path.rstrip("/")
    display = parsed.scheme.lower() + "://" + host_label + (path if path and path != "/" else "")
    # Query parameters are refused so the displayed destination fully describes the
    # accepted endpoint. The exact non-secret endpoint remains only in the opaque
    # one-way configuration fingerprint, never in consent/event readback.
    return raw, display[:256]


def provider_config_sha256(provider: object) -> str:
    config = getattr(provider, "config", None)
    if config is None:
        raise ProviderConsentError("Provider consent requires an inspectable configuration.")
    name = str(getattr(config, "provider", "") or "").lower()
    model = str(getattr(config, "model", "") or "")
    mode = "local" if name == "ollama" else "external" if name == "openai" else "unsupported"
    if mode == "unsupported" or not 1 <= len(model) <= 128:
        raise ProviderConsentError("Only configured Ollama and OpenAI-compatible providers can be consent-bound.")
    endpoint, _display = _safe_endpoint(config, name)
    credential = getattr(config, "api_key", None)
    if isinstance(credential, str):
        credential = credential.encode("utf-8")
    if credential is not None and not isinstance(credential, bytes):
        raise ProviderConsentError("Provider credential identity cannot be safely fingerprinted.")
    credential_fingerprint = _sha256(credential) if credential else None
    record = {
        "provider": name,
        "model": model,
        "mode": mode,
        "configured_mode": str(getattr(config, "mode", "")),
        "endpoint": endpoint,
        # Bind external consent to key rotation without persisting or disclosing
        # the credential. High-entropy provider keys are represented only inside
        # the opaque composite configuration digest.
        "credential_fingerprint": credential_fingerprint,
        "timeout_seconds": int(getattr(config, "timeout_seconds", 30)),
        "temperature": float(getattr(config, "temperature", 0.7)),
        "output_token_ceiling": output_token_ceiling(config),
        "prompt_char_ceiling": int(getattr(config, "max_prompt_chars", 4096)),
        "provider_call_ceiling": MAX_PROVIDER_CALLS_PER_GENERATION,
        "disclosure_version": DISCLOSURE_VERSION,
    }
    return _sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def provider_disclosure(
    provider: object,
    *,
    revision_id: str,
    revision_hash: str,
) -> dict[str, str]:
    """Build the exact safe disclosure shown before explicit generation consent."""
    config = getattr(provider, "config", None)
    name = str(getattr(config, "provider", "") or "").lower()
    model = str(getattr(config, "model", "") or "")
    mode = "local" if name == "ollama" else "external" if name == "openai" else "unsupported"
    if mode == "unsupported":
        raise ProviderConsentError("Consent disclosure is unavailable for this provider.")
    _endpoint, display = _safe_endpoint(config, name)
    configured_mode = str(getattr(config, "mode", "unspecified")) or "unspecified"
    token_ceiling = output_token_ceiling(config)
    data_scope = (
        "the approved specification, generation instructions, and bounded generated-source plus "
        "build/test failure context if an AI repair is requested"
    )
    if mode == "external":
        disclosure = (
            f"External AI disclosure: {data_scope} for revision {revision_id} ({revision_hash}) will be sent "
            f"to the configured OpenAI-compatible service at {display}, using model {model} in configured "
            f"runtime mode {configured_mode}. The provider may process or retain submitted data under its own "
            f"terms, and charges may apply. This run is limited to {MAX_PROVIDER_CALLS_PER_GENERATION} "
            f"provider calls and {token_ceiling} output tokens per call. Generated output is unverified; "
            "this does not authorize publication, deployment, payment, or customer contact."
        )
    else:
        disclosure = (
            f"Local AI disclosure: {data_scope} for revision {revision_id} ({revision_hash}) will be sent "
            f"only to the configured loopback Ollama service at {display}, using model {model} in configured "
            f"runtime mode {configured_mode}; the generation adapter refuses non-loopback Ollama endpoints. "
            f"This run is limited to {MAX_PROVIDER_CALLS_PER_GENERATION} provider calls and "
            f"{token_ceiling} output tokens per call. Generated output is unverified and does not "
            "authorize publication, deployment, payment, or customer contact."
        )
    return {
        "version": DISCLOSURE_VERSION,
        "text": disclosure,
        "sha256": _sha256(disclosure.encode("utf-8")),
        "provider_config_sha256": provider_config_sha256(provider),
        "provider": name,
        "model": model,
        "mode": mode,
        "configured_mode": str(getattr(config, "mode", "unspecified")) or "unspecified",
        "revision_id": revision_id,
        "revision_hash": revision_hash,
    }


def validate_consent_payload(payload: object, disclosure: Mapping[str, str]) -> None:
    """Require an explicit confirmation tied to the full currently displayed disclosure."""
    if not isinstance(payload, Mapping):
        raise ProviderConsentError("Explicit provider disclosure consent is required.")
    required = {
        "confirmed", "provider", "model", "mode", "revision_id", "revision_hash",
        "provider_config_sha256", "disclosure_version", "disclosure_sha256",
    }
    if set(payload) != required or payload.get("confirmed") is not True:
        raise ProviderConsentError("Explicit provider disclosure consent is incomplete.")
    expected = {
        "provider": disclosure["provider"],
        "model": disclosure["model"],
        "mode": disclosure["mode"],
        "provider_config_sha256": disclosure["provider_config_sha256"],
        "disclosure_version": disclosure["version"],
        "disclosure_sha256": disclosure["sha256"],
        "revision_id": disclosure["revision_id"],
        "revision_hash": disclosure["revision_hash"],
    }
    for key, value in expected.items():
        if not isinstance(payload.get(key), str) or not hmac.compare_digest(payload[key], value):
            raise ProviderConsentError(f"Provider consent {key} is stale or mismatched.")
    for key in ("revision_id", "revision_hash"):
        if not isinstance(payload.get(key), str) or not payload[key]:
            raise ProviderConsentError("Provider consent is not bound to an exact specification revision.")


def insert_provider_consent(
    conn: Any,
    *,
    owner_id: str,
    generation_id: str,
    revision_id: str,
    revision_hash: str,
    disclosure: Mapping[str, str],
    consented_at: int | None = None,
) -> None:
    """Persist the disclosure actually presented and the owner's explicit grant."""
    conn.execute(
        "INSERT INTO product_generation_provider_consents(" 
        "id,owner_id,generation_id,revision_id,revision_hash,provider,model,mode," 
        "provider_config_sha256,disclosure_version,disclosure_text,disclosure_sha256,consented_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            secrets.token_hex(16), owner_id, generation_id, revision_id, revision_hash,
            disclosure["provider"], disclosure["model"], disclosure["mode"],
            disclosure["provider_config_sha256"], disclosure["version"], disclosure["text"],
            disclosure["sha256"], int(time.time()) if consented_at is None else int(consented_at),
        ),
    )


def assert_active_provider_consent(
    conn: Any,
    *,
    owner_id: str,
    generation_id: str,
    revision_id: str,
    revision_hash: str,
    provider: str,
    model: str,
    mode: str,
    provider_config_sha256: str,
    lock_grant: bool = False,
) -> Any:
    query = (
        "SELECT owner_id,generation_id,revision_id,revision_hash,provider,model,mode," 
        "provider_config_sha256,disclosure_version,disclosure_text,disclosure_sha256,consented_at,revoked_at "
        "FROM product_generation_provider_consents WHERE owner_id=? AND generation_id=?"
    )
    # Per-call admission locks the grant row against concurrent revocation. The
    # durable 'started' event is committed before I/O; revocation therefore orders
    # cleanly before or after that admitted call and cannot race past the check.
    if lock_grant and callable(getattr(conn, "bind_owner", None)):
        query += " FOR UPDATE"
    row = conn.execute(query, (owner_id, generation_id)).fetchone()
    expected = (owner_id, generation_id, revision_id, revision_hash, provider, model, mode, provider_config_sha256)
    actual = tuple(str(row[key]) for key in (
        "owner_id", "generation_id", "revision_id", "revision_hash", "provider", "model", "mode", "provider_config_sha256"
    )) if row is not None else ()
    if row is None or actual != expected or row["revoked_at"] is not None:
        raise ProviderConsentError("Active provider consent is missing, revoked, or bound to different generation settings.")
    if str(row["disclosure_version"]) != DISCLOSURE_VERSION:
        raise ProviderConsentError("Provider consent disclosure version is no longer current.")
    text = str(row["disclosure_text"])
    if not hmac.compare_digest(_sha256(text.encode("utf-8")), str(row["disclosure_sha256"])):
        raise ProviderConsentError("Provider consent disclosure digest is invalid.")
    return row


def revoke_provider_consent(conn: Any, *, owner_id: str, generation_id: str, now: int | None = None) -> bool:
    result = conn.execute(
        "UPDATE product_generation_provider_consents SET revoked_at=?,revocation_code='owner_revoked' "
        "WHERE owner_id=? AND generation_id=? AND revoked_at IS NULL",
        (int(time.time()) if now is None else int(now), owner_id, generation_id),
    )
    revoked = getattr(result, "rowcount", 1) == 1
    if revoked:
        conn.execute(
            "INSERT INTO state_audit(occurred_at,actor_id,event,resource_type,resource_id) VALUES(?,?,?,?,?)",
            (
                int(time.time()) if now is None else int(now), owner_id,
                "product_generation_consent_revoked", "product_generation", generation_id,
            ),
        )
    return revoked
