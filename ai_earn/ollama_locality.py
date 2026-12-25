"""Decide whether an Ollama request can only run on this machine.

A loopback address does not prove local inference: Ollama passes a cloud model's
request on to ollama.com, even before it knows whether the user is signed in. Its
API needs no login, so any program here can replace a model at any moment, and a
check that comes before the prompt can be out of date when the prompt arrives.

The rule therefore has two parts. ``local_refusal`` runs first, without user text:

1. The name must be a plain model name that does not ask for the cloud.
2. Ollama must report that its cloud features are off (``/api/status``). That
   setting is fixed for the life of the Ollama process.
3. Ollama must find the model under its ``local_only_name`` (``/api/show``), which
   also proves that this release understands the marker, and report local weights.

Then the request that carries the prompt must use the same ``local_only_name``.
Ollama applies that marker while handling the request itself, so a model replaced or
a service restarted after the checks gets the prompt refused instead of forwarded.
Releases before v0.18.0 reject the three-part name as invalid.

``answer_refusal`` stays as a last check on the answer. All of this relies on the
program at that address being a genuine Ollama.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Mapping

_SEGMENT = r"[A-Za-z0-9_][A-Za-z0-9._-]*"
# [host[:port]/][namespace/]model[:tag], the only shape Ollama itself defines.
_NAME = re.compile(rf"(?:(?:{_SEGMENT}(?::[0-9]{{1,5}})?/)?{_SEGMENT}/)?{_SEGMENT}(?::{_SEGMENT})?")

NOT_SENT = "Your text was not sent."
_UNCONFIRMED = (
    f"Could not confirm that the Ollama model runs on this computer. {NOT_SENT} Check that Ollama is "
    "running (0.18.0 or later) and that the model is installed and is not a cloud model."
)


def _is_cloud_name(model: str) -> bool:
    lowered = model.strip().lower()
    tail = lowered.rsplit("/", 1)[-1]
    tag = tail.rsplit(":", 1)[1] if ":" in tail else ""
    return tail.endswith("-cloud") or "cloud" in re.split(r"[\s._-]+", tag)


def local_only_name(model: str) -> str:
    """The name that tells Ollama to run this model here or refuse the request.

    The tag is always written out. ``model:local`` alone would be an ordinary tag to
    releases before v0.18.0; ``model:latest:local`` is an invalid name to them.
    """
    tagged = ":" in model.rsplit("/", 1)[-1]
    return f"{model if tagged else model + ':latest'}:local"


def model_name_refusal(model: object) -> str | None:
    """Refuse cloud names and anything that is not a plain Ollama model name."""
    if isinstance(model, str) and _is_cloud_name(model):
        return (
            "This is an Ollama cloud model. Ollama would send your text to ollama.com, "
            f"so it is refused here. Choose a model that runs on this computer. {NOT_SENT}"
        )
    # A tag called "local" means different models to different Ollama releases.
    ambiguous = isinstance(model, str) and model.lower().endswith(":local")
    if not isinstance(model, str) or ambiguous or len(model) > 128 or _NAME.fullmatch(model) is None:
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


def cloud_policy_refusal(status: Mapping[str, Any]) -> str | None:
    """Require ``/api/status`` to say that this Ollama process never uses its cloud."""
    cloud = status.get("cloud")
    if isinstance(cloud, Mapping) and cloud.get("disabled") is True:
        return None
    return (
        "Ollama did not confirm that its cloud features are turned off, so it could pass your text "
        f"to ollama.com. {NOT_SENT} Set OLLAMA_NO_CLOUD=1 for the Ollama service (0.18.0 or later) and restart it."
    )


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


def local_refusal(model: object, ask: Callable[[str, dict[str, Any] | None], Mapping[str, Any]]) -> str | None:
    """Run every check that comes before the prompt. ``ask`` sends one request to Ollama.

    Any failure is a refusal. After ``None``, send the prompt with ``local_only_name``.
    """
    refusal = model_name_refusal(model)
    if refusal is not None:
        return refusal
    try:
        status = ask("/api/status", None)
    except Exception:  # an unreachable or older service has not confirmed anything
        status = {}
    refusal = cloud_policy_refusal(status)
    if refusal is not None:
        return refusal
    try:
        shown = ask("/api/show", {"model": local_only_name(str(model))})
    except Exception:
        return _UNCONFIRMED
    return show_refusal(shown)
