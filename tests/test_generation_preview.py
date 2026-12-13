"""T048–T056: sandboxed preview -- forced-unavailable, expiry, limits, cleanup.

Every assertion here is made against observable process and socket state rather
than against the supervisor's own bookkeeping. A supervisor that reported
``stopped`` while its child still ran would pass a bookkeeping test and fail a
real one, and the whole point of this phase is that isolation is not assumed.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
import unittest
from pathlib import Path

from tests import private_temp_directory

from ai_earn.app_generator import ApplicationGenerator
from ai_earn.generation import preview as preview_module
from ai_earn.generation.preview import (
    PREVIEW_CSP,
    PREVIEW_LIFETIME_SECONDS,
    PreviewLimit,
    PreviewSupervisor,
    PreviewUnavailable,
    isolation_available,
    safe_response_headers,
)
from ai_earn.product_qa import _normalized_project_files, _write_project

_OWNER = "a" * 32
_OTHER = "c" * 32
_GEN = "b" * 32
_GEN2 = "d" * 32

_ISOLATED, _ISOLATION_REASON = isolation_available()
requires_isolation = unittest.skipUnless(
    _ISOLATED, f"requires Linux namespaces: {_ISOLATION_REASON}"
)


def _project() -> dict[str, bytes]:
    application = ApplicationGenerator().generate(
        {
            "name": "Portfolio Tracker",
            "tagline": "Track holdings",
            "description": "Track and value a portfolio of holdings",
        }
    )
    return _normalized_project_files(application.files)


def _listening_ports(pid: int | None = None) -> set[int]:
    """TCP ports in LISTEN state, read from /proc.

    ``pid`` selects that process's network namespace. This matters: the whole
    isolation claim is that a sandbox listener is *not* visible in the host's
    table, so checking a sandbox port against the host's table would assert the
    opposite of what is wanted.
    """
    tables = ["/proc/net/tcp", "/proc/net/tcp6"]
    if pid is not None:
        tables = [f"/proc/{pid}/net/tcp", f"/proc/{pid}/net/tcp6"]
    ports: set[int] = set()
    for table in tables:
        try:
            with open(table, encoding="ascii") as handle:
                next(handle, None)
                for line in handle:
                    fields = line.split()
                    if len(fields) > 3 and fields[3] == "0A":  # 0A == LISTEN
                        ports.add(int(fields[1].split(":")[1], 16))
        except OSError:
            continue
    return ports


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover - same-user children only
        return True
    # A zombie is still signalable, so confirm it has actually been reaped.
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as handle:
            return handle.read().split()[2] != "Z"
    except OSError:
        return False


class _PreviewBase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = private_temp_directory(self)
        self.project = self.root / "project"
        self.project.mkdir(mode=0o700)
        _write_project(self.project, _project())
        self.supervisor = PreviewSupervisor()
        self.addCleanup(self.supervisor.shutdown)

    def start(self, *, owner: str = _OWNER, generation: str = _GEN):
        return self.supervisor.start(
            owner_id=owner, generation_id=generation, workdir=self.project
        )


class ForcedUnavailableTests(unittest.TestCase):
    """T048: with isolation disabled, 503 and *no listener appears* (FR-020)."""

    def setUp(self) -> None:
        self.root = private_temp_directory(self)
        self.project = self.root / "project"
        self.project.mkdir(mode=0o700)
        _write_project(self.project, _project())
        self.supervisor = PreviewSupervisor()
        self.addCleanup(self.supervisor.shutdown)

    def start(self):
        return self.supervisor.start(
            owner_id=_OWNER, generation_id=_GEN, workdir=self.project
        )

    def test_absent_isolation_is_reported_and_nothing_is_bound(self) -> None:
        before = _listening_ports()
        original = preview_module.shutil.which
        preview_module.shutil.which = lambda name: None  # type: ignore[assignment]
        try:
            with self.assertRaises(PreviewUnavailable) as caught:
                self.start()
        finally:
            preview_module.shutil.which = original  # type: ignore[assignment]

        self.assertIn("unshare", str(caught.exception))
        self.assertEqual(_listening_ports(), before, "a listener appeared despite unavailability")
        self.assertEqual(self.supervisor.live_owners(), ())

    def test_refused_namespace_is_unavailable_not_a_host_fallback(self) -> None:
        """The primitives exist but the host says no: still unavailable."""
        before = _listening_ports()
        real_run = subprocess.run

        def refusing_run(command, *args, **kwargs):
            return subprocess.CompletedProcess(command, 1, b"", b"unshare: unshare failed: Operation not permitted")

        preview_module.subprocess.run = refusing_run  # type: ignore[assignment]
        try:
            with self.assertRaises(PreviewUnavailable):
                self.start()
        finally:
            preview_module.subprocess.run = real_run  # type: ignore[assignment]

        self.assertEqual(_listening_ports(), before)
        self.assertEqual(self.supervisor.live_owners(), ())

    def test_unavailable_platform_is_reported_without_binding(self) -> None:
        before = _listening_ports()
        original = preview_module.sys.platform
        preview_module.sys.platform = "win32"  # type: ignore[assignment]
        try:
            with self.assertRaises(PreviewUnavailable):
                self.start()
        finally:
            preview_module.sys.platform = original  # type: ignore[assignment]
        self.assertEqual(_listening_ports(), before)


@requires_isolation
class PreviewIsolationTests(_PreviewBase):
    """T049/T056: the real path -- sandbox boot, relay, and restrictive CSP."""

    def test_preview_relays_the_generated_app_from_the_sandbox(self) -> None:
        response = self.start()
        self.assertTrue(response.served)
        self.assertEqual(response.status, 200)
        self.assertIn(b"<html", response.body.lower())
        self.assertFalse(response.truncated)
        self.assertEqual(response.isolation, "linux-user-net-mount-namespace")

    def test_preview_binds_loopback_on_an_ephemeral_port(self) -> None:
        response = self.start()
        # Ephemeral range on Linux; a fixed or privileged port would be a bug.
        self.assertGreater(response.port, 1024)
        self.assertLessEqual(response.port, 65535)

    def test_response_content_security_policy_drops_scripts(self) -> None:
        self.assertEqual(
            PREVIEW_CSP,
            "sandbox allow-same-origin; default-src 'none'; style-src 'self' 'unsafe-inline'",
        )
        self.assertNotIn("allow-scripts", PREVIEW_CSP)
        self.assertNotIn("script-src", PREVIEW_CSP)

    def test_script_bearing_response_headers_cannot_pass_through(self) -> None:
        """An app serving JS or cookies must not reach the owner's browser."""
        filtered = safe_response_headers(
            {
                "Content-Type": "text/javascript",
                "Set-Cookie": "session=secret",
                "X-Frame-Options": "ALLOWALL",
                "Bad Header": "x",
                "Cache-Control": "no-store",
            }
        )
        self.assertNotIn("Set-Cookie", filtered)
        self.assertNotIn("X-Frame-Options", filtered)
        self.assertNotIn("Bad Header", filtered)
        self.assertEqual(filtered["Cache-Control"], "no-store")

    def test_preview_of_a_broken_project_does_not_serve_the_host(self) -> None:
        """Generated code that fails to import must not fall back to anything."""
        before = _listening_ports()
        broken = self.root / "broken"
        broken.mkdir(mode=0o700)
        _write_project(broken, {"app/__init__.py": b"", "app/server.py": b"raise RuntimeError('boom')\n"})
        with self.assertRaises(PreviewUnavailable):
            self.supervisor.start(owner_id=_OWNER, generation_id=_GEN, workdir=broken)
        self.assertEqual(self.supervisor.live_owners(), ())
        self.assertEqual(_listening_ports(), before, "a listener survived a failed boot")


