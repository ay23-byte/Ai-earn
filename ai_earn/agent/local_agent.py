"""Outbound-only Optional Local Agent workstation runner and sandboxing (PR #108)."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
from pathlib import Path
import threading
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlsplit
from urllib.request import Request

from ..connectors.safe_http import open_request
from ..ollama_locality import NOT_SENT, answer_refusal, model_name_refusal, show_refusal
from .agent_hub import LocalAgentAuthError, LocalAgentConflictError, LocalAgentError

_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF

_FORBIDDEN_SUFFIXES = (".sqlite", ".sqlite3", ".sqlite3-wal", ".sqlite3-shm", ".db", ".wal", ".shm", ".pem", ".key")
_FORBIDDEN_FILENAMES = frozenset(
    {
        "auth.sqlite3",
        "state.sqlite3",
        ".env",
        ".git",
        "id_rsa",
        "id_ed25519",
    }
)
_MAX_READ_BYTES = 32 * 1024
_MAX_LIST_ENTRIES = 200
_MAX_PROMPT_CHARS = 8192
_MAX_OLLAMA_RESPONSE_BYTES = 65_536
# Model details include the licence and template texts.
_MAX_OLLAMA_SHOW_BYTES = 2 * 1024 * 1024
_MAX_CLOUD_RESPONSE_BYTES = 262_144


class LocalAgentClientError(RuntimeError):
    """Raised on local agent transport, path sandbox, or execution error."""


def _is_reparse_or_symlink(path: Path) -> bool:
    if path.is_symlink():
        return True
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            win_dll = getattr(ctypes, "WinDLL", None)
            if win_dll is None:
                return False
            kernel32 = win_dll("kernel32", use_last_error=True)
            kernel32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
            kernel32.GetFileAttributesW.restype = wintypes.DWORD
            attrs = int(kernel32.GetFileAttributesW(str(path)))
            if attrs != _INVALID_FILE_ATTRIBUTES and (attrs & _FILE_ATTRIBUTE_REPARSE_POINT):
                return True
        except Exception:
            return True
    return False


def _default_forbidden_dirs(environ: Mapping[str, str] | None = None) -> tuple[Path, ...]:
    env = os.environ if environ is None else environ
    dirs: list[Path] = [Path.home() / ".ai_earn"]
    for key in ("AI_EARN_AUTH_DB", "AI_EARN_STATE_DB"):
        raw = env.get(key, "").strip()
        if raw:
            dirs.append(Path(raw).parent)
    resolved: list[Path] = []
    for d in dirs:
        try:
            resolved.append(d.resolve())
        except Exception:
            resolved.append(d)
    return tuple(resolved)


def is_forbidden_local_path(
    path: Path,
    *,
    forbidden_dirs: Sequence[Path] = (),
    environ: Mapping[str, str] | None = None,
) -> bool:
    """Return True for SQLite DBs, .env/key secrets, .git, or ~/.ai_earn data directories."""
    for part in path.parts:
        low = part.lower()
        if low in _FORBIDDEN_FILENAMES or low.startswith(".env"):
            return True
    name_low = path.name.lower()
    if any(name_low.endswith(suf) for suf in _FORBIDDEN_SUFFIXES) or ".sqlite3" in name_low:
        return True
    try:
        resolved = path.resolve()
    except Exception:
        return True
    all_forbidden = tuple(forbidden_dirs) + _default_forbidden_dirs(environ)
    for fdir in all_forbidden:
        try:
            resolved.relative_to(fdir)
            return True
        except ValueError:
            continue
    return False


def _validate_root_dir(root: Path, *, forbidden_dirs: Sequence[Path] = ()) -> Path:
    if _is_reparse_or_symlink(root):
        raise LocalAgentClientError("Allowlisted directory cannot be a symlink or reparse point.")
    try:
        resolved = root.resolve(strict=True)
    except OSError as exc:
        raise LocalAgentClientError("Allowlisted directory does not exist.") from exc
    if not resolved.is_dir() or _is_reparse_or_symlink(resolved):
        raise LocalAgentClientError("Allowlisted root must be a real non-symlink directory.")
    if is_forbidden_local_path(resolved, forbidden_dirs=forbidden_dirs):
        raise LocalAgentClientError("Allowlisted root cannot point to private AI-Earn DB/secret paths.")
    return resolved


def resolve_safe_local_path(
    allowed_roots: Sequence[Path],
    requested_path: str,
    *,
    forbidden_dirs: Sequence[Path] = (),
) -> Path:
    """Resolve *requested_path* strictly inside *allowed_roots*, blocking symlinks and DB files."""
    if not allowed_roots:
        raise LocalAgentClientError("No local directories are allowlisted on this agent.")
    if not isinstance(requested_path, str) or not requested_path or len(requested_path) > 1024:
        raise LocalAgentClientError("Invalid local path.")
    if "\x00" in requested_path or any(ord(c) < 32 or ord(c) == 127 for c in requested_path):
        raise LocalAgentClientError("Control characters are not allowed in local path.")

    validated_roots = [_validate_root_dir(Path(r), forbidden_dirs=forbidden_dirs) for r in allowed_roots]
    req_raw = Path(requested_path)
    if ".." in req_raw.parts:
        raise LocalAgentClientError("Path traversal ('..') is forbidden.")

    candidates: list[tuple[Path, Path]] = []
    if req_raw.is_absolute():
        for root in validated_roots:
            try:
                rel = req_raw.relative_to(root)
                candidates.append((root, rel))
            except ValueError:
                continue
    else:
        for root in validated_roots:
            candidates.append((root, req_raw))

    if not candidates:
        raise LocalAgentClientError("Requested path is outside allowlisted local directories.")

    last_err: Exception | None = None
    for root, rel in candidates:
        cur = root
        try:
            for part in rel.parts:
                if part in {"", "."}:
                    continue
                if part == "..":
                    raise LocalAgentClientError("Path traversal ('..') is forbidden.")
                cur = cur / part
                if not cur.exists() and not cur.is_symlink():
                    raise FileNotFoundError(str(cur))
                if _is_reparse_or_symlink(cur):
                    raise LocalAgentClientError("Symlinks and reparse points are forbidden inside allowlisted paths.")
            resolved = cur.resolve(strict=True)
            resolved.relative_to(root)
            if is_forbidden_local_path(resolved, forbidden_dirs=forbidden_dirs):
                raise LocalAgentClientError("Access to SQLite databases, .env, or private key files is forbidden.")
            return resolved
        except LocalAgentClientError:
            raise
        except OSError as exc:
            last_err = exc
            continue

    raise LocalAgentClientError(f"Path is inaccessible or outside allowlisted directories: {last_err}")


def validate_loopback_ollama_url(url: str) -> str:
    """Validate that Ollama URL is strictly plain HTTP loopback with no path/query/userinfo."""
    if not isinstance(url, str) or not url.strip():
        return "http://127.0.0.1:11434"
    candidate = url.strip()
    if any(ord(c) < 32 or ord(c) == 127 for c in candidate):
        raise LocalAgentClientError("Invalid characters in Ollama URL.")
    parsed = urlsplit(candidate)
    if (
        parsed.scheme != "http"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or not parsed.hostname
    ):
        raise LocalAgentClientError("Ollama endpoint must be a plain HTTP loopback URL.")
    host = parsed.hostname
    is_loopback = False
    if host.lower() == "localhost":
        is_loopback = True
    else:
        try:
            is_loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback = False
    if not is_loopback:
        raise LocalAgentClientError("Ollama endpoint must bind loopback (127.0.0.1/localhost) only.")
    port = parsed.port or 11434
    if not 1 <= port <= 65535:
        raise LocalAgentClientError("Invalid Ollama port.")
    netloc = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    return f"http://{netloc}"


def validate_server_url(server_url: str, *, allow_insecure_http: bool = False) -> str:
    """Validate outbound Cloud API URL (requires HTTPS unless local insecure mode is opted in)."""
    if not isinstance(server_url, str) or not server_url.strip():
        raise LocalAgentClientError("Cloud server URL is required.")
    candidate = server_url.strip().rstrip("/")
    parsed = urlsplit(candidate)
    if (
        not parsed.scheme
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise LocalAgentClientError("Invalid Cloud server URL.")
    scheme = parsed.scheme.lower()
    if scheme == "https":
        return candidate
    if scheme == "http" and allow_insecure_http:
        host = (parsed.hostname or "").lower()
        is_loop = host == "localhost"
        if not is_loop:
            try:
                is_loop = ipaddress.ip_address(host).is_loopback
            except ValueError:
                is_loop = False
        if not is_loop:
            raise LocalAgentClientError("Insecure HTTP is permitted only for loopback test servers.")
        return candidate
    raise LocalAgentClientError("Cloud server URL must use https:// with strict TLS.")


class LocalAgentExecutor:
    """Sandboxed executor for allowlisted local capabilities (no listening ports, no shell)."""

    def __init__(
        self,
        *,
        allowed_roots: Sequence[Path] = (),
        ollama_url: str = "http://127.0.0.1:11434",
        forbidden_dirs: Sequence[Path] = (),
        ollama_caller: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        tool_handlers: Mapping[str, Callable[[dict[str, Any], Sequence[Path]], dict[str, Any]]] | None = None,
    ) -> None:
        self._roots = tuple(Path(r) for r in allowed_roots)
        self._ollama_url = validate_loopback_ollama_url(ollama_url)
        self._forbidden_dirs = tuple(forbidden_dirs)
        self._ollama_caller = ollama_caller
        self._tool_handlers = dict(tool_handlers or {})

    def execute(
        self,
        capability: str,
        payload: dict[str, Any],
        *,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        if cancel_event is not None and cancel_event.is_set():
            raise LocalAgentClientError("Job was cancelled.")
        if capability == "approved_folder_read":
            return self._run_folder_read(payload)
        if capability == "ollama_inference":
            return self._run_ollama(payload)
        if capability == "approved_local_tool":
            return self._run_approved_tool(payload)
        raise LocalAgentClientError(f"Unsupported capability: {capability}")

    def _run_folder_read(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "read")
        rel_or_abs = str(payload.get("path") or ".")
        target = resolve_safe_local_path(
            self._roots,
            rel_or_abs,
            forbidden_dirs=self._forbidden_dirs,
        )
        if action == "list":
            if not target.is_dir():
                raise LocalAgentClientError("Target path is not a directory.")
            entries: list[dict[str, Any]] = []
            for child in sorted(target.iterdir(), key=lambda p: p.name)[:_MAX_LIST_ENTRIES]:
                if _is_reparse_or_symlink(child) or is_forbidden_local_path(
                    child, forbidden_dirs=self._forbidden_dirs
                ):
                    continue
                entries.append(
                    {
                        "name": child.name,
                        "is_dir": child.is_dir(),
                        "size": child.stat().st_size if child.is_file() else 0,
                    }
                )
            return {"action": "list", "path": target.name, "entries": entries}

        if action == "read":
            if not target.is_file():
                raise LocalAgentClientError("Target path is not a regular file.")
            raw = target.read_bytes()
            truncated = len(raw) > _MAX_READ_BYTES
            bounded = raw[:_MAX_READ_BYTES]
            content = bounded.decode("utf-8", errors="replace")
            return {
                "action": "read",
                "filename": target.name,
                "size_bytes": len(raw),
                "truncated": truncated,
                "sha256": hashlib.sha256(raw).hexdigest(),
                "content": content,
            }
        raise LocalAgentClientError("Unsupported folder read action.")

    def _run_ollama(self, payload: dict[str, Any]) -> dict[str, Any]:
        model = str(payload.get("model") or "llama3.2").strip()
        prompt = str(payload.get("prompt") or "")
        refusal = model_name_refusal(model)
        if refusal is not None:
            raise LocalAgentClientError(refusal)
        if not prompt or len(prompt) > _MAX_PROMPT_CHARS:
            raise LocalAgentClientError("Prompt must be 1..8192 characters.")
        req_body = {"model": model, "prompt": prompt, "stream": False}
        if self._ollama_caller is not None:
            resp = self._ollama_caller(self._ollama_url, req_body)
        else:
            # Ask where the model runs, by name only, before the prompt leaves.
            try:
                shown = self._post_ollama("/api/show", {"model": model}, limit=_MAX_OLLAMA_SHOW_BYTES)
            except LocalAgentClientError as exc:
                raise LocalAgentClientError(
                    f"Could not confirm that the Ollama model runs on this computer. {NOT_SENT} {exc}"
                ) from exc
            refusal = show_refusal(shown)
            if refusal is not None:
                raise LocalAgentClientError(refusal)
            resp = self._post_ollama("/api/generate", req_body, limit=_MAX_OLLAMA_RESPONSE_BYTES)
        if not isinstance(resp, dict):
            raise LocalAgentClientError("Ollama returned an invalid response object.")
        refusal = answer_refusal(resp)
        if refusal is not None:
            raise LocalAgentClientError(refusal)
        response_text = resp.get("response")
        if not isinstance(response_text, str) or not response_text.strip():
            raise LocalAgentClientError("Ollama returned no response text.")
        text = response_text[:_MAX_READ_BYTES]
        return {"model": str(resp.get("model") or model), "response": text}

    def _post_ollama(self, path: str, body: dict[str, Any], *, limit: int) -> dict[str, Any]:
        req = Request(
            f"{self._ollama_url}{path}",
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with open_request(req, timeout=30, allow_loopback=True) as http_resp:
                status = http_resp.getcode()
                raw = http_resp.read(limit + 1)
        except Exception as exc:
            raise LocalAgentClientError("Ollama request failed.") from exc
        if type(status) is not int or not 200 <= status < 300:
            raise LocalAgentClientError(f"Ollama returned HTTP {status}.")
        if len(raw) > limit:
            raise LocalAgentClientError("Ollama response exceeded the size limit.")
        try:
            resp = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LocalAgentClientError("Ollama returned invalid JSON.") from exc
        if not isinstance(resp, dict):
            raise LocalAgentClientError("Ollama returned an invalid response object.")
        return resp

    def _run_approved_tool(self, payload: dict[str, Any]) -> dict[str, Any]:
        tool = str(payload.get("tool") or "").strip()
        if not tool:
            raise LocalAgentClientError("approved_local_tool payload requires 'tool'.")
        if tool in self._tool_handlers:
            return dict(self._tool_handlers[tool](payload, self._roots))
        if tool == "file_sha256":
            path_str = str(payload.get("path") or "")
            target = resolve_safe_local_path(self._roots, path_str, forbidden_dirs=self._forbidden_dirs)
            if not target.is_file():
                raise LocalAgentClientError("file_sha256 target must be a regular file.")
            data = target.read_bytes()
            return {"tool": "file_sha256", "filename": target.name, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        raise LocalAgentClientError(f"Unsupported approved_local_tool handler: {tool}")


TransportFn = Callable[[str, str, dict[str, Any] | None, dict[str, str]], tuple[int, dict[str, Any]]]


class LocalAgentClient:
    """Outbound-only HTTPS polling client for paired Ai-earn Local Agents."""

    def __init__(
        self,
        server_url: str,
        *,
        agent_token: str = "",
        executor: LocalAgentExecutor | None = None,
        allow_insecure_http: bool = False,
        heartbeat_interval_seconds: float = 15.0,
        poll_interval_seconds: float = 5.0,
        transport: TransportFn | None = None,
    ) -> None:
        self.server_url = validate_server_url(server_url, allow_insecure_http=allow_insecure_http)
        self.agent_token = agent_token
        self.executor = executor if executor is not None else LocalAgentExecutor()
        self.heartbeat_interval_seconds = float(heartbeat_interval_seconds)
        self.poll_interval_seconds = float(poll_interval_seconds)
        self._transport = transport

    def _call(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        require_auth: bool = True,
    ) -> tuple[int, dict[str, Any]]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if require_auth:
            if not self.agent_token:
                raise LocalAgentAuthError("Agent token is not configured.")
            headers["Authorization"] = f"Bearer {self.agent_token}"

        if self._transport is not None:
            return self._transport(method, path, payload, headers)

        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = Request(f"{self.server_url}{path}", data=data, method=method, headers=headers)
        try:
            with open_request(req, timeout=20, allow_loopback=True) as resp:
                status = int(resp.getcode())
                raw = resp.read(_MAX_CLOUD_RESPONSE_BYTES + 1)
        except Exception as exc:
            raise LocalAgentClientError("Cloud API request failed.") from exc
        if len(raw) > _MAX_CLOUD_RESPONSE_BYTES:
            raise LocalAgentClientError("Cloud API response exceeded the size limit.")
        text = raw.decode("utf-8", errors="replace")
        try:
            body = json.loads(text)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            if not 200 <= status < 300:
                body = {"ok": False, "error": {"code": "http_error", "message": text[:200]}}
            else:
                raise LocalAgentClientError("Cloud API returned invalid JSON.") from exc
        if not isinstance(body, dict):
            raise LocalAgentClientError("Cloud API response must be a JSON object.")
        return status, body

    def pair(self, pairing_code: str) -> dict[str, Any]:
        status, body = self._call(
            "POST",
            "/api/v1/agent/pair/exchange",
            payload={"pairing_code": pairing_code},
            require_auth=False,
        )
        if status != 200 or not body.get("ok"):
            msg = str((body.get("error") or {}).get("message") or "Pairing exchange failed.")
            raise LocalAgentAuthError(msg)
        data = dict(body["data"])
        self.agent_token = str(data["agent_token"])
        return data

    def poll_job(self) -> dict[str, Any] | None:
        status, body = self._call("POST", "/api/v1/agent/jobs/poll", payload={})
        if status == 401:
            raise LocalAgentAuthError("Agent token rejected or revoked.")
        if status != 200 or not body.get("ok"):
            raise LocalAgentError(str((body.get("error") or {}).get("message") or "Poll failed."))
        return body["data"].get("job")

    def heartbeat(self, job_id: str, lease_id: str) -> dict[str, Any]:
        status, body = self._call(
            "POST",
            f"/api/v1/agent/jobs/{job_id}/heartbeat",
            payload={"lease_id": lease_id},
        )
        if status == 401:
            raise LocalAgentAuthError("Agent token rejected or revoked.")
        if status == 409:
            raise LocalAgentConflictError("Lease conflict or job expired.")
        if status != 200 or not body.get("ok"):
            raise LocalAgentError(str((body.get("error") or {}).get("message") or "Heartbeat failed."))
        return dict(body["data"])

    def complete_job(
        self,
        job_id: str,
        lease_id: str,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        error_detail: str = "",
    ) -> dict[str, Any]:
        code, body = self._call(
            "POST",
            f"/api/v1/agent/jobs/{job_id}/complete",
            payload={
                "lease_id": lease_id,
                "status": status,
                "result": result or {},
                "error_detail": error_detail[:300],
            },
        )
        if code == 401:
            raise LocalAgentAuthError("Agent token rejected or revoked.")
        if code in {403, 409}:
            raise LocalAgentConflictError(str((body.get("error") or {}).get("message") or "Job completion rejected."))
        if code != 200 or not body.get("ok"):
            raise LocalAgentError(str((body.get("error") or {}).get("message") or "Completion upload failed."))
        return dict(body["data"])

    def run_once(self) -> dict[str, Any]:
        job = self.poll_job()
        if job is None:
            return {"processed": False, "job": None}
        job_id = str(job["job_id"])
        lease_id = str(job["lease_id"])
        capability = str(job["capability"])
        payload = dict(job.get("payload") or {})

        cancel_event = threading.Event()
        stop_hb = threading.Event()

        def _hb_loop() -> None:
            while not stop_hb.wait(self.heartbeat_interval_seconds):
                try:
                    hb = self.heartbeat(job_id, lease_id)
                    if hb.get("cancelled"):
                        cancel_event.set()
                        break
                except (LocalAgentAuthError, LocalAgentConflictError, LocalAgentError):
                    cancel_event.set()
                    break

        hb_thread = threading.Thread(target=_hb_loop, name="ai-earn-agent-hb", daemon=True)
        hb_thread.start()
        try:
            result = self.executor.execute(capability, payload, cancel_event=cancel_event)
            if cancel_event.is_set():
                done = self.complete_job(job_id, lease_id, status="cancelled", result={})
            else:
                done = self.complete_job(job_id, lease_id, status="completed", result=result)
            return {"processed": True, "job": done}
        except LocalAgentAuthError:
            raise
        except Exception as exc:
            status = "cancelled" if cancel_event.is_set() else "failed"
            done = self.complete_job(job_id, lease_id, status=status, result={}, error_detail=str(exc)[:300])
            return {"processed": True, "job": done}
        finally:
            stop_hb.set()
            hb_thread.join(timeout=1.0)
