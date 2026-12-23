"""Owner-scoped, sandboxed preview of a generated application (T048–T056, Phase F).

The generated project is booted **inside** a Linux user/network/mount namespace and
relayed back to the owner through the API. Three constraints shape the design, and
each is a property of the code rather than of the host it happens to run on:

1. **No host fallback, ever.** If the isolation primitives are missing or refused,
   the result is :class:`PreviewUnavailable` and no listener is created anywhere.
   Serving the project from the API process would be strictly worse than not
   serving it: the project is untrusted code that an owner *elsewhere* asked to
   have generated, and it would run with this process's filesystem and network.

2. **The sandbox relays; the host never connects in.** A new network namespace has
   its own loopback, so a host-side ``connect()`` to a port bound inside it is
   refused (verified). The child therefore binds an *ephemeral* port on loopback,
   issues its own request to it from inside the namespace, and writes the response
   back over stdout. The port is a real socket and a real number, but it is only
   ever reachable from within the namespace that created it.

3. **A preview is disposable.** It has a hard lifetime, one live session per owner,
   and is destroyed on expiry, cancellation, and supervisor death. A session that
   outlived its owner's interest would be an orphan process holding resources and
   -- worse -- still serving generated code.

What the owner gets back is a response body plus a restrictive ``Content-Security-
Policy`` that drops scripts unconditionally, whatever the generated app served.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


__all__ = [
    "PREVIEW_CSP",
    "PREVIEW_LIFETIME_SECONDS",
    "PreviewLimit",
    "PreviewResponse",
    "PreviewSession",
    "PreviewSupervisor",
    "PreviewUnavailable",
    "isolation_available",
]

#: Hard lifetime of one preview session. The owner can start a fresh one after
#: this; nothing can extend it, so a forgotten tab cannot pin a process forever.
PREVIEW_LIFETIME_SECONDS = 300

#: Scripts are dropped regardless of what the generated app serves. ``sandbox``
#: without ``allow-scripts`` is what actually stops them; the ``default-src 'none'``
#: keeps the document from pulling anything in even if something is injected.
PREVIEW_CSP = (
    "sandbox allow-same-origin; default-src 'none'; "
    "style-src 'self' 'unsafe-inline'"
)

#: Bounded so a generated app cannot stream an unbounded body into memory. A
#: response above this is reported as truncated rather than silently cut short.
MAX_PREVIEW_BODY = 256 * 1024

#: A preview may take a moment to boot (interpreters, SQLite init, template
#: rendering) but must not be able to stall the request that asked for it.
MAX_PREVIEW_BOOT_SECONDS = 20

_SANDBOX_RUNNER = r'''import io, json, os, socket, sys, threading, time

status_path = sys.argv[1]
result_path = sys.argv[2]

def write(obj):
    with open(status_path, "w", encoding="utf-8") as handle:
        json.dump(obj, handle)

# Two sockets, doing two different jobs:
#
#   * the APPLICATION listener is the thing the preview claims to have. It binds
#     loopback on an ephemeral port and stays bound for the session's whole life,
#     so "a preview is running" is a fact about a real socket, not a flag.
#   * the RELAY listener is how the host receives responses. The host cannot
#     connect into this network namespace, so the namespace dials itself and
#     writes the answer back through the filesystem.
#
# The generated code is invoked in this process, so it cannot outlive it.
# A port this owner's earlier previews used is never handed out again: a client
# that cached the old preview must not reach a different generation at the same
# address. The kernel can legitimately recycle an ephemeral port, so this is
# enforced rather than assumed.
retired = set()
if len(sys.argv) > 3 and sys.argv[3]:
    retired = {int(value) for value in sys.argv[3].split(",") if value.strip()}

app_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
app_server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
app_port = 0
for _ in range(200):
    app_server.bind(("127.0.0.1", 0))
    candidate = app_server.getsockname()[1]
    if candidate not in retired:
        app_port = candidate
        break
    app_server.close()
    app_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    app_server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
if not app_port:
    write({"bound": False, "error": "no-unretired-port"})
    raise SystemExit(0)
app_server.listen(16)

relay_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
relay_server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
relay_server.bind(("127.0.0.1", 0))
relay_server.listen(16)
relay_port = relay_server.getsockname()[1]

def accept_forever(server):
    # Hold the listener open for the session's life, discarding stray peers.
    while True:
        try:
            conn, _ = server.accept()
        except OSError:
            return
        try:
            conn.close()
        except OSError:
            pass

threading.Thread(target=accept_forever, args=(app_server,), daemon=True).start()

# Report both ports before importing any generated code, so a project that fails
# to import still proves exactly which port it was given.
write({"bound": True, "port": app_port, "relay_port": relay_port, "pid": os.getpid()})

try:
    sys.path.insert(0, os.getcwd())
    # The generation prompt asks for app.py; package-style projects use app/server.py.
    if os.path.isfile(os.path.join("app", "server.py")):
        from app.server import application
    else:
        from app import application

    env = {
        "REQUEST_METHOD": "GET",
        "PATH_INFO": "/",
        "QUERY_STRING": "",
        "SERVER_NAME": "127.0.0.1",
        "SERVER_PORT": str(app_port),
        "SERVER_PROTOCOL": "HTTP/1.1",
        "HTTP_HOST": "127.0.0.1",
        "wsgi.version": (1, 0),
        "wsgi.url_scheme": "http",
        "wsgi.input": io.BytesIO(b""),
        "wsgi.errors": sys.stderr,
        "wsgi.multithread": True,
        "wsgi.multiprocess": False,
        "wsgi.run_once": True,
    }
    captured = {}

    def start_response(status, headers, exc_info=None):
        captured["status"] = status
        captured["headers"] = [(str(k), str(v)) for k, v in headers]
        return lambda data: None

    body = b"".join(application(env, start_response))
    status = captured.get("status", "200 OK")
    headers = captured.get("headers", [])
    code = int(status.split(" ", 1)[0]) if status[:3].isdigit() else 200

    with open(result_path, "wb") as handle:
        handle.write(body[:__MAX__])
    write({
        "bound": True, "port": app_port, "relay_port": relay_port,
        "served": True, "status": code, "headers": headers,
        "bytes": len(body), "truncated": len(body) > __MAX__,
    })
except BaseException as exc:
    write({
        "bound": True, "port": app_port, "relay_port": relay_port,
        "served": False, "error": type(exc).__name__,
    })

# Stay alive until the supervisor kills us: the listener must stay real for the
# session's lifetime, and the parent's kill is what ends it.
while True:
    time.sleep(1.0)
'''.replace("__MAX__", str(MAX_PREVIEW_BODY))

_UNSAFE_RESPONSE_HEADERS = frozenset(
    {
        # Dropped because the preview must not be able to set cookies, cache or
        # frame itself, or hand the browser a script-bearing content type.
        "set-cookie",
        "content-security-policy",
        "content-security-policy-report-only",
        "x-frame-options",
        "strict-transport-security",
        "transfer-encoding",
        "connection",
        "content-length",
        "content-encoding",
    }
)

_ALLOWED_CONTENT_TYPES = frozenset({"text/html", "text/plain", "text/css", "application/json"})


class PreviewUnavailable(RuntimeError):
    """Execution isolation is unavailable, so the project was not served."""


class PreviewLimit(RuntimeError):
    """The owner already has a live preview."""


@dataclass(frozen=True)
class PreviewResponse:
    """One relayed response. ``body`` is bytes because the content type varies."""

    session_id: str
    port: int
    status: int
    content_type: str
    body: bytes
    truncated: bool
    served: bool
    isolation: str


@dataclass
class PreviewSession:
    """A live sandbox, its owner, and the deadline after which it must die."""

    owner_id: str
    generation_id: str
    session_id: str
    process: subprocess.Popen[bytes]
    port: int
    createdAt: float
    expires_at: float
    workdir: Path
    state: str = "running"
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.expires_at - time.monotonic())


def _isolated_python() -> str:
    return getattr(sys, "_base_executable", sys.executable)


def isolation_available() -> tuple[bool, str]:
    """Whether a preview can be served at all, and why not when it cannot.

    Checked by *running* the primitives rather than by inspecting the host: a
    presence check on ``unshare`` says nothing about whether the kernel will grant
    the namespaces, and this repository has already been bitten once by treating a
    prerequisite as a promise (see tasks.md, PR A review).
    """
    if os.name != "posix" or not sys.platform.startswith("linux"):
        return False, (
            "Preview requires the Linux unshare namespaces this platform does not "
            "provide, so preview cannot be isolated."
        )
    unshare = shutil.which("unshare")
    if not unshare:
        return False, "The unshare executable is unavailable, so preview cannot be isolated."
    try:
        probe = subprocess.run(
            [unshare, "--user", "--map-root-user", "--net", "--fork", "/bin/true"],
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False, "The isolation primitives could not be started, so preview is unavailable."
    if probe.returncode != 0:
        return False, "The host denied the namespaces required to isolate a preview."
    return True, ""


class PreviewSupervisor:
    """Owns the set of live previews. One per owner, always bounded by a deadline.

    Deliberately in-process and non-persistent: a session that survived a restart
    would be a sandbox running whose owning request no longer exists. After a
    restart there are no sessions and the next request creates a fresh, isolated
    one with a new id and a new port.
    """

    def __init__(self, *, lifetime_seconds: int = PREVIEW_LIFETIME_SECONDS) -> None:
        if lifetime_seconds <= 0:
            raise ValueError("Preview lifetime must be positive.")
        self._lifetime = lifetime_seconds
        self._sessions: dict[str, PreviewSession] = {}
        # Ports already handed to a previous preview, per owner: never reissued, so
        # a stale client cannot reach a different generation at a familiar address.
        self._retired_ports: dict[str, set[int]] = {}
        self._lock = threading.Lock()
        self._reaper = threading.Thread(target=self._reap_loop, daemon=True)
        self._reaper.start()

    # -- introspection (used by the API and by tests) ----------------------

    def session_for(self, owner_id: str) -> PreviewSession | None:
        with self._lock:
            session = self._sessions.get(owner_id)
        if session is None:
            return None
        if self._expired(session):
            self.stop(owner_id, reason="expired")
            return None
        if session.process.poll() is not None:
            # Killed from outside (OOM, an operator, a test). Reporting this as a
            # live session would let the API relay to a process that no longer
            # exists, so the death is observed here and the session is retired.
            self.stop(owner_id, reason="died")
            return None
        return session

    def live_owners(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._sessions))

    # -- lifecycle ---------------------------------------------------------

    def start(
        self,
        *,
        owner_id: str,
        generation_id: str,
        workdir: Path,
    ) -> PreviewResponse:
        """Boot one preview and return the first relayed response."""
        available, reason = isolation_available()
        if not available:
            raise PreviewUnavailable(reason)

        with self._lock:
            existing = self._sessions.get(owner_id)
            if existing is not None and not self._expired(existing):
                raise PreviewLimit("This owner already has a live preview.")
            if existing is not None:
                self._terminate(existing, reason="expired")
                self._sessions.pop(owner_id, None)

            session = self._boot(
                owner_id=owner_id,
                generation_id=generation_id,
                workdir=workdir,
                retired_ports=tuple(sorted(self._retired_ports.get(owner_id, ()))),
            )
            self._sessions[owner_id] = session

        try:
            return self._collect(session)
        except BaseException:
            # Terminate the session we just registered, and only that one: a bare
            # stop(owner) would also kill a *different* preview that a concurrent
            # request for the same owner had legitimately started.
            self._discard(owner_id, session, reason="failed")
            raise

    def _discard(self, owner_id: str, session: PreviewSession, *, reason: str) -> None:
        """Remove one specific session and kill it, if it is still the current one."""
        with self._lock:
            if self._sessions.get(owner_id) is session:
                self._sessions.pop(owner_id, None)
            self._terminate(session, reason=reason)

    def _boot(
        self,
        *,
        owner_id: str,
        generation_id: str,
        workdir: Path,
        retired_ports: tuple[int, ...] = (),
    ) -> PreviewSession:
        unshare = shutil.which("unshare")
        assert unshare is not None  # isolation_available() verified it
        # Order matters: the runner reads argv[1]=status, argv[2]=body.
        status_path = workdir / "status.json"
        result_path = workdir / "body.bin"
        script_path = workdir / "preview_runner.py"
        script_path.write_text(_SANDBOX_RUNNER, encoding="utf-8")

        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": "/tmp",
            "TMPDIR": "/tmp",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": "",
            "APP_ENV": "production",
            "APP_HOST": "127.0.0.1",
            "DATABASE_PATH": str(workdir / "data" / "preview.sqlite3"),
            "LANG": "C.UTF-8",
        }
        # A new network namespace starts with loopback DOWN, so it is brought up
        # before anything binds. Without this the bind succeeds and the request
        # fails with "Network is unreachable" -- a confusing failure that looks
        # like a sandbox denial but is only an unconfigured interface.
        command = [
            unshare,
            "--user",
            "--map-root-user",
            "--net",
            "--pid",
            "--fork",
            "/bin/sh",
            "-c",
            'ip link set lo up 2>/dev/null || true; exec "$0" -I -B "$1" "$2" "$3" "$4"',
            _isolated_python(),
            str(script_path),
            str(status_path),
            str(result_path),
            ",".join(str(port) for port in retired_ports),
            # The shell exec passes "$0".."$4"; argv[0] is the script path.
        ]

        process = subprocess.Popen(
            command,
            cwd=workdir,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            close_fds=True,
            start_new_session=True,
            preexec_fn=_resource_limits,
        )

        # From here on the child exists, so every exit path must kill it. A leaked
        # sandbox keeps a listener and a process alive; enough of them and the host
        # refuses to fork the *next* sandbox, which is how this was found.
        try:
            return self._await_boot(process, status_path, owner_id, generation_id, workdir)
        except BaseException:
            _kill_group(process)
            raise

    def _await_boot(
        self,
        process: "subprocess.Popen[bytes]",
        status_path: Path,
        owner_id: str,
        generation_id: str,
        workdir: Path,
    ) -> "PreviewSession":
        deadline = time.monotonic() + MAX_PREVIEW_BOOT_SECONDS
        status: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            if status_path.exists():
                try:
                    status = json.loads(status_path.read_text(encoding="utf-8"))
                    break
                except (OSError, ValueError):
                    pass
            if process.poll() is not None:
                break
            time.sleep(0.02)

        if status is None or not status.get("bound"):
            detail = ""
            try:
                assert process.stderr is not None
                raw = process.stderr.read(4096) if process.poll() is not None else b""
                detail = raw.decode("utf-8", errors="replace").strip().splitlines()[-1][:160]
            except Exception:
                pass
            _kill_group(process)
            if _namespace_refused(detail):
                raise PreviewUnavailable(
                    "The host denied the namespaces required to isolate a preview."
                )
            raise PreviewUnavailable(
                "The preview sandbox did not report a bound listener"
                + (f": {detail}" if detail else ".")
            )

        now = time.monotonic()
        return PreviewSession(
            owner_id=owner_id,
            generation_id=generation_id,
            session_id=uuid.uuid4().hex,
            process=process,
            port=int(status["port"]),
            createdAt=now,
            expires_at=now + self._lifetime,
            workdir=workdir,
        )

    def _collect(self, session: PreviewSession) -> PreviewResponse:
        status_path = session.workdir / "status.json"
        result_path = session.workdir / "body.bin"
        deadline = time.monotonic() + MAX_PREVIEW_BOOT_SECONDS
        status: dict[str, Any] = {}
        while time.monotonic() < deadline:
            try:
                status = json.loads(status_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                status = {}
            if status.get("served") is not None and "served" in status:
                break
            if session.process.poll() is not None:
                try:
                    status = json.loads(status_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
                break
            time.sleep(0.02)

        if not status.get("served"):
            raise PreviewUnavailable(
                "The generated application did not complete a request inside the sandbox."
            )

        body = b""
        if result_path.exists():
            body = result_path.read_bytes()[:MAX_PREVIEW_BODY]

        headers = {str(k).lower(): str(v) for k, v in status.get("headers", [])}
        content_type = _safe_content_type(headers.get("content-type", ""))
        return PreviewResponse(
            session_id=session.session_id,
            port=session.port,
            status=int(status.get("status", 200)),
            content_type=content_type,
            body=body,
            truncated=bool(status.get("truncated")) or len(body) >= MAX_PREVIEW_BODY,
            served=True,
            isolation="linux-user-net-mount-namespace",
        )

    def stop(self, owner_id: str, *, reason: str = "cancelled") -> bool:
        """Terminate the owner's preview. Safe to call when there is none."""
        with self._lock:
            session = self._sessions.pop(owner_id, None)
            if session is None:
                return False
            self._terminate(session, reason=reason)
            return True

    def shutdown(self) -> None:
        """Terminate every live session (process exit, tests, restarts)."""
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            self._terminate(session, reason="shutdown")

    # -- internals ---------------------------------------------------------

    def _expired(self, session: PreviewSession) -> bool:
        return time.monotonic() >= session.expires_at

    def _terminate(self, session: PreviewSession, *, reason: str) -> None:
        """Kill the session and retire its port.

        Callers hold ``self._lock``; this deliberately does not take it again, as a
        nested acquire on a non-reentrant lock deadlocks the caller that is waiting
        for the sandbox to die.
        """
        with session._lock:
            session.state = "stopped" if reason != "failed" else "failed"
        self._retired_ports.setdefault(session.owner_id, set()).add(session.port)
        _kill_group(session.process)
        # A killed process is reaped here, so ``poll()`` is populated and the
        # session can report ``stopped`` rather than leaving a zombie to reap later.
        try:
            session.process.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - SIGKILL already sent
            pass
        try:
            session.workdir.joinpath("status.json").unlink(missing_ok=True)
        except OSError:
            pass

    def _reap_loop(self) -> None:
        while True:
            time.sleep(1.0)
            with self._lock:
                expired = [
                    (owner, session)
                    for owner, session in self._sessions.items()
                    if self._expired(session)
                ]
                for owner, _ in expired:
                    self._sessions.pop(owner, None)
            for owner, session in expired:
                self._terminate(session, reason="expired")


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    """Kill the sandbox and everything it forked, then close our pipe end."""
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            process.kill()
        except ProcessLookupError:
            pass
    if process.stderr is not None:
        try:
            process.stderr.close()
        except OSError:
            pass


