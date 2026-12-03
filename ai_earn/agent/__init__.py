"""Optional outbound-only Local Agent package (PR #108)."""

from .agent_hub import (
    SUPPORTED_CAPABILITIES,
    LocalAgentApprovalError,
    LocalAgentAuthError,
    LocalAgentConflictError,
    LocalAgentError,
    LocalAgentHub,
    ensure_agent_schema,
)
from .local_agent import (
    LocalAgentClient,
    LocalAgentClientError,
    LocalAgentExecutor,
    is_forbidden_local_path,
    resolve_safe_local_path,
    validate_loopback_ollama_url,
    validate_server_url,
)

__all__ = [
    "LocalAgentApprovalError",
    "LocalAgentAuthError",
    "LocalAgentClient",
    "LocalAgentClientError",
    "LocalAgentConflictError",
    "LocalAgentError",
    "LocalAgentExecutor",
    "LocalAgentHub",
    "SUPPORTED_CAPABILITIES",
    "ensure_agent_schema",
    "is_forbidden_local_path",
    "resolve_safe_local_path",
    "validate_loopback_ollama_url",
    "validate_server_url",
]