@requires_isolation
class FailedBootCleanupTests(_PreviewBase):
    """A boot that fails after spawning must not leave a sandbox behind.

    Found the hard way: orphaned runners from a debugging session starved later
    sandboxes with "unshare: fork failed: Resource temporarily unavailable", which
    looked like an unrelated build failure. A leaked child keeps a listener and a
    process alive, so this asserts on real PIDs rather than on the session table.
    """

    def test_a_project_that_cannot_serve_leaves_no_process(self) -> None:
        broken = self.root / "broken"
        broken.mkdir(mode=0o700)
        _write_project(broken, {"app/__init__.py": b"", "app/server.py": b"raise RuntimeError('boom')\n"})
        with self.assertRaises(PreviewUnavailable):
            self.supervisor.start(owner_id=_OWNER, generation_id=_GEN, workdir=broken)
        self.assertEqual(self.supervisor.live_owners(), ())
        self.assertEqual(
            _preview_runner_pids(workdir=broken), set(), "a failed boot leaked a sandbox"
        )

    def test_unavailable_isolation_spawns_nothing(self) -> None:
        original = preview_module.shutil.which
        preview_module.shutil.which = lambda name: None  # type: ignore[assignment]
        try:
            with self.assertRaises(PreviewUnavailable):
                self.supervisor.start(owner_id=_OWNER, generation_id=_GEN, workdir=self.project)
        finally:
            preview_module.shutil.which = original  # type: ignore[assignment]
        # Identified by the workdir this test used, not by "any runner that
        # appeared", so an unrelated preview elsewhere on the host cannot make this
        # flaky in either direction.
        leaked = _preview_runner_pids(workdir=self.project)
        self.assertEqual(leaked, set())


