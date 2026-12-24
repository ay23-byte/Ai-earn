"""Authenticated facade for the existing owner-scoped AI assistant and approval queue."""
from __future__ import annotations
import secrets
import threading
from urllib.parse import parse_qs
from .ai_assistant import AIAssistant, AIProviderConfig, AssistantError, IdempotencyConflictError, ModelNotLocalError
from .ai_provider_config import AIProviderConfigError, AIProviderConfigs
from .development_engine import DevelopmentEngine
from .development_engine.models import DevelopmentEngineError, InvalidTransitionError, ProjectNotFoundError

class AIWorkspaceAPI:
    def __init__(
        self,
        auth,
        state,
        assistant=None,
        *,
        product_specifications=None,
        development_engine: DevelopmentEngine | None = None,
    ):
        self.auth, self.state = auth, state
        self._injected_assistant = assistant is not None
        self.provider_configs = None if self._injected_assistant else AIProviderConfigs(auth, state)
        self.development_engine = development_engine
        self._default_assistant = assistant or AIAssistant(auth, state, development_engine=development_engine)
        self._request = threading.local()
        if assistant is not None and development_engine is not None:
            assistant.attach_development_engine(development_engine)
        self.product_specifications = product_specifications
        if self.product_specifications is not None:
            self.product_specifications.set_draft_generator(self._generate_product_specification)

    @property
    def assistant(self) -> AIAssistant:
        """The assistant loaded for the request running on this thread.

        One API object serves every signed-in owner at once. A shared attribute
        would let one owner's request replace the provider another owner's prompt
        is about to be sent to.
        """
        return getattr(self._request, "assistant", self._default_assistant)

    @assistant.setter
    def assistant(self, value: AIAssistant) -> None:
        self._request.assistant = value

    def _generate_product_specification(self, token, prompt):
        """Generate draft JSON through the configured sandbox/local provider only."""
        if self.provider_configs is not None:
            self._load_assistant(token)
        result = self.assistant.provider.generate(prompt)
        if not isinstance(result, dict):
            return result
        value = dict(result)
        value["provider_info"] = self.assistant.provider_info()
        usage = value.get("usage")
        if isinstance(usage, dict) and self.provider_configs is not None:
            prompt_tokens = usage.get("prompt_tokens", 0)
            completion_tokens = usage.get("completion_tokens", 0)
            try:
                self.provider_configs.record_usage(
                    token,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    operation_key=secrets.token_urlsafe(24),
                )
            except Exception:
                # A draft must not fail only because advisory usage metering
                # could not be recorded; the spec remains labeled unverified.
                pass
        return value

    def _load_assistant(self, token):
        """Build the assistant for this owner's persisted provider configuration.

        A previous revision mapped anything other than ``stub``/``ollama`` to
        ``stub``:

            provider = config.get("provider", "stub")
            if provider not in {"stub", "ollama"}:
                provider = "stub"

        A workspace that had configured ``openai`` therefore silently received stub
        drafts while still reporting ``configured: true`` for ``openai``. That is a
        false attribution: the owner's setting said one thing and the output came
        from another. An unsupported provider is now an explicit error, and a
        supported one is constructed as configured.

        Live providers still require ``AI_EARN_LIVE_AI_APPROVED=1``; without it,
        ``AIProviderConfig`` raises rather than quietly downgrading, and the caller
        surfaces that as ``generation_provider_unavailable``.
        """
        if self.provider_configs is None:
            return
        config = self.provider_configs.current(token)
        if not config.get("configured"):
            self.assistant = AIAssistant(
                self.auth,
                self.state,
                provider_config=AIProviderConfig(provider="stub", mode="sandbox", model="stub-draft-v1"),
                development_engine=self.development_engine,
            )
            return
        provider = config.get("provider") or "stub"
        if provider not in {"stub", "ollama", "openai", "hosted"}:
            raise AssistantError(
                f"The configured AI provider {provider!r} is not supported. "
                "Choose stub, ollama, openai or hosted."
            )
        live = provider in {"openai", "hosted"}
        self.assistant = AIAssistant(
            self.auth,
            self.state,
            provider_config=AIProviderConfig(
                provider=provider,
                mode="live" if live else "sandbox",
                model=config.get("model") or "stub-draft-v1",
                base_url=config.get("base_url") or "",
                api_key=None if not live else self._live_key(config),
            ),
            development_engine=self.development_engine,
        )

    @staticmethod
    def _live_key(config):
        """The raw key never leaves the environment.

        ``AIProviderConfigs`` persists only a SHA-256 hash, so the live key must be
        supplied out of band. It is read from the environment at call time and never
        stored, echoed or logged.
        """
        import os

        raw = os.environ.get("AI_EARN_LIVE_AI_API_KEY", "")
        return raw.encode("utf-8") if raw else None

    def _provider_config(self, token):
        if self.provider_configs is not None:
            return self.provider_configs.current(token)
        info = self.assistant.provider_info()
        return {
            "provider": info.get("provider", "stub"),
            "model": info.get("model", ""),
            "configured": False,
            "has_api_key": False,
        }

    @staticmethod
    def _ok(data):
        return 200, {"ok": True, "data": data, "error": None}

    @staticmethod
    def _error(status, code, message):
        return status, {"ok": False, "data": None, "error": {"code": code, "message": message}}

    @staticmethod
    def _key(payload, operation_key):
        body_key = payload.get("operation_key")
        if operation_key and body_key and operation_key != body_key:
            raise ValueError("Idempotency-Key header and operation_key must match.")
        key = operation_key or body_key or secrets.token_urlsafe(24)
        if not isinstance(key, str) or not 8 <= len(key) <= 128:
            raise ValueError("A valid idempotency key is required.")
        return key

    @staticmethod
    def _only(payload, allowed):
        if set(payload) - set(allowed) - {"operation_key"}:
            raise ValueError("Request contains unsupported fields.")
        return {k: v for k, v in payload.items() if k in allowed}

    def dispatch(self, method, path, token, payload=None, query="", operation_key=None):
        parts = [p for p in path.split("/") if p]
        if len(parts) < 3 or parts[:3] != ["api", "v1", "ai"]:
            return self._error(404, "not_found", "AI route not found.")
        payload = payload or {}
        if not isinstance(payload, dict):
            return self._error(400, "invalid_request", "A JSON object is required.")
        try:
            if self.provider_configs is not None:
                self._load_assistant(token)
            if method == "GET":
                params = parse_qs(query, keep_blank_values=False)
                if parts == ["api", "v1", "ai", "status"]:
                    rows = self.assistant.queue.list(token, limit=100)
                    provider_info = self.assistant.provider_info()
                    provider_available = provider_info.get("available")
                    if provider_available is None:
                        provider_available = self.assistant.check_provider_available()
                    usage = self.provider_configs.usage_totals(token) if self.provider_configs is not None else None
                    catalog = self.assistant.tool_catalog(token)
                    return self._ok({"provider": provider_info,
                        "provider_available": provider_available,
                        "provider_config": self._provider_config(token),
                        "usage": usage,
                        "tools": catalog["tools"],
                        "tool_execution_enabled": False,
                        "business_approval_execution_enabled": False,
                        "production_payment_execution_enabled": False,
                        "generic_approval_semantics": "consent_only",
                        "authenticated_tool_execution_enabled": catalog["execution_enabled"],
                        "development_tool_execution_enabled": catalog["enabled"],
                        "development_tool_schemas": catalog["schemas"],
                        "schema_version": catalog["schema_version"],
                        "emergency_stopped": catalog["emergency_stopped"],
                        "approvals": {"count": len(rows)}})
                if parts == ["api", "v1", "ai", "development", "tools"]:
                    catalog = self.assistant.tool_catalog(token)
                    return self._ok({"enabled": catalog["enabled"], "tools": catalog["schemas"]})
                if parts == ["api", "v1", "ai", "development", "proposals"]:
                    limit = int(params.get("limit", ["20"])[0])
                    items = self.assistant.list_development_proposals(token, limit=limit)
                    return self._ok({"items": items, "count": len(items)})
                if parts == ["api", "v1", "ai", "executions"]:
                    limit = int(params.get("limit", ["20"])[0])
                    items = self.assistant.list_tool_executions(token, limit=limit)
                    return self._ok({"items": items, "count": len(items)})
                if len(parts) == 5 and parts[3] == "executions":
                    return self._ok({"execution": self.assistant.get_tool_execution(token, parts[4])})
                if len(parts) == 6 and parts[:5] == ["api", "v1", "ai", "development", "proposals"]:
                    return self._ok({"proposal": self.assistant.get_development_proposal(token, parts[5])})
                if parts == ["api", "v1", "ai", "approvals"]:
                    limit = int(params.get("limit", ["20"])[0])
                    rows = self.assistant.queue.list(token, after_id=params.get("after_id", [None])[0],
                        limit=limit, status=params.get("status", [None])[0])
                    return self._ok({"items": rows, "count": len(rows),
                        "next_cursor": rows[-1]["id"] if len(rows) == limit else None})
                if len(parts) == 5 and parts[3] == "approvals":
                    return self._ok({"item": self.assistant.queue.get(token, parts[4])})
                if len(parts) == 6 and parts[3] == "approvals" and parts[5] == "preview":
                    return self._ok({"preview": self.assistant.queue.preview(token, parts[4])})
                return self._error(404, "not_found", "AI route not found.")
            if method != "POST":
                return self._error(405, "method_not_allowed", "Method is not supported.")
            key = self._key(payload, operation_key)
            if parts == ["api", "v1", "ai", "development", "tools"]:
                if not (operation_key or payload.get("operation_key")):
                    raise ValueError("An Idempotency-Key header or operation_key is required for tool execution.")
                values = self._only(payload, {"tool_name", "args"})
                if (
                    set(values) != {"tool_name", "args"}
                    or not isinstance(values["tool_name"], str)
                    or not isinstance(values["args"], dict)
                ):
                    raise ValueError("tool_name and args object are required.")
                result = self.assistant.execute_tool(
                    token, values["tool_name"], values["args"], operation_key=key
                )
                if result.get("status") == "running":
                    return 202, {"ok": True, "data": {"execution": result}, "error": None}
                return self._ok({"execution": result})
            if parts == ["api", "v1", "ai", "previews"]:
                values = self._only(payload, {"tool_name", "args"})
                if set(values) != {"tool_name", "args"} or not isinstance(values["args"], dict):
                    raise ValueError("tool_name and args object are required.")
                preview = self.assistant.preview_tool(token, values["tool_name"], values["args"])
                return self._ok({"preview": preview})
            if len(parts) == 6 and parts[3] == "executions" and parts[5] == "cancel":
                if not (operation_key or payload.get("operation_key")):
                    raise ValueError("An Idempotency-Key header or operation_key is required for cancellation.")
                self._only(payload, set())
                result = self.assistant.cancel_tool_execution(
                    token, parts[4], operation_key=key
                )
                return self._ok({"execution": result})
            if (
                len(parts) == 7
                and parts[:5] == ["api", "v1", "ai", "development", "proposals"]
                and parts[6] == "decision"
            ):
                if not (operation_key or payload.get("operation_key")):
                    raise ValueError("An Idempotency-Key header or operation_key is required for a proposal decision.")
                values = self._only(payload, {"decision", "confirmed"})
                if set(values) != {"decision", "confirmed"} or values["confirmed"] is not True:
                    raise ValueError("A confirmed human decision is required.")
                result = self.assistant.decide_development_proposal(
                    token,
                    parts[5],
                    values["decision"],
                    confirmed=True,
                    operation_key=key,
                )
                return self._ok({"decision": values["decision"], "result": result})
            if parts == ["api", "v1", "ai", "provider"]:
                if self.provider_configs is None:
                    raise ValueError("Provider settings are unavailable for this injected assistant.")
                values = self._only(payload, {"provider", "model", "base_url"})
                provider = values.get("provider")
                model = values.get("model")
                base_url = values.get("base_url", "")
                if provider not in {"stub", "ollama"}:
                    raise ValueError("Only the built-in stub and local Ollama providers are enabled.")
                if not isinstance(model, str) or not model.strip():
                    raise ValueError("A model name is required.")
                if not isinstance(base_url, str):
                    raise ValueError("base_url must be a string.")
                if provider == "stub" and base_url:
                    raise ValueError("The built-in stub does not use a base URL.")
                config = self.provider_configs.configure(
                    token,
                    provider=provider,
                    model=model.strip(),
                    base_url=base_url.strip(),
                    operation_key=key,
                )
                self._load_assistant(token)
                info = self.assistant.provider_info()
                return self._ok({
                    "config": config,
                    "provider": info,
                    "provider_available": info.get("available", False),
                })
            if parts == ["api", "v1", "ai", "chat"]:
                values = self._only(payload, {"prompt", "external_content"})
                if not isinstance(values.get("prompt"), str) or not values["prompt"].strip():
                    raise ValueError("prompt is required.")
                response = self.assistant.chat(token, **values)
                usage = response.get("usage")
                if isinstance(usage, dict) and self.provider_configs is not None:
                    self.provider_configs.record_usage(
                        token,
                        prompt_tokens=usage.get("prompt_tokens", 0),
                        completion_tokens=usage.get("completion_tokens", 0),
                        operation_key=key,
                    )
                return self._ok({"response": response})
            if parts == ["api", "v1", "ai", "proposals"]:
                values = self._only(payload, {"tool_name", "args"})
                if set(values) != {"tool_name", "args"} or not isinstance(values["args"], dict):
                    raise ValueError("tool_name and args object are required.")
                result = self.assistant.propose_tool(token, values["tool_name"], values["args"], operation_key=key)
                return 201, {"ok": True, "data": {"proposal": result}, "error": None}
            if len(parts) == 6 and parts[3] == "approvals" and parts[5] == "decision":
                values = self._only(payload, {"decision", "confirmed"})
                if set(values) != {"decision", "confirmed"}:
                    raise ValueError("decision and confirmed are required.")
                if values["confirmed"] is not True:
                    raise ValueError("Explicit confirmation is required.")
                if values["decision"] not in {"approved", "rejected"}:
                    raise ValueError("Decision must be approved or rejected.")
                ident = self.assistant.queue.decide(token, parts[4], values["decision"],
                    confirmed=values["confirmed"], operation_key=key)
                return self._ok({"approval_id": ident, "decision": values["decision"]})
            if len(parts) == 6 and parts[3] == "approvals" and parts[5] == "revoke":
                self._only(payload, set())
                ident = self.assistant.queue.revoke(token, parts[4], operation_key=key)
                return self._ok({"approval_id": ident, "revoked": True})
            if parts == ["api", "v1", "ai", "emergency", "stop"]:
                values = self._only(payload, {"confirmed", "reason"})
                if values.get("confirmed") is not True:
                    raise ValueError("Explicit confirmation is required.")
                ident = self.assistant.queue.emergency_stop(token, confirmed=True,
                    reason=values.get("reason", ""), operation_key=key)
                return self._ok({"emergency_stop_id": ident, "stopped": True})
            if parts == ["api", "v1", "ai", "emergency", "clear"]:
                values = self._only(payload, {"confirmed"})
                if values.get("confirmed") is not True:
                    raise ValueError("Explicit confirmation is required.")
                ident = self.assistant.queue.emergency_clear(token, confirmed=True, operation_key=key)
                return self._ok({"emergency_clear_id": ident, "stopped": False})
            return self._error(404, "not_found", "AI route not found.")
        except IdempotencyConflictError as exc:
            return self._error(409, "idempotency_conflict", str(exc))
        except ModelNotLocalError as exc:
            return self._error(400, "model_not_local", str(exc))
        except (ValueError, TypeError) as exc:
            return self._error(400, "invalid_request", str(exc))
        except Exception as exc:
            name = type(exc).__name__
            if isinstance(exc, ProjectNotFoundError):
                return self._error(404, "not_found", "Development resource not found.")
            if isinstance(exc, InvalidTransitionError):
                return self._error(409, "state_conflict", str(exc))
            if isinstance(exc, DevelopmentEngineError):
                return self._error(400, "development_policy", str(exc))
            if isinstance(exc, AIProviderConfigError) or name in {"AssistantError", "ApprovalError", "ToolError", "StateStorageError"}:
                return self._error(400, "ai_policy", str(exc))
            if name == "AccessDenied":
                return self._error(404, "not_found", "Development resource not found.")
            return self._error(503, "ai_unavailable", "AI workspace operation is temporarily unavailable.")
