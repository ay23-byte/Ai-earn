"""Provider adapter: the engine's only door to an AI provider.

Design rules enforced here (spec FR-001..FR-003, constitution V):

* depend on ``ProviderBase`` and nothing narrower -- the engine never branches on
  a provider *name*, so a provider added later works without touching this file;
* ``mode`` is derived from the provider instance, never from provider output, so a
  stub cannot claim to be a live external provider;
* provider metadata is carried verbatim but ``verified`` is always false;
* every failure (unavailable, raising, malformed) surfaces as one of two typed
  errors, so a caller cannot accidentally treat garbage as a plan.

No new transport is introduced: the adapter calls ``generate`` and nothing else.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from ..ai_assistant import ProviderBase
from .plan import GenerationPlan, PlanError, parse_plan, plan_prompt

__all__ = [
    "GenerationMode",
    "ProviderAdapter",
    "ProviderUnavailable",
    "generation_mode_for",
]


class GenerationMode(str, Enum):
    """How the artifacts were produced. Persisted and surfaced, never inferred."""

    SIMULATED = "simulated"
    LOCAL = "local"
    EXTERNAL = "external"


# Mapping from the *instance's own reported provider name* to a generation mode.
# This is a lookup on identity metadata, not a behavioural branch: the code path
# after this point is identical for every provider.
_LOCAL_PROVIDERS = frozenset({"ollama"})
_SIMULATED_PROVIDERS = frozenset({"stub"})
_EXTERNAL_PROVIDERS = frozenset({"openai", "hosted", "openai-compatible"})


class ProviderUnavailable(RuntimeError):
    """The configured provider cannot produce output right now."""


def _provider_name(provider: object) -> str:
    info = getattr(provider, "info", None)
    if callable(info):
        try:
            reported = info()
        except Exception:  # pragma: no cover - a broken info() must not crash mode detection
            reported = {}
        if isinstance(reported, dict):
            name = reported.get("provider")
            if isinstance(name, str) and name.strip():
                return name.strip().lower()
    return type(provider).__name__.lower()


def generation_mode_for(provider: object) -> GenerationMode:
    """Derive the generation mode from the provider instance.

    Unknown providers are treated as ``external`` -- the cautious default, because
    an unknown provider might reach the network. A provider that claims in its own
    text to be external does not influence this: the decision is made from the
    instance, before any generation call.
    """
    name = _provider_name(provider)
    if name in _SIMULATED_PROVIDERS:
        return GenerationMode.SIMULATED
    if name in _LOCAL_PROVIDERS:
        return GenerationMode.LOCAL
    if name in _EXTERNAL_PROVIDERS:
        return GenerationMode.EXTERNAL
    return GenerationMode.EXTERNAL


@dataclass
class ProviderAdapter:
    """Thin, provider-agnostic wrapper around ``ProviderBase``."""

    provider: ProviderBase
    timeout_seconds: int = 60

    def __post_init__(self) -> None:
        if not hasattr(self.provider, "generate"):
            raise ProviderUnavailable("Configured provider does not implement generate().")

    # -- capability / metadata ------------------------------------------------

    @property
    def mode(self) -> GenerationMode:
        return generation_mode_for(self.provider)

    def is_available(self) -> bool:
        checker = getattr(self.provider, "is_available", None)
        if not callable(checker):
            return True
        try:
            return bool(checker())
        except Exception:
            return False

    def metadata(self) -> dict[str, Any]:
        """Provider identity for persistence. ``verified`` is never true here."""
        info: dict[str, Any] = {}
        reporter = getattr(self.provider, "info", None)
        if callable(reporter):
            try:
                reported = reporter()
                if isinstance(reported, dict):
                    info = reported
            except Exception:
                info = {}
        model = info.get("model")
        return {
            "provider": str(info.get("provider") or _provider_name(self.provider)),
            "model": str(model) if isinstance(model, str) and model else None,
            "mode": self.mode.value,
            # AI output is unreviewed until sandbox execution and owner review both
            # happen. There is deliberately no code path that sets this true.
            "verified": False,
        }

    # -- generation ----------------------------------------------------------

    def _call(self, prompt: str) -> str:
        if not self.is_available():
            raise ProviderUnavailable(
                "The configured AI provider is not available. Configure one, or use the stub "
                "provider for simulated output."
            )
        try:
            result = self.provider.generate(prompt)
        except ProviderUnavailable:
            raise
        except Exception as exc:
            raise ProviderUnavailable(f"The AI provider failed while generating: {type(exc).__name__}.") from exc
        if not isinstance(result, dict):
            raise ProviderUnavailable("The AI provider returned an unexpected response type.")
        output = result.get("output")
        if not isinstance(output, str) or not output.strip():
            raise ProviderUnavailable("The AI provider returned no output.")
        return output

    def draft_plan(self, requirements: str) -> GenerationPlan:
        """Ask the provider for a build plan and validate it strictly."""
        try:
            prompt = plan_prompt(requirements)
        except PlanError as exc:
            raise ProviderUnavailable(str(exc)) from exc
        return parse_plan(self._call(prompt))

    def draft_source(self, prompt: str) -> str:
        """Ask the provider for source files. Callers must parse the payload."""
        if not isinstance(prompt, str) or not prompt.strip():
            raise ProviderUnavailable("A source-generation prompt is required.")
        return self._call(prompt)