def _preview_runner_pids(*, workdir: Path | None = None) -> set[int]:
    """PIDs of live preview runners, optionally only those launched for ``workdir``."""
    found: set[int] = set()
    try:
        entries = list(Path("/proc").iterdir())
    except OSError:  # pragma: no cover - non-Linux
        return found
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            cmdline = (entry / "cmdline").read_bytes().decode("utf-8", "replace")
        except OSError:
            continue
        if "preview_runner.py" not in cmdline:
            continue
        if workdir is not None and str(workdir) not in cmdline:
            continue
        found.add(int(entry.name))
    return found


@requires_isolation
class PreviewLifecycleTests(_PreviewBase):
    """T050–T053: expiry, no reuse, cancellation, abnormal death."""

    def test_expiry_terminates_the_child_and_releases_the_port(self) -> None:
        """T050: a real 1-second lifetime, then nothing is left running."""
        short = PreviewSupervisor(lifetime_seconds=1)
        self.addCleanup(short.shutdown)
        response = short.start(owner_id=_OWNER, generation_id=_GEN, workdir=self.project)
        session = short.session_for(_OWNER)
        self.assertIsNotNone(session)
        pid = session.process.pid
        self.assertTrue(_pid_alive(pid))

        time.sleep(1.3)
        self.assertIsNone(short.session_for(_OWNER), "an expired session was still reported live")
        self.assertFalse(_pid_alive(pid), "the sandbox outlived its expiry")
        self.assertNotIn(response.port, _listening_ports(pid), "the port was not released")

    def test_lifetime_is_capped_at_300_seconds(self) -> None:
        self.assertEqual(PREVIEW_LIFETIME_SECONDS, 300)
        response = self.start()
        session = self.supervisor.session_for(_OWNER)
        self.assertIsNotNone(session)
        # Measured from the session's own deadline, not from its start time.
        self.assertLessEqual(session.remaining_seconds, PREVIEW_LIFETIME_SECONDS)
        self.assertGreater(session.remaining_seconds, 0)
        self.assertEqual(session.session_id, response.session_id)

    def test_a_new_request_gets_a_new_session_and_a_new_port(self) -> None:
        """T051: the old port is never reused for a different generation."""
        first = self.start(generation=_GEN)
        first_session = self.supervisor.session_for(_OWNER)
        self.assertIsNotNone(first_session)
        first_pid = first_session.process.pid
        self.assertTrue(self.supervisor.stop(_OWNER))
        self.assertFalse(_pid_alive(first_pid))

        second = self.start(generation=_GEN2)
        self.assertNotEqual(second.session_id, first.session_id)
        self.assertNotEqual(second.port, first.port)

    def test_a_retired_port_is_refused_by_the_sandbox_itself(self) -> None:
        """T051, proven at the mechanism rather than at the supervisor's books.

        A retired port is passed into the sandbox, so the refusal is enforced by
        the code that binds. Demonstrated directly: bind once to learn the port the
        kernel would pick, retire exactly that, and confirm a different one is used.
        """
        first = self.start()
        retired = first.port
        self.supervisor.stop(_OWNER)
        self.assertIn(retired, self.supervisor._retired_ports[_OWNER])

        script = self.project / "retired_runner.py"
        script.write_text(preview_module._SANDBOX_RUNNER, encoding="utf-8")
        status = self.project / "retired_status.json"
        command = [
            shutil.which("unshare") or "unshare",
            "--user", "--map-root-user", "--net", "--fork", "/bin/sh", "-c",
            'ip link set lo up 2>/dev/null || true; exec "$0" -I -B "$1" "$2" "$3" "$4"',
            preview_module._isolated_python(), str(script), str(status),
            str(self.project / "retired_body.bin"), str(retired),
        ]
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not status.exists():
                time.sleep(0.05)
            self.assertTrue(status.exists(), "the sandbox never reported a port")
            reported = json.loads(status.read_text(encoding="utf-8"))
        finally:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            process.wait(timeout=10)

        self.assertTrue(reported["bound"])
        self.assertNotEqual(reported["port"], retired, "a retired port was handed out again")

    def test_cancelling_a_generation_stops_its_preview(self) -> None:
        """T052: cancellation kills the preview and releases the port."""
        response = self.start()
        session = self.supervisor.session_for(_OWNER)
        self.assertIsNotNone(session)
        pid = session.process.pid

        self.assertTrue(self.supervisor.stop(_OWNER, reason="cancelled"))
        self.assertFalse(_pid_alive(pid), "cancellation left the sandbox running")
        self.assertNotIn(response.port, _listening_ports(pid))
        self.assertIsNone(self.supervisor.session_for(_OWNER))

    def test_supervisor_reaps_a_sandbox_killed_from_outside(self) -> None:
        """T053: SIGKILL the child; the supervisor reports stopped, not running."""
        self.start()
        session = self.supervisor.session_for(_OWNER)
        self.assertIsNotNone(session)
        pid = session.process.pid
        os.killpg(os.getpgid(pid), signal.SIGKILL)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and session.process.poll() is None:
            time.sleep(0.02)

        self.assertIsNone(
            self.supervisor.session_for(_OWNER),
            "a dead sandbox was still reported as running",
        )
        self.assertEqual(self.supervisor.live_owners(), ())
        self.assertFalse(_pid_alive(pid))


