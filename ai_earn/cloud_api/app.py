"""FastAPI Cloud API modular monolith preserving all Phase 4 web security invariants."""

from contextlib import asynccontextmanager
import hmac
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import time
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, Mapping

from ..agent.agent_hub import (
    LocalAgentApprovalError,
    LocalAgentAuthError,
    LocalAgentConflictError,
    LocalAgentError,
    LocalAgentHub,
)
from ..ai_api import AIWorkspaceAPI
from ..development_engine import DevelopmentEngine
from ..development_engine.runtime import configured_engine
from ..auth import AccessDenied, AuthError, RateLimitError, RegistrationCapacityError
from ..dashboard_metrics import DashboardMetrics
from ..json_utils import to_json_safe
from ..observability import ObservabilityCollector
from ..pilot_telemetry import collect_pilot_telemetry
from ..storage.artifact_store import ArtifactStore
from ..storage.backend import schema_version
from ..structured_logging import sanitize_route_label
from ..worker.cloud_worker import CloudWorker, CloudWorkerError
from ..workspace_api import WorkspaceAPI
from .security import (
    CSRF_COOKIE,
    MAX_BODY,
    MAX_SPECIFICATION_BODY,
    MAX_IMPORT_BODY,
    MAX_DEVELOPMENT_BODY,
    SECURITY_HEADERS,
    SESSION_MAX_AGE,
    CloudSecurityConfig,
    CloudSecurityError,
    PilotAccessConfig,
    SlidingWindowRateLimiter,
    load_cloud_security_config,
    load_pilot_access_config,
)

if TYPE_CHECKING:
    from typing import Any as FastAPIRequest
else:
    try:
        from fastapi import Request as FastAPIRequest
    except ImportError:
        FastAPIRequest = Any


class CloudAPIUnavailable(RuntimeError):
    """Raised when optional FastAPI dependencies are not installed."""


def _import_fastapi() -> tuple[Any, Any, Any, Any]:
    try:
        fastapi = __import__("fastapi")
        responses = __import__("fastapi.responses", fromlist=["JSONResponse", "Response"])
        return fastapi.FastAPI, fastapi.Request, responses.JSONResponse, responses.Response
    except ImportError as exc:
        raise CloudAPIUnavailable(
            "FastAPI is not installed; install requirements-cloud.txt to run the Cloud API."
        ) from exc


_STATIC_ALLOWLIST: dict[str, str] = {
    "/": "index.html",
    "/index.html": "index.html",
    "/app.html": "app.html",
    "/connected.html": "connected.html",
    "/app.js": "app.js",
    "/app.css": "app.css",
    "/product-specifications.js": "product-specifications.js",
    "/qa_preview_runtime.js": "qa_preview_runtime.js",
    "/qa_preview.css": "qa_preview.css",
    "/snapshot.js": "snapshot.js",
}


_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,48}$")


