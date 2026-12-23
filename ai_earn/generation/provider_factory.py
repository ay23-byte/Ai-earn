"""Resolve the AI generation provider for a deployment from its environment.

Why this exists: ``WorkspaceAPI`` already accepts a ``generation_provider``, but
nothing ever constructed one, so every ``POST /product-specifications/{id}/generation``
answered ``409 generation_provider_unavailable``. The provider seam was complete
and unreachable. This module is the missing wiring.

Design rules, each one a response to a failure mode this project has already hit:

* **No silent default.** With nothing configured the factory returns ``None``, and
  callers keep returning ``409``. It never falls back to a stub, because a stub
  presented as a generator is the exact defect that was removed from
  ``ai_assistant``.
* **No silent downgrade.** A provider that is requested but unusable raises with
  the reason. It does not become the stub.
* **The key never comes from the database.** ``AIProviderConfigs`` persists only a
  SHA-256 hash, so the live key is read from the environment at construction and
  is never stored, echoed or logged.
* **Approval is a separate switch.** ``AI_EARN_LIVE_AI_APPROVED=1`` authorises
  outbound traffic; setting a key alone does not. Both are required for live.
* **Fail closed on a bad configuration.** A malformed port, a bad scheme or a
  missing key produces a typed error rather than a half-built provider.
"""
from __future__ import annotations

import os

from ..ai_assistant import (
    MAX_GENERATION_OUTPUT_TOKENS,
    MAX_GENERATION_PROMPT_CHARS,
    MAX_GENERATION_TIMEOUT_SECONDS,
    AIProviderConfig,
    AssistantError,
    HostedProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    ProviderBase,
    StubProvider,
    live_ai_approved,
)

__all__ = [
    "PROVIDER_ENV",
    "ProviderConfigError",
    "describe_generation_provider",
    "generation_provider_from_env",
]

#: Selects the provider for the whole process. Absent means "no provider".
PROVIDER_ENV = "AI_EARN_GENERATION_PROVIDER"
MODEL_ENV = "AI_EARN_GENERATION_MODEL"
BASE_URL_ENV = "AI_EARN_GENERATION_BASE_URL"
API_KEY_ENV = "AI_EARN_LIVE_AI_API_KEY"
#: Optional owner-selected limits. Both are shown in, and bound by, the consent
#: disclosure/fingerprint, so changing either one invalidates an earlier grant.
OUTPUT_TOKENS_ENV = "AI_EARN_GENERATION_MAX_OUTPUT_TOKENS"
TIMEOUT_ENV = "AI_EARN_GENERATION_TIMEOUT_SECONDS"
DEFAULT_OUTPUT_TOKENS = 1024
DEFAULT_TIMEOUT_SECONDS = 30

_MODELS = {
    "ollama": "llama3.1",
    "openai": "gpt-4o-mini",
    "hosted": "",
    "stub": "stub-draft-v1",
}


class ProviderConfigError(Exception):
    """The requested generation provider cannot be constructed."""


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _bounded_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    if not raw.isascii() or not raw.isdigit() or not minimum <= int(raw) <= maximum:
        raise ProviderConfigError(f"{name} must be an integer between {minimum} and {maximum}.")
    return int(raw)


def generation_provider_from_env() -> ProviderBase | None:
    """Build the configured provider, or ``None`` when none is configured.

    ``None`` is a legitimate answer: a workspace with no provider must refuse
    generation rather than invent one.
    """
    selected = _env(PROVIDER_ENV).lower()
    if not selected:
        return None

    if selected == "stub":
        # Explicitly allowed, and reported as simulated. It exists so the pipeline
        # can be exercised without a model; ``generate_source`` refuses it, so it
        # can never be mistaken for real authoring.
        return StubProvider(model=_env(MODEL_ENV) or _MODELS["stub"])

    model = _env(MODEL_ENV) or _MODELS.get(selected, "")
    base_url = _env(BASE_URL_ENV)
    max_output_tokens = _bounded_int(
        OUTPUT_TOKENS_ENV, DEFAULT_OUTPUT_TOKENS, minimum=256, maximum=MAX_GENERATION_OUTPUT_TOKENS
    )
    timeout_seconds = _bounded_int(
        TIMEOUT_ENV, DEFAULT_TIMEOUT_SECONDS, minimum=1, maximum=MAX_GENERATION_TIMEOUT_SECONDS
    )

    if selected == "ollama":
        # The local service forwards these tags to ollama.com, so consent to a
        # loopback-only destination would be false. Aliases cannot be seen here;
        # OllamaProvider also refuses an answer that reports a remote host.
        if model.lower().endswith((":cloud", "-cloud")):
            raise ProviderConfigError(
                f"{MODEL_ENV} names an Ollama cloud model, which would send the specification to ollama.com. "
                "Choose a model that runs on this machine."
            )
        try:
            return OllamaProvider(
                AIProviderConfig(
                    provider="ollama",
                    mode="sandbox",
                    model=model,
                    base_url=base_url,
                    timeout_seconds=timeout_seconds,
                    purpose="generation",
                    max_prompt_chars=MAX_GENERATION_PROMPT_CHARS,
                    max_output_tokens=max_output_tokens,
                )
            )
        except AssistantError as exc:
            raise ProviderConfigError(f"Ollama provider is misconfigured: {exc}") from exc

    if selected in {"openai", "hosted"}:
        if not live_ai_approved():
            raise ProviderConfigError(
                f"{selected} is a live provider and outbound AI calls are not approved. "
                "Set AI_EARN_LIVE_AI_APPROVED=1 to approve them."
            )
        raw_key = _env(API_KEY_ENV)
        if not raw_key:
            raise ProviderConfigError(
                f"{selected} requires an API key in {API_KEY_ENV}. "
                "The key is read from the environment and is never persisted."
            )
        try:
            config = AIProviderConfig(
                provider=selected,
                mode="live",
                model=model,
                base_url=base_url,
                api_key=raw_key.encode("utf-8"),
                timeout_seconds=timeout_seconds,
                purpose="generation",
                max_prompt_chars=MAX_GENERATION_PROMPT_CHARS,
                max_output_tokens=max_output_tokens,
            )
        except AssistantError as exc:
            raise ProviderConfigError(f"{selected} provider is misconfigured: {exc}") from exc
        if selected == "hosted":
            return HostedProvider(config)
        return OpenAICompatibleProvider(config)

    raise ProviderConfigError(
        f"Unknown generation provider {selected!r}. Choose stub, ollama, openai or hosted."
    )


def describe_generation_provider() -> dict:
    """What the process would use, for ``doctor``/status output. Never raises.

    Reports the reason a provider is unavailable rather than an empty success, so
    an operator can tell "not configured" from "configured but refused".
    """
    selected = _env(PROVIDER_ENV).lower() or None
    try:
        provider = generation_provider_from_env()
    except ProviderConfigError as exc:
        return {
            "configured": False,
            "requested": selected,
            "available": False,
            "reason": str(exc),
            "live_approved": live_ai_approved(),
        }
    if provider is None:
        return {
            "configured": False,
            "requested": None,
            "available": False,
            "reason": "No generation provider is configured; generation will answer 409.",
            "live_approved": live_ai_approved(),
        }
    info = provider.info() if hasattr(provider, "info") else {}
    available = False
    try:
        available = bool(provider.is_available())
    except Exception:  # a probe must never make the report itself fail
        available = False
    return {
        "configured": True,
        "requested": selected,
        "available": available,
        "provider": info.get("provider", selected),
        "model": info.get("model", ""),
        "live_approved": live_ai_approved(),
        "reason": "" if available else "Configured, but the provider did not respond to its probe.",
    }