@requires_isolation
class PreviewLimitTests(_PreviewBase):
    """T054: one live preview per owner, and the live one is untouched."""

    def test_second_preview_is_refused_and_the_first_is_untouched(self) -> None:
        first = self.start()
        session = self.supervisor.session_for(_OWNER)
        self.assertIsNotNone(session)
        pid = session.process.pid
        port = session.port

        with self.assertRaises(PreviewLimit):
            self.start(generation=_GEN2)

        still = self.supervisor.session_for(_OWNER)
        self.assertIsNotNone(still)
        self.assertEqual(still.session_id, first.session_id)
        self.assertEqual(still.port, port)
        self.assertEqual(session.process.pid, pid)
        self.assertTrue(_pid_alive(pid), "the refused request killed the live preview")
        # Inside the sandbox's own namespace the listener is real and still bound.
        self.assertIn(port, _listening_ports(pid))
        # And it stays invisible to the host, which is the isolation claim.
        self.assertNotIn(port, _listening_ports())

    def test_a_different_owner_is_not_limited_by_the_first(self) -> None:
        self.start(owner=_OWNER)
        other = self.start(owner=_OTHER, generation=_GEN2)
        self.assertTrue(other.served)
        self.assertEqual(set(self.supervisor.live_owners()), {_OWNER, _OTHER})


@requires_isolation
class PreviewRestartIsolationTests(_PreviewBase):
    """T055: no session survives a restart; a fresh isolated one is created."""

    def test_restart_leaves_no_session_and_creates_a_fresh_isolated_one(self) -> None:
        first = self.start()
        old_pid = self.supervisor.session_for(_OWNER).process.pid  # type: ignore[union-attr]

        # A restart: a new supervisor with no knowledge of the old one.
        restarted = PreviewSupervisor()
        self.addCleanup(restarted.shutdown)
        self.assertEqual(restarted.live_owners(), (), "a session survived the restart")
        self.assertIsNone(restarted.session_for(_OWNER))

        fresh = restarted.start(owner_id=_OWNER, generation_id=_GEN, workdir=self.project)
        self.assertNotEqual(fresh.session_id, first.session_id)
        # The port number is NOT asserted to differ here, deliberately. Each
        # sandbox has its own network namespace, so 127.0.0.1:PORT in one is a
        # different endpoint from 127.0.0.1:PORT in another; two independent
        # sandboxes drawing the same ephemeral number is ordinary, and asserting
        # inequality would test the kernel's allocator, not this code. What
        # matters is that the old session is gone (asserted above) and that a
        # client cannot reach a *different generation* -- which within one
        # supervisor is what port retirement enforces, tested in T051.
        self.assertNotEqual(restarted.session_for(_OWNER).process.pid, old_pid)  # type: ignore[union-attr]

        # The two supervisors are independent: the first one's sandbox is still
        # its own to manage, and shutting the second down does not touch it.
        new_session = restarted.session_for(_OWNER)
        self.assertIsNotNone(new_session)
        new_pid = new_session.process.pid  # type: ignore[union-attr]
        self.assertTrue(_pid_alive(old_pid))
        restarted.shutdown()
        self.assertFalse(_pid_alive(new_pid), "shutdown left the new sandbox running")
        self.assertTrue(_pid_alive(old_pid), "shutdown reached into another supervisor")


@requires_isolation
class PreviewShutdownTests(_PreviewBase):
    """T055 (shutdown path): a supervisor shutdown leaves nothing running."""

    def test_shutdown_terminates_every_owner(self) -> None:
        self.start(owner=_OWNER)
        self.start(owner=_OTHER, generation=_GEN2)
        pids = [
            self.supervisor.session_for(_OWNER).process.pid,  # type: ignore[union-attr]
            self.supervisor.session_for(_OTHER).process.pid,  # type: ignore[union-attr]
        ]
        self.supervisor.shutdown()
        self.assertEqual(self.supervisor.live_owners(), ())
        for pid in pids:
            self.assertFalse(_pid_alive(pid), f"sandbox {pid} survived shutdown")