def create_cloud_app(
    auth_service: Any,
    state_storage: Any,
    *,
    artifact_store: ArtifactStore | None = None,
    generation_provider: object | None = None,
    worker: CloudWorker | None = None,
    agent_hub: LocalAgentHub | None = None,
    security_config: CloudSecurityConfig | None = None,
    pilot_config: PilotAccessConfig | None = None,
    observability: ObservabilityCollector | None = None,
    environ: Mapping[str, str] | None = None,
    static_dir: Path | None = None,
    on_shutdown: Callable[[], None] | None = None,
    development_engine: DevelopmentEngine | None = None,
) -> Any:
    """Construct the hardened FastAPI Cloud API wrapping Auth, Workspace, AI, Worker, and LocalAgent."""
    FastAPI, req_cls, JSONResponse, Response = _import_fastapi()
    if globals().get("FastAPIRequest") is Any:
        globals()["FastAPIRequest"] = req_cls
    env = os.environ if environ is None else environ
    sec = security_config if security_config is not None else load_cloud_security_config(env)
    pilot_cfg = pilot_config if pilot_config is not None else load_pilot_access_config(env)
    if str(env.get("AI_EARN_ENV", "")).strip() == "production":
        if pilot_cfg.mode == "off":
            raise CloudSecurityError(
                "AI_EARN_PILOT_MODE=off is not permitted in production; use invite_only or closed."
            )
        if pilot_cfg.mode == "invite_only" and pilot_cfg.max_users is None:
            raise CloudSecurityError(
                "AI_EARN_PILOT_MAX_USERS is required when production registration is invite_only."
            )
    obs = observability if observability is not None else ObservabilityCollector()
    cookie_name = sec.session_cookie_name
    default_dash = Path(__file__).resolve().parent.parent.parent / "dashboard"
    dash_root = static_dir.resolve() if static_dir is not None else (default_dash.resolve() if default_dash.is_dir() else None)

    if generation_provider is None:
        from ..generation.provider_factory import generation_provider_from_env

        generation_provider = generation_provider_from_env()
    workspace_api = WorkspaceAPI(
        auth_service,
        state_storage,
        artifact_store=artifact_store,
        generation_provider=generation_provider,
    )
    dev_engine = development_engine if development_engine is not None else configured_engine(env)
    ai_api = AIWorkspaceAPI(
        auth_service,
        state_storage,
        product_specifications=workspace_api.product_specifications,
        development_engine=dev_engine,
    )
    metrics = DashboardMetrics(auth_service, state_storage)
    cloud_worker = worker if worker is not None else CloudWorker(
        state_storage,
        artifact_store=artifact_store,
        generation_provider=generation_provider,
    )
    if worker is not None and getattr(worker, "_generation_provider", None) is None:
        worker._generation_provider = generation_provider
    local_agent_hub = agent_hub if agent_hub is not None else LocalAgentHub(state_storage)

    @asynccontextmanager
    async def _lifespan(_app: Any) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if dev_engine is not None:
                dev_engine.close()
            if on_shutdown is not None:
                on_shutdown()

    app = FastAPI(title="Ai-earn Cloud API", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
    app.state.observability = obs
    app.state.worker = cloud_worker
    auth_limiter = SlidingWindowRateLimiter(max_requests=20, window_seconds=60.0)
    agent_pair_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60.0)

    async def _observability_middleware(request: Any, call_next: Any) -> Any:
        raw_req_id = str(request.headers.get("x-request-id", "") or "").strip()
        req_id = raw_req_id if _REQUEST_ID_RE.fullmatch(raw_req_id) else secrets.token_hex(8)
        t0 = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = int(getattr(response, "status_code", 200))
            response.headers["X-Request-Id"] = req_id
            return response
        except Exception as exc:
            status_code = 500
            obs._log().error(
                "internal_error",
                message="Unhandled Cloud API exception",
                request_id=req_id,
                fields={
                    "method": str(getattr(request, "method", "GET")),
                    "route": sanitize_route_label(str(getattr(getattr(request, "url", None), "path", "/"))),
                    "error_type": type(exc).__name__,
                },
            )
            resp = _error(500, "internal_error", "An internal server error occurred.")
            resp.headers["X-Request-Id"] = req_id
            return resp
        finally:
            dur_ms = (time.perf_counter() - t0) * 1000.0
            obs.record_http_request(
                str(getattr(request, "method", "GET")),
                str(getattr(getattr(request, "url", None), "path", "/")),
                status_code,
                dur_ms,
                request_id=req_id,
                log=True,
            )

    app.middleware("http")(_observability_middleware)

    def _apply_security_headers(resp: Any) -> Any:
        for header, value in SECURITY_HEADERS.items():
            resp.headers[header] = value
        return resp

    def _json_response(status: int, content: Any) -> Any:
        resp = JSONResponse(status_code=status, content=to_json_safe(content))
        return _apply_security_headers(resp)

    def _error(status: int, code: str, message: str) -> Any:
        return _json_response(
            status,
            {"ok": False, "data": None, "error": {"code": code, "message": message}},
        )

    def _rate_limited_error(retry_after: int = 60) -> Any:
        resp = _error(429, "rate_limited", "Too many attempts. Try again later.")
        resp.headers["Retry-After"] = str(max(1, int(retry_after)))
        return resp

    async def _unhandled_exception_handler(request: Any, exc: Exception) -> Any:
        raw_req_id = str(request.headers.get("x-request-id", "") or "").strip()
        req_id = raw_req_id if _REQUEST_ID_RE.fullmatch(raw_req_id) else secrets.token_hex(8)
        obs._log().error(
            "internal_error",
            message="Unhandled Cloud API exception",
            request_id=req_id,
            fields={
                "method": str(getattr(request, "method", "GET")),
                "route": sanitize_route_label(str(getattr(getattr(request, "url", None), "path", "/"))),
                "error_type": type(exc).__name__,
            },
        )
        resp = _error(500, "internal_error", "An internal server error occurred.")
        resp.headers["X-Request-Id"] = req_id
        return resp

    app.add_exception_handler(Exception, _unhandled_exception_handler)

    def _ok(data: Any, *, status: int = 200) -> Any:
        return _json_response(status, {"ok": True, "data": data, "error": None})

    def _set_session_cookie(resp: Any, token: str) -> None:
        resp.set_cookie(
            key=cookie_name,
            value=token,
            max_age=SESSION_MAX_AGE,
            path="/",
            secure=sec.require_https_cookies,
            httponly=True,
            samesite="strict",
        )

    def _clear_session_cookie(resp: Any) -> None:
        resp.set_cookie(
            key=cookie_name,
            value="",
            max_age=0,
            path="/",
            secure=sec.require_https_cookies,
            httponly=True,
            samesite="strict",
        )

    def _session_token(request: Any) -> str:
        return str(request.cookies.get(cookie_name, "") or "")

    trust_proxy_tls = env.get("AI_EARN_TRUST_PROXY_TLS", "").strip() == "1"

    def _client_rate_limit_key(request: Any) -> str:
        if trust_proxy_tls:
            real_ip = str(request.headers.get("x-real-ip", "") or "").strip()
            if real_ip and len(real_ip) <= 64 and not any(c.isspace() for c in real_ip):
                return real_ip
            xff = str(request.headers.get("x-forwarded-for", "") or "").strip()
            if xff:
                last_hop = xff.split(",")[-1].strip()
                if last_hop and len(last_hop) <= 64 and not any(c.isspace() for c in last_hop):
                    return last_hop
        client = getattr(request, "client", None)
        host_ip = str(getattr(client, "host", "") or "").strip()
        return host_ip or "unknown"

    def _check_api_guards(request: Any, *, mutating: bool) -> Any:
        route = sanitize_route_label(str(getattr(getattr(request, "url", None), "path", "/")))
        host = str(request.headers.get("host", ""))
        if not sec.host_allowed(host):
            obs._log().warning(
                "auth_failure",
                message="Request rejected by Host allowlist",
                fields={"route": route, "reason": "host_rejected"},
            )
            return _error(403, "host_rejected", "Host is not in allowlist.")
        if trust_proxy_tls:
            fwd_proto = str(request.headers.get("x-forwarded-proto", "")).strip().lower()
            scheme = str(getattr(request.url, "scheme", "")).strip().lower()
            if fwd_proto != "https" and scheme != "https":
                obs._log().warning(
                    "auth_failure",
                    message="Request rejected due to missing HTTPS transport",
                    fields={"route": route, "reason": "tls_required"},
                )
                return _error(403, "tls_required", "HTTPS transport is required.")
        if mutating:
            origin = str(request.headers.get("origin", ""))
            if not sec.origin_allowed(origin):
                obs._log().warning(
                    "auth_failure",
                    message="Mutating request rejected by Origin allowlist",
                    fields={"route": route, "reason": "origin_rejected", "origin_present": bool(origin)},
                )
                return _error(403, "origin_rejected", "Cross-origin requests are not allowed.")
            csrf_cookie = str(request.cookies.get(CSRF_COOKIE, "") or "")
            csrf_header = str(request.headers.get("x-csrf-token", "") or "")
            if not sec.csrf_valid(csrf_cookie, csrf_header):
                obs._log().warning(
                    "auth_failure",
                    message="Mutating request rejected by CSRF validation",
                    fields={"route": route, "reason": "csrf_rejected"},
                )
                return _error(403, "csrf_rejected", "Refresh the page and try again.")
        return None

    async def _read_json_body(request: Any, *, max_bytes: int = MAX_BODY) -> tuple[Any, Any]:
        raw_cl = request.headers.get("content-length")
        if raw_cl is not None:
            if not str(raw_cl).isdigit() or int(raw_cl) > max_bytes:
                return None, _error(413, "payload_too_large", "Request body exceeds maximum allowed size.")
        raw = await request.body()
        if len(raw) > max_bytes:
            return None, _error(413, "payload_too_large", "Request body exceeds maximum allowed size.")
        if not raw:
            return None, _error(400, "invalid_request", "A valid JSON object is required.")
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None, _error(400, "invalid_request", "A valid JSON object is required.")
        if not isinstance(parsed, dict):
            return None, _error(400, "invalid_request", "A valid JSON object is required.")
        return parsed, None

    async def healthz() -> Any:
        return _ok({"status": "alive", "service": "ai-earn-cloud-api"})

    async def readyz() -> Any:
        try:
            health = obs.collect_db_and_storage_health(state_storage, artifact_store=artifact_store)
            if not health["db_ok"]:
                return _error(503, "not_ready", "Database schema is not ready.")
            auth_storage = getattr(auth_service, "storage", None)
            auth_tx = getattr(auth_storage, "transaction", None)
            if callable(auth_tx):
                with auth_tx() as aconn:
                    auth_ver = schema_version(aconn)
                    if auth_ver < 1:
                        return _error(503, "not_ready", "Auth schema is not ready.")
            if health["storage_configured"] and not health["storage_ok"]:
                return _error(503, "not_ready", "Artifact storage is unreachable.")
            return _ok(
                {
                    "status": "ready",
                    "schema_version": health["schema_version"],
                    "db_latency_ms": health["db_latency_ms"],
                    "storage_ok": health["storage_ok"],
                    "storage_latency_ms": health["storage_latency_ms"],
                }
            )
        except Exception:
            return _error(503, "not_ready", "Database connectivity check failed.")

    def _authorize_ops(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        ops_secret = str(env.get("AI_EARN_OPS_TOKEN", "") or "").strip()
        if ops_secret:
            auth_header = str(request.headers.get("authorization", "") or "").strip()
            if len(ops_secret) >= 32 and auth_header.lower().startswith("bearer "):
                presented = auth_header[7:].strip()
                if hmac.compare_digest(presented.encode("utf-8"), ops_secret.encode("utf-8")):
                    return None
            return _error(401, "authentication_required", "Present a valid ops token.")
        if str(env.get("AI_EARN_ENV", "")).strip() == "production":
            return _error(503, "ops_auth_unavailable", "Operations access is not configured.")
        try:
            auth_service.profile(_session_token(request))
            return None
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in or present a valid ops token.")

    async def get_ops_metrics(request: FastAPIRequest) -> Any:
        denied = _authorize_ops(request)
        if denied is not None:
            return denied
        snap = obs.snapshot(
            state_storage,
            queue_storage=getattr(cloud_worker, "_worker_store", None),
            artifact_store=artifact_store,
        )
        return _ok(snap)

    async def get_ops_metrics_prom(request: FastAPIRequest) -> Any:
        denied = _authorize_ops(request)
        if denied is not None:
            return denied
        snap = obs.snapshot(
            state_storage,
            queue_storage=getattr(cloud_worker, "_worker_store", None),
            artifact_store=artifact_store,
        )
        resp = Response(
            content=obs.to_prometheus_text(snap),
            status_code=200,
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )
        return _apply_security_headers(resp)

    async def get_ops_alerts(request: FastAPIRequest) -> Any:
        denied = _authorize_ops(request)
        if denied is not None:
            return denied
        snap = obs.snapshot(
            state_storage,
            queue_storage=getattr(cloud_worker, "_worker_store", None),
            artifact_store=artifact_store,
            log_alerts=True,
        )
        return _ok({"alerts": snap["alerts"], "summary": snap["alert_summary"], "timestamp": snap["timestamp"]})

    async def get_ops_pilot(request: FastAPIRequest) -> Any:
        denied = _authorize_ops(request)
        if denied is not None:
            return denied
        raw_days = str(request.query_params.get("window_days", "7") or "7").strip()
        if not raw_days.isdigit():
            return _error(400, "invalid_request", "window_days must be a positive integer.")
        window_days = max(1, min(90, int(raw_days)))
        report = collect_pilot_telemetry(
            getattr(auth_service, "storage", None),
            state_storage,
            queue_storage=getattr(cloud_worker, "_worker_store", None),
            pilot_config=pilot_cfg,
            observability=obs,
            window_days=window_days,
        )
        return _ok(report)

    async def get_pilot_policy(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        return _ok(
            {
                "mode": pilot_cfg.mode,
                "invite_required": pilot_cfg.invite_required,
                "registration_open": pilot_cfg.registration_open,
                "max_users_configured": pilot_cfg.max_users is not None,
                "live_payments_blocked": True,
            }
        )

    async def serve_static(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        filename = _STATIC_ALLOWLIST.get(request.url.path)
        if filename is None or dash_root is None:
            return _error(404, "not_found", "Resource not found.")
        target = (dash_root / filename).resolve()
        try:
            target.relative_to(dash_root)
        except ValueError:
            return _error(404, "not_found", "Resource not found.")
        if not target.is_file():
            return _error(404, "not_found", "Resource not found.")
        content_type, _ = mimetypes.guess_type(target.name)
        media_type = content_type or "application/octet-stream"
        if media_type.startswith("text/") or media_type in {"application/javascript", "text/javascript"}:
            media_type = f"{media_type}; charset=utf-8"
        resp = Response(content=target.read_bytes(), status_code=200, media_type=media_type)
        return _apply_security_headers(resp)

    async def get_csrf(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        token = secrets.token_urlsafe(32)
        resp = _ok({"csrf_token": token})
        resp.set_cookie(
            key=CSRF_COOKIE,
            value=token,
            path="/",
            secure=sec.require_https_cookies,
            httponly=False,
            samesite="strict",
        )
        return resp

    async def get_me(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        try:
            profile = auth_service.profile(_session_token(request))
            return _ok({"account": profile})
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")

    async def get_metrics(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        token = _session_token(request)
        try:
            auth_service.profile(token)
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        try:
            data = metrics.get(token)
            return _ok(
                {
                    "format": "ai-earn-dashboard-snapshot",
                    "version": 1,
                    "exported_at": data.get("generated_at"),
                    "metrics": data,
                }
            )
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        except Exception as exc:
            obs._log().error(
                "internal_error",
                message="Dashboard metrics retrieval failed",
                fields={
                    "route": "/api/v1/dashboard/metrics",
                    "error_type": type(exc).__name__,
                },
            )
            return _error(503, "metrics_unavailable", "Dashboard metrics are temporarily unavailable.")

    async def auth_register(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        allowed, retry_after = auth_limiter.allow(f"register:{_client_rate_limit_key(request)}")
        if not allowed:
            return _rate_limited_error(retry_after)
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        if (
            not set(payload).issubset({"username", "password", "display_name", "invite_code"})
            or "username" not in payload
            or "password" not in payload
        ):
            return _error(400, "invalid_request", "Username and password are required.")
        if pilot_cfg.mode == "closed":
            return _error(403, "registration_closed", "New registrations are closed for this pilot.")
        if pilot_cfg.invite_required:
            invite_code = payload.get("invite_code")
            if not isinstance(invite_code, str) or not pilot_cfg.invite_code_valid(invite_code):
                obs._log().warning(
                    "auth_failure",
                    message="Pilot invite code rejected",
                    fields={"route": "/api/v1/auth/register"},
                )
                return _error(
                    403,
                    "invite_required",
                    "A valid pilot invite code is required to register.",
                )
        try:
            if pilot_cfg.max_users is not None:
                recovery_code = auth_service.register(
                    payload["username"],
                    payload["password"],
                    payload.get("display_name") or None,
                    max_accounts=pilot_cfg.max_users,
                )
            else:
                recovery_code = auth_service.register(
                    payload["username"],
                    payload["password"],
                    payload.get("display_name") or None,
                )
            token = auth_service.login(payload["username"], payload["password"])
            profile = auth_service.profile(token)
            resp = _ok({"account": profile, "recovery_code": recovery_code}, status=201)
            _set_session_cookie(resp, token)
            return resp
        except RegistrationCapacityError:
            return _error(
                403,
                "pilot_capacity_reached",
                "Pilot cohort capacity has been reached.",
            )
        except RateLimitError:
            return _rate_limited_error(60)
        except AuthError as exc:
            return _error(400, "registration_failed", str(exc))
        except Exception:
            return _error(503, "authentication_unavailable", "Registration is temporarily unavailable.")

    async def auth_login(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        allowed, retry_after = auth_limiter.allow(f"login:{_client_rate_limit_key(request)}")
        if not allowed:
            return _rate_limited_error(retry_after)
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        if set(payload) != {"username", "password"}:
            return _error(400, "invalid_request", "Username and password are required.")
        try:
            token = auth_service.login(payload["username"], payload["password"])
            profile = auth_service.profile(token)
            resp = _ok({"account": profile})
            _set_session_cookie(resp, token)
            return resp
        except RateLimitError:
            return _rate_limited_error(60)
        except AuthError:
            return _error(401, "invalid_credentials", "Invalid username or password, or sign-in temporarily limited.")
        except Exception:
            return _error(503, "authentication_unavailable", "Sign-in is temporarily unavailable.")

    async def auth_logout(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        if payload:
            return _error(400, "invalid_request", "Logout does not accept a request body.")
        token = _session_token(request)
        try:
            if token:
                auth_service.logout(token)
        except Exception:
            pass
        resp = _ok({"signed_out": True})
        _clear_session_cookie(resp)
        return resp

    async def auth_recover(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        allowed, retry_after = auth_limiter.allow(f"recover:{_client_rate_limit_key(request)}")
        if not allowed:
            return _rate_limited_error(retry_after)
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        if set(payload) != {"username", "recovery_code", "new_password"}:
            return _error(400, "invalid_request", "Username, recovery code, and new password are required.")
        try:
            new_code = auth_service.recover(
                payload["username"], payload["recovery_code"], payload["new_password"]
            )
            return _ok({"recovered": True, "recovery_code": new_code})
        except RateLimitError:
            return _rate_limited_error(60)
        except AuthError as exc:
            return _error(400, "recovery_failed", str(exc))
        except Exception:
            return _error(503, "authentication_unavailable", "Account recovery is temporarily unavailable.")

    async def auth_profile(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        token = _session_token(request)
        try:
            auth_service.profile(token)
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        if set(payload) != {"display_name"}:
            return _error(400, "invalid_request", "display_name is required.")
        try:
            auth_service.set_display_name(token, payload["display_name"], confirmed=True)
            profile = auth_service.profile(token)
            return _ok({"account": profile})
        except AuthError as exc:
            return _error(400, "invalid_request", str(exc))
        except Exception:
            return _error(503, "authentication_unavailable", "Profile update is temporarily unavailable.")

    async def worker_list_schedules(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        return _ok({"items": cloud_worker.list_schedules(owner_id)})

    async def worker_create_schedule(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        if not set(payload).issubset({"job_type", "interval_seconds", "payload"}) or "job_type" not in payload:
            return _error(400, "invalid_request", "Valid job_type is required.")
        try:
            sched_id = cloud_worker.create_schedule(
                owner_id,
                str(payload["job_type"]),
                interval_seconds=int(payload.get("interval_seconds", 300)),
                payload=payload.get("payload"),
            )
            return _ok({"schedule_id": sched_id}, status=201)
        except (CloudWorkerError, TypeError, ValueError) as exc:
            return _error(400, "invalid_request", str(exc))

    async def worker_pause_schedule(schedule_id: str, request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        try:
            sched = cloud_worker.set_schedule_paused(owner_id, schedule_id, paused=True)
            return _ok({"schedule": sched})
        except CloudWorkerError as exc:
            return _error(404, "not_found", str(exc))

    async def worker_resume_schedule(schedule_id: str, request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        try:
            sched = cloud_worker.set_schedule_paused(owner_id, schedule_id, paused=False)
            return _ok({"schedule": sched})
        except CloudWorkerError as exc:
            return _error(404, "not_found", str(exc))

    async def worker_list_jobs(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        return _ok({"items": cloud_worker.list_jobs(owner_id)})

    async def worker_enqueue_job(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        if not set(payload).issubset({"job_type", "payload", "approval_id"}) or "job_type" not in payload:
            return _error(400, "invalid_request", "Valid job_type is required.")
        try:
            job_id = cloud_worker.enqueue_job(
                owner_id,
                str(payload["job_type"]),
                payload=payload.get("payload"),
                approval_id=payload.get("approval_id"),
            )
            return _ok({"job_id": job_id}, status=201)
        except (CloudWorkerError, TypeError, ValueError) as exc:
            return _error(400, "invalid_request", str(exc))

    async def ai_dispatch(subpath: str, request: FastAPIRequest) -> Any:
        mutating = request.method != "GET"
        guard = _check_api_guards(request, mutating=mutating)
        if guard is not None:
            return guard
        token = _session_token(request)
        try:
            auth_service.profile(token)
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        payload: dict[str, Any] = {}
        if mutating:
            max_bytes = (
                MAX_DEVELOPMENT_BODY
                if request.url.path == "/api/v1/ai/development/tools"
                else MAX_BODY
            )
            parsed, err = await _read_json_body(request, max_bytes=max_bytes)
            if err is not None or parsed is None:
                return err
            payload = parsed
        status, result = ai_api.dispatch(
            request.method,
            request.url.path,
            token,
            payload,
            query=request.url.query,
            operation_key=request.headers.get("idempotency-key"),
        )
        return _json_response(status, result)

    async def workspace_factory_download(job_id: str, request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        token = _session_token(request)
        try:
            auth_service.profile(token)
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        if request.query_params.get("presign") == "1":
            status, body = workspace_api.factory_package_download_url(token, job_id)
            return _json_response(status, body)
        status, zip_or_err, filename = workspace_api.factory_package_zip(token, job_id)
        if status == 200 and isinstance(zip_or_err, bytes):
            resp = Response(
                content=zip_or_err,
                status_code=200,
                media_type="application/zip",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
            return _apply_security_headers(resp)
        return _json_response(status, zip_or_err)

    async def workspace_deployment_download(release_id: str, request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        token = _session_token(request)
        try:
            auth_service.profile(token)
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        status, export_or_err, filename = workspace_api.deployment_export_zip(token, release_id)
        if status == 200 and isinstance(export_or_err, bytes):
            resp = Response(
                content=export_or_err,
                status_code=200,
                media_type="application/zip",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
            return _apply_security_headers(resp)
        return _json_response(status, export_or_err)

    async def workspace_invoice_pdf(invoice_id: str, request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        token = _session_token(request)
        try:
            auth_service.profile(token)
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        status, payload_or_err, filename = workspace_api.invoice_pdf(token, invoice_id)
        if status == 200 and isinstance(payload_or_err, bytes):
            resp = Response(
                content=payload_or_err,
                status_code=200,
                media_type="application/pdf",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
            return _apply_security_headers(resp)
        return _json_response(status, payload_or_err)

    async def workspace_customers_csv(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        token = _session_token(request)
        try:
            auth_service.profile(token)
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        status, csv_or_err = workspace_api.customers_csv(token)
        if status == 200 and isinstance(csv_or_err, bytes):
            resp = Response(
                content=csv_or_err,
                status_code=200,
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="customers.csv"'},
            )
            return _apply_security_headers(resp)
        return _json_response(status, csv_or_err)

    async def workspace_analytics_csv(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        token = _session_token(request)
        try:
            auth_service.profile(token)
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        try:
            from_ts = int(request.query_params.get("from_ts", "0"))
            to_ts = int(request.query_params.get("to_ts", "4102444800"))
        except ValueError:
            return _error(400, "invalid_request", "Invalid timestamp filter.")
        status, csv_or_err = workspace_api.analytics_csv(token, from_ts=from_ts, to_ts=to_ts)
        if status == 200 and isinstance(csv_or_err, bytes):
            resp = Response(
                content=csv_or_err,
                status_code=200,
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": 'attachment; filename="analytics-report.csv"'},
            )
            return _apply_security_headers(resp)
        return _json_response(status, csv_or_err)

    async def workspace_dispatch(subpath: str, request: FastAPIRequest) -> Any:
        mutating = request.method in {"POST", "PATCH"}
        guard = _check_api_guards(request, mutating=mutating)
        if guard is not None:
            return guard
        token = _session_token(request)
        try:
            auth_service.profile(token)
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        payload: dict[str, Any] = {}
        if mutating:
            max_bytes = (
                MAX_SPECIFICATION_BODY
                if request.url.path.startswith("/api/v1/workspace/product-specifications")
                else MAX_IMPORT_BODY
                if request.url.path in {"/api/v1/workspace/settlement/reconcile", "/api/v1/workspace/customers/import"}
                else MAX_BODY
            )
            parsed, err = await _read_json_body(request, max_bytes=max_bytes)
            if err is not None or parsed is None:
                return err
            payload = parsed
        status, result = workspace_api.dispatch(
            request.method,
            request.url.path,
            token,
            payload,
            query=request.url.query,
            operation_key=request.headers.get("idempotency-key"),
        )
        return _json_response(status, result)

    def _agents_enabled_guard() -> Any:
        if not sec.local_agents_enabled:
            return _error(503, "local_agents_disabled", "Optional local agents are disabled by server configuration.")
        return None

    def _bearer_agent_token(request: Any) -> str:
        raw = str(request.headers.get("authorization", "") or "")
        if not raw.lower().startswith("bearer "):
            return ""
        return raw[7:].strip()

    async def agents_create_pairing(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        disabled = _agents_enabled_guard()
        if disabled is not None:
            return disabled
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        if not set(payload).issubset({"agent_name", "allowed_capabilities", "ttl_seconds"}):
            return _error(400, "invalid_request", "Unsupported fields in pairing request.")
        try:
            ttl = int(payload.get("ttl_seconds", 300))
            pairing = local_agent_hub.create_pairing_code(
                owner_id,
                agent_name=str(payload.get("agent_name", "local-workstation")),
                capabilities=payload.get("allowed_capabilities"),
                ttl_seconds=ttl,
            )
            return _ok(pairing, status=201)
        except (LocalAgentError, TypeError, ValueError) as exc:
            return _error(400, "invalid_request", str(exc))

    async def agents_list(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        disabled = _agents_enabled_guard()
        if disabled is not None:
            return disabled
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        return _ok({"items": local_agent_hub.list_agents(owner_id)})

    async def agents_revoke(agent_id: str, request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        disabled = _agents_enabled_guard()
        if disabled is not None:
            return disabled
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        try:
            revoked = local_agent_hub.revoke_agent(owner_id, agent_id)
            return _ok({"agent": revoked})
        except LocalAgentError as exc:
            return _error(404, "not_found", str(exc))

    async def agents_list_jobs(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        disabled = _agents_enabled_guard()
        if disabled is not None:
            return disabled
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        return _ok({"items": local_agent_hub.list_jobs(owner_id)})

    async def agents_enqueue_job(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        disabled = _agents_enabled_guard()
        if disabled is not None:
            return disabled
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        if (
            not set(payload).issubset({"capability", "payload", "agent_id", "approval_id", "ttl_seconds"})
            or "capability" not in payload
        ):
            return _error(400, "invalid_request", "Valid capability is required.")
        try:
            ttl = int(payload.get("ttl_seconds", 900))
            job_id = local_agent_hub.enqueue_job(
                owner_id,
                str(payload["capability"]),
                payload=payload.get("payload"),
                agent_id=payload.get("agent_id"),
                approval_id=payload.get("approval_id"),
                ttl_seconds=ttl,
            )
            return _ok({"job_id": job_id}, status=201)
        except LocalAgentApprovalError as exc:
            return _error(403, "approval_required", str(exc))
        except (LocalAgentError, TypeError, ValueError) as exc:
            return _error(400, "invalid_request", str(exc))

    async def agents_cancel_job(job_id: str, request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=True)
        if guard is not None:
            return guard
        disabled = _agents_enabled_guard()
        if disabled is not None:
            return disabled
        try:
            owner_id = str(auth_service.profile(_session_token(request))["id"])
        except (AccessDenied, AuthError):
            return _error(401, "authentication_required", "Sign in to continue.")
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        try:
            job = local_agent_hub.cancel_job(owner_id, job_id)
            return _ok({"job": job})
        except LocalAgentError as exc:
            return _error(404, "not_found", str(exc))

    async def agent_pair_exchange(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        disabled = _agents_enabled_guard()
        if disabled is not None:
            return disabled
        allowed, retry_after = agent_pair_limiter.allow(_client_rate_limit_key(request))
        if not allowed:
            return _rate_limited_error(retry_after)
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        if set(payload) != {"pairing_code"}:
            return _error(400, "invalid_request", "pairing_code is required.")
        try:
            paired = local_agent_hub.exchange_pairing_code(str(payload["pairing_code"]))
            return _ok(paired)
        except LocalAgentAuthError as exc:
            return _error(401, "pairing_invalid", str(exc))

    async def agent_poll_jobs(request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        disabled = _agents_enabled_guard()
        if disabled is not None:
            return disabled
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        try:
            job = local_agent_hub.poll_and_claim_job(_bearer_agent_token(request))
            return _ok({"job": job})
        except LocalAgentAuthError as exc:
            return _error(401, "agent_unauthorized", str(exc))

    async def agent_heartbeat_job(job_id: str, request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        disabled = _agents_enabled_guard()
        if disabled is not None:
            return disabled
        payload, err = await _read_json_body(request)
        if err is not None or payload is None:
            return err
        if "lease_id" not in payload or not set(payload).issubset({"lease_id"}):
            return _error(400, "invalid_request", "lease_id is required.")
        try:
            hb = local_agent_hub.heartbeat_job(
                _bearer_agent_token(request),
                job_id,
                str(payload["lease_id"]),
            )
            return _ok(hb)
        except LocalAgentAuthError as exc:
            return _error(401, "agent_unauthorized", str(exc))
        except LocalAgentConflictError as exc:
            return _error(409, "lease_conflict", str(exc))
        except LocalAgentError as exc:
            return _error(400, "invalid_request", str(exc))

    async def agent_complete_job(job_id: str, request: FastAPIRequest) -> Any:
        guard = _check_api_guards(request, mutating=False)
        if guard is not None:
            return guard
        disabled = _agents_enabled_guard()
        if disabled is not None:
            return disabled
        payload, err = await _read_json_body(request, max_bytes=80 * 1024)
        if err is not None or payload is None:
            return err
        if (
            "lease_id" not in payload
            or not set(payload).issubset({"lease_id", "status", "result", "error_detail"})
        ):
            return _error(400, "invalid_request", "lease_id is required.")
        try:
            done = local_agent_hub.complete_job(
                _bearer_agent_token(request),
                job_id,
                str(payload["lease_id"]),
                status=str(payload.get("status", "completed")),
                result=payload.get("result"),
                error_detail=str(payload.get("error_detail", "")),
            )
            return _ok(done)
        except LocalAgentAuthError as exc:
            return _error(401, "agent_unauthorized", str(exc))
        except LocalAgentApprovalError as exc:
            return _error(403, "approval_required", str(exc))
        except LocalAgentConflictError as exc:
            return _error(409, "lease_conflict", str(exc))
        except LocalAgentError as exc:
            return _error(400, "invalid_request", str(exc))

    app.add_api_route("/healthz", healthz, methods=["GET"])
    app.add_api_route("/readyz", readyz, methods=["GET"])
    app.add_api_route("/api/v1/csrf", get_csrf, methods=["GET"])
    app.add_api_route("/api/v1/pilot/policy", get_pilot_policy, methods=["GET"])
    app.add_api_route("/api/v1/me", get_me, methods=["GET"])
    app.add_api_route("/api/v1/dashboard/metrics", get_metrics, methods=["GET"])
    app.add_api_route("/api/v1/ops/metrics", get_ops_metrics, methods=["GET"])
    app.add_api_route("/api/v1/ops/metrics.prom", get_ops_metrics_prom, methods=["GET"])
    app.add_api_route("/api/v1/ops/alerts", get_ops_alerts, methods=["GET"])
    app.add_api_route("/api/v1/ops/pilot", get_ops_pilot, methods=["GET"])
    app.add_api_route("/api/v1/auth/register", auth_register, methods=["POST"])
    app.add_api_route("/api/v1/auth/login", auth_login, methods=["POST"])
    app.add_api_route("/api/v1/auth/logout", auth_logout, methods=["POST"])
    app.add_api_route("/api/v1/auth/recover", auth_recover, methods=["POST"])
    app.add_api_route("/api/v1/auth/profile", auth_profile, methods=["POST"])
    app.add_api_route("/api/v1/worker/schedules", worker_list_schedules, methods=["GET"])
    app.add_api_route("/api/v1/worker/schedules", worker_create_schedule, methods=["POST"])
    app.add_api_route("/api/v1/worker/schedules/{schedule_id}/pause", worker_pause_schedule, methods=["POST"])
    app.add_api_route("/api/v1/worker/schedules/{schedule_id}/resume", worker_resume_schedule, methods=["POST"])
    app.add_api_route("/api/v1/worker/jobs", worker_list_jobs, methods=["GET"])
    app.add_api_route("/api/v1/worker/jobs", worker_enqueue_job, methods=["POST"])
    app.add_api_route("/api/v1/agents/pairing-codes", agents_create_pairing, methods=["POST"])
    app.add_api_route("/api/v1/agents", agents_list, methods=["GET"])
    app.add_api_route("/api/v1/agents/{agent_id}/revoke", agents_revoke, methods=["POST"])
    app.add_api_route("/api/v1/agents/jobs", agents_list_jobs, methods=["GET"])
    app.add_api_route("/api/v1/agents/jobs", agents_enqueue_job, methods=["POST"])
    app.add_api_route("/api/v1/agents/jobs/{job_id}/cancel", agents_cancel_job, methods=["POST"])
    app.add_api_route("/api/v1/agent/pair/exchange", agent_pair_exchange, methods=["POST"])
    app.add_api_route("/api/v1/agent/jobs/poll", agent_poll_jobs, methods=["POST"])
    app.add_api_route("/api/v1/agent/jobs/{job_id}/heartbeat", agent_heartbeat_job, methods=["POST"])
    app.add_api_route("/api/v1/agent/jobs/{job_id}/complete", agent_complete_job, methods=["POST"])
    app.add_api_route("/api/v1/ai/{subpath:path}", ai_dispatch, methods=["GET", "POST"])
    app.add_api_route("/api/v1/workspace/factory/jobs/{job_id}/download", workspace_factory_download, methods=["GET"])
    app.add_api_route("/api/v1/workspace/deployments/releases/{release_id}/download", workspace_deployment_download, methods=["GET"])
    app.add_api_route("/api/v1/workspace/invoices/{invoice_id}/pdf", workspace_invoice_pdf, methods=["GET"])
    app.add_api_route("/api/v1/workspace/customers/export.csv", workspace_customers_csv, methods=["GET"])
    app.add_api_route("/api/v1/workspace/analytics/export.csv", workspace_analytics_csv, methods=["GET"])
    app.add_api_route("/api/v1/workspace/{subpath:path}", workspace_dispatch, methods=["GET", "POST", "PATCH"])
    for static_path in _STATIC_ALLOWLIST:
        app.add_api_route(static_path, serve_static, methods=["GET"])

    return app