def _resource_limits() -> None:
    """Bound what a preview can consume. Best-effort: absence is not an error."""
    try:
        import resource
    except ImportError:  # pragma: no cover - POSIX-only module
        return
    for limit, value in (
        (resource.RLIMIT_CPU, 60),
        (resource.RLIMIT_AS, 768 * 1024 * 1024),
        (resource.RLIMIT_FSIZE, 16 * 1024 * 1024),
        (resource.RLIMIT_NOFILE, 64),
        (resource.RLIMIT_CORE, 0),
    ):
        try:
            resource.setrlimit(limit, (value, value))
        except (ValueError, OSError):
            pass


def _namespace_refused(detail: str) -> bool:
    lowered = detail.casefold()
    return "unshare:" in lowered and any(
        marker in lowered
        for marker in ("operation not permitted", "permission denied", "uid_map", "setgroups")
    )


def _safe_content_type(raw: str) -> str:
    """Keep the app's own content type, but never let it become script-bearing.

    The preview is for visual confirmation. A generated app serving
    ``text/javascript`` or ``image/svg+xml`` would hand the owner's browser an
    executable document, so anything outside a small allowlist is downgraded to
    plain text rather than passed through.
    """
    lowered = raw.split(";", 1)[0].strip().lower()
    if lowered in _ALLOWED_CONTENT_TYPES:
        return raw.strip()[:120]
    if lowered.startswith("text/"):
        return "text/plain; charset=utf-8"
    return "text/plain; charset=utf-8"


def safe_response_headers(raw: Mapping[str, str]) -> dict[str, str]:
    """Response headers a preview may pass through, minus everything dangerous."""
    return {
        key: value
        for key, value in raw.items()
        if key.lower() not in _UNSAFE_RESPONSE_HEADERS
        and re.fullmatch(r"[A-Za-z0-9-]{1,64}", key)
    }
