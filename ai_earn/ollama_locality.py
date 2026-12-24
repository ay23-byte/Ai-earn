"""Decide whether an Ollama model runs on this machine.

A loopback address does not prove local inference: a signed-in Ollama service
forwards cloud models to ollama.com. Every caller that promises local inference
uses these checks, in this order:

1. ``model_name_refusal`` before any request.
2. ``show_refusal`` on the ``/api/show`` answer, which is asked with the model name
   only. It is the one place an alias of a cloud model is visible before a prompt
   is sent. Anything short of positive evidence of local weights is refused.
3. ``answer_refusal`` on the generated answer, in case the model was replaced in
   between.

Each returns ``None`` when acceptable, otherwise a message for the user.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

_SEGMENT = r"[A-Za-z0-9_][A-Za-z0-9._-]*"
# [host[:port]/][namespace/]model[:tag], the only shape Ollama itself defines.
_NAME = re.compile(rf"(?:(?:{_SEGMENT}(?::[0-9]{{1,5}})?/)?{_SEGMENT}/)?{_SEGMENT}(?::{_SEGMENT})?")

NOT_SENT = "Your text was not sent."


def _is_cloud_name(model: str) -> bool:
    lowered = model.strip().lower()
    tail = lowered.rsplit("/", 1)[-1]
    tag = tail.rsplit(":", 1)[1] if ":" in tail else ""
    return tail.endswith("-cloud") or "cloud" in re.split(r"[\s._-]+", tag)


def model_name_refusal(model: object) -> str | None:
    """Refuse cloud names and anything that is not a plain Ollama model name."""
    if isinstance(model, str) and _is_cloud_name(model):
        return (
            "This is an Ollama cloud model. Ollama would send your text to ollama.com, "
            f"so it is refused here. Choose a model that runs on this computer. {NOT_SENT}"
        )
    if not isinstance(model, str) or len(model) > 128 or _NAME.fullmatch(model) is None:
        return (
            "This is not a valid Ollama model name, so it cannot be confirmed as local. "
            f"Use the exact name shown by 'ollama list'. {NOT_SENT}"
        )
    return None


def _reports_remote(value: Mapping[str, Any]) -> bool:
    return any(value.get(key) not in (None, "") for key in ("remote_host", "remote_model"))


def listed_refusal(entry: Mapping[str, Any]) -> str | None:
    """Refuse a ``/api/tags`` entry that Ollama marks as remote."""
    if _reports_remote(entry):
        return (
            "Ollama reports that this model runs on a remote service, not on this computer, "
            f"so it is refused here. Choose a local model. {NOT_SENT}"
        )
    return None


def show_refusal(shown: Mapping[str, Any]) -> str | None:
    """Require ``/api/show`` to describe a model whose weights are on this machine."""
    refusal = listed_refusal(shown)
    if refusal is not None:
        return refusal
    details = shown.get("details")
    weights = details.get("format") if isinstance(details, Mapping) else None
    if not isinstance(weights, str) or not weights.strip():
        return (
            "Ollama did not confirm that this model runs on this computer, "
            f"so it is refused here. {NOT_SENT}"
        )
    return None


def answer_refusal(answer: Mapping[str, Any]) -> str | None:
    """Refuse an answer a remote service produced. The prompt has already left."""
    if _reports_remote(answer):
        return (
            "Ollama passed this request to a remote service, not a model on this machine. "
            "The answer was discarded, but your text had already been sent."
        )
    return None
