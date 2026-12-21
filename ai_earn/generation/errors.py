"""The thirteen generation error types and their documented HTTP mapping (T057).

``workspace_api.dispatch`` classifies exceptions by ``type(exc).__name__``, not by
MRO. That is deliberate -- it keeps domain types out of the HTTP module -- but it
has a sharp consequence: a subclass that is not *named* in the dispatch set falls
through to the generic branch. ``GenerationPathInvalid`` extends
``GenerationValidationError``, so if only the parent were listed, a traversal
attempt would be reported as a generic 422 while a 413 ``file_too_large`` would be
reported as an outage (503). Both would be wrong, and both would be invisible in a
test that only exercised the parent.

Three types here extend ``ProductFactoryError`` because they are factory-adjacent.
The existing ``{"ProductFactoryError", "ArtifactStoreError"}`` branch maps to 400,
so they are listed by name too -- otherwise a 503 or 429 would be reported to the
owner as 400, which reads as "you sent a bad request" when the truth is "try again
later" or "you already have one".

This module holds the types and the single mapping table. The mapping is data, so
a test can iterate it and fail when a type is added without a status.
"""

from __future__ import annotations

from typing import Final

__all__ = [
    "ERROR_STATUS",
    "DiffGenerationMismatch",
    "GenerationEnqueueFailed",
    "GenerationFileTooLarge",
    "GenerationModeUnsupported",
    "generation_error_status",
    "GenerationNotCancellable",
    "GenerationNotReady",
    "GenerationPathInvalid",
    "GenerationProviderUnavailable",
    "GenerationProviderConsentRequired",
    "GenerationRevisionNotAcknowledged",
    "GenerationValidationError",
    "OperationKeyConflict",
    "PreviewLimit",
    "PreviewUnavailable",
]

# Imported lazily to avoid a cycle: validation imports product_qa, which is heavy.
from .validation import GenerationValidationError as _GenerationValidationError
from .validation import InvalidPath as _InvalidPath


class GenerationValidationError(_GenerationValidationError):
    """A generation request or its plan violates a structural rule (422)."""


class GenerationPathInvalid(_InvalidPath, GenerationValidationError):
    """A path is absolute, traversing, or otherwise not a normalised relative path.

    Extends the engine's existing ``InvalidPath`` *and* the API-facing base, so
    engine code that already raises ``InvalidPath`` is classified here without
    being rewritten, and callers can catch one type either way (422
    ``invalid_path``).
    """


class GenerationFileTooLarge(GenerationValidationError):
    """A requested file exceeds the per-file read cap (413 ``file_too_large``).

    Deliberately *not* a subclass of ``GenerationPathInvalid``: the path was fine,
    the file is simply too big to read through this route, and telling the owner
    their path was invalid would send them looking for the wrong problem.
    """


class GenerationRevisionNotAcknowledged(Exception):
    """The acknowledged revision is not the current one (409)."""


class GenerationProviderUnavailable(Exception):
    """No usable provider is configured for the requested mode (409)."""


class GenerationProviderConsentRequired(Exception):
    """Provider disclosure consent is absent, stale, or revoked (409)."""


class GenerationModeUnsupported(Exception):
    """The requested ``mode`` is not supported on this route (422)."""


class GenerationNotReady(Exception):
    """Artifacts were inspected before the generation reached ``ready`` (409)."""


class DiffGenerationMismatch(Exception):
    """Both generations were found but belong to different specifications (409)."""


class OperationKeyConflict(Exception):
    """The same ``operation_key`` was used with a different request payload (409)."""


class GenerationNotCancellable(Exception):
    """A terminal-success state that the approval rules do not allow withdrawing (409)."""


class PreviewUnavailable(Exception):
    """Execution isolation is unavailable, so the project was not served (503)."""


class PreviewLimit(Exception):
    """This owner already has a live preview (429)."""


class GenerationEnqueueFailed(Exception):
    """The durable enqueue failed inside acceptance, so nothing was committed (503)."""


def generation_error_status(exc: BaseException) -> tuple[int, str]:
    """Map one exception to ``(http_status, envelope_code)`` by exact type name.

    Raises ``KeyError`` for an unmapped type: a generation exception that reaches
    the API without a mapping is a programming error, and silently degrading it to
    ``503 workspace_unavailable`` would tell the owner the service is down when in
    fact the request was refused for a specific, fixable reason.
    """
    return ERROR_STATUS[type(exc).__name__]


#: ``code`` is the error envelope string; the status is the HTTP status.
ERROR_STATUS: Final[dict[str, tuple[int, str]]] = {
    "GenerationRevisionNotAcknowledged": (409, "generation_revision_not_acknowledged"),
    "GenerationProviderUnavailable": (409, "generation_provider_unavailable"),
    "GenerationProviderConsentRequired": (409, "provider_consent_required"),
    "GenerationModeUnsupported": (422, "generation_mode_unsupported"),
    "GenerationValidationError": (422, "generation_invalid"),
    "GenerationNotReady": (409, "generation_not_ready"),
    "GenerationPathInvalid": (422, "invalid_path"),
    "GenerationFileTooLarge": (413, "file_too_large"),
    "PreviewUnavailable": (503, "preview_unavailable"),
    "PreviewLimit": (429, "preview_limit"),
    "DiffGenerationMismatch": (409, "diff_generation_mismatch"),
    "GenerationEnqueueFailed": (503, "generation_enqueue_failed"),
    "OperationKeyConflict": (409, "operation_key_conflict"),
    "GenerationNotCancellable": (409, "generation_not_cancellable"),
}
