"""Docker-backed isolated runner for fixed, offline command profiles.

The Docker control plane is used only by the separate trusted worker. Generated
code receives one disposable workspace mount, no network, no secrets, and no
Docker socket or additional host mounts.
"""

from __future__ import annotations

from collections.abc import Callable
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
from typing import Protocol

from .diagnostics import redact_output
from .models import CommandProfile, ExecutionLimits, SandboxError, SandboxResult
from .policy import command_argv


_SANDBOX_IMAGE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}@sha256:[0-9a-f]{64}\Z")
_JOB_ID_RE = re.compile(r"[0-9a-f]{32}\Z")


class SandboxRunner(Protocol):
    def run(
        self,
        *,
        workspace: Path,
        job_id: str,
        attempt: int,
        profile: CommandProfile,
        cancellation_check: Callable[[], bool],
        timeout_seconds: float | None = None,
    ) -> SandboxResult: ...

    def terminate_attempt(self, job_id: str, attempt: int) -> bool: ...


class DockerSandboxRunner:
    """Execute allow-listed commands in a disposable constrained container."""

    def __init__(
        self,
        sandbox_root: str | Path,
        *,
        limits: ExecutionLimits | None = None,
        docker_binary: str = "docker",
        image: str | None = None,
        docker_host: str | None = None,
    ) -> None:
        if os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() == 0:
            raise SandboxError("The isolated build worker must run as a non-root POSIX user.")
        root = Path(sandbox_root).expanduser()
        if not root.is_absolute() or not root.exists() or root.is_symlink() or not root.is_dir():
            raise SandboxError("Sandbox root must be an existing operator-controlled directory.")
        self.sandbox_root = root.resolve(strict=True)
        self.limits = limits or ExecutionLimits()
        if not isinstance(docker_binary, str) or not docker_binary or any(char in docker_binary for char in "\r\n\x00"):
            raise SandboxError("Docker executable configuration is invalid.")
        selected_image = image or os.environ.get("AI_EARN_DEV_SANDBOX_IMAGE")
        if not isinstance(selected_image, str) or _SANDBOX_IMAGE_RE.fullmatch(selected_image) is None:
            raise SandboxError("Sandbox image must be configured by an immutable SHA-256 digest.")
        selected_host = docker_host or os.environ.get("AI_EARN_DEV_DOCKER_HOST")
        if (
            not isinstance(selected_host, str)
            or not selected_host.startswith("unix://")
            or any(char in selected_host for char in ",\r\n\x00")
        ):
            raise SandboxError("A dedicated rootless builder Unix socket is required.")
        socket_path = Path(selected_host.removeprefix("unix://"))
        runtime_dir = Path("/run/user") / str(os.geteuid())
        if (
            not socket_path.is_absolute()
            or ".." in socket_path.parts
            or socket_path == runtime_dir
            or not socket_path.is_relative_to(runtime_dir)
        ):
            raise SandboxError("Docker socket must be under this worker's rootless runtime directory.")
        if socket_path.resolve(strict=False) != socket_path:
            raise SandboxError("Docker socket path must not traverse symlinks.")
        self.docker_binary = docker_binary
        self.image = selected_image
        self.docker_host = f"unix://{socket_path}"
        self._control_home = Path(tempfile.mkdtemp(prefix="ai-earn-build-control-"))
        os.chmod(self._control_home, 0o700)
        self._docker_config = self._control_home / ".docker"
        self._docker_config.mkdir(mode=0o700)

    def close(self) -> None:
        shutil.rmtree(self._control_home, ignore_errors=True)

    def _container_name(self, job_id: str, attempt: int) -> str:
        if not isinstance(job_id, str) or _JOB_ID_RE.fullmatch(job_id) is None:
            raise SandboxError("Invalid job identifier for sandbox container.")
        if type(attempt) is not int or not 1 <= attempt <= 100:
            raise SandboxError("Invalid attempt number for sandbox container.")
        return f"aie-dev-{job_id}-{attempt}"

    def command_argv(
        self,
        workspace: str | Path,
        job_id: str,
        attempt: int,
        profile: str | CommandProfile,
        timeout_seconds: float | None = None,
    ) -> list[str]:
        """Construct auditable Docker argv; no shell interpolation is involved."""
        name = self._container_name(job_id, attempt)
        stage = Path(workspace)
        if not stage.is_absolute() or stage.is_symlink() or not stage.is_dir():
            raise SandboxError("Build workspace must be an existing real directory.")
        resolved_stage = stage.resolve(strict=True)
        try:
            if os.path.commonpath((str(self.sandbox_root), str(resolved_stage))) != str(self.sandbox_root):
                raise SandboxError("Refusing to mount a workspace outside the sandbox root.")
        except ValueError as exc:
            raise SandboxError("Refusing to mount a workspace outside the sandbox root.") from exc
        if "," in str(resolved_stage) or "\n" in str(resolved_stage):
            raise SandboxError("Workspace path is incompatible with the Docker mount policy.")
        try:
            selected_profile = profile if isinstance(profile, CommandProfile) else CommandProfile(profile)
        except (TypeError, ValueError) as exc:
            raise SandboxError("Build commands must use an approved command profile.") from exc
        if timeout_seconds is None:
            command_timeout = float(self.limits.timeout_seconds)
        elif (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0.0 < float(timeout_seconds) <= self.limits.timeout_seconds
        ):
            raise SandboxError("Sandbox command timeout exceeds the configured limit.")
        else:
            command_timeout = float(timeout_seconds)
        argv = [
            self.docker_binary,
            "run",
            "--rm",
            "--pull=never",
            "--log-driver=none",
            "--init",
            "--name",
            name,
            "--label",
            "ai-earn.dev-engine=true",
            "--label",
            f"ai-earn.job={job_id}",
            "--label",
            f"ai-earn.attempt={attempt}",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--memory",
            f"{self.limits.memory_mb}m",
            "--memory-swap",
            f"{self.limits.memory_mb}m",
            "--cpus",
            f"{float(self.limits.cpu_count):g}",
            "--pids-limit",
            str(self.limits.pids_limit),
            "--ulimit",
            "nofile=256:256",
            "--ulimit",
            "core=0",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777",
            "--user",
            "10001:10001",
            "--workdir",
            "/workspace",
            "--mount",
            f"type=bind,src={resolved_stage},dst=/workspace,readonly",
            "--env",
            "HOME=/tmp",
            "--env",
            "PYTHONDONTWRITEBYTECODE=1",
            "--env",
            "PYTHONNOUSERSITE=1",
            "--env",
            "RUFF_CACHE_DIR=/tmp/ruff-cache",
            self.image,
            "/usr/bin/timeout",
            "--signal=TERM",
            "--kill-after=2s",
            f"{command_timeout:g}s",
            *command_argv(selected_profile),
        ]
        return argv

    def _minimal_env(self, docker_executable: str) -> dict[str, str]:
        """Do not forward application, cloud, provider, or user environment values."""
        executable_dir = str(Path(docker_executable).parent)
        environment = {
            "PATH": f"{executable_dir}:/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self._control_home),
            "DOCKER_CONFIG": str(self._docker_config),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        if self.docker_host is not None:
            environment["DOCKER_HOST"] = self.docker_host
        return environment

    def _validate_builder_socket(self) -> None:
        socket_path = Path(self.docker_host.removeprefix("unix://"))
        runtime_dir = Path("/run/user") / str(os.geteuid())
        try:
            runtime_stat = runtime_dir.lstat()
            metadata = socket_path.lstat()
        except OSError as exc:
            raise SandboxError("Dedicated rootless Docker socket is unavailable.") from exc
        if (
            not stat.S_ISDIR(runtime_stat.st_mode)
            or runtime_stat.st_uid != os.geteuid()
            or stat.S_IMODE(runtime_stat.st_mode) & 0o077
            or not stat.S_ISSOCK(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or stat.S_IMODE(metadata.st_mode) & 0o007
            or socket_path.resolve(strict=True) != socket_path
        ):
            raise SandboxError("Docker socket must be an owner-only socket for the non-root worker.")

    def _resolve_docker(self) -> str:
        self._validate_builder_socket()
        if os.path.sep in self.docker_binary:
            executable = Path(self.docker_binary)
            if executable.is_absolute() and executable.is_file() and os.access(executable, os.X_OK):
                return str(executable)
            raise SandboxError("Docker executable is unavailable to the isolated worker.")
        resolved = shutil.which(self.docker_binary, path="/usr/local/bin:/usr/bin:/bin")
        if resolved is None:
            raise SandboxError("Docker executable is unavailable to the isolated worker.")
        return resolved

    def _control(self, args: list[str], *, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
        executable = self._resolve_docker()
        try:
            return subprocess.run(
                [executable, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                shell=False,
                env=self._minimal_env(executable),
                close_fds=True,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SandboxError("Docker control request failed safely.") from exc

    def terminate_attempt(self, job_id: str, attempt: int) -> bool:
        self._container_name(job_id, attempt)
        filters = [
            "ps",
            "-aq",
            "--filter",
            "label=ai-earn.dev-engine=true",
            "--filter",
            f"label=ai-earn.job={job_id}",
            "--filter",
            f"label=ai-earn.attempt={attempt}",
        ]
        try:
            listing = self._control(filters, timeout=5.0)
            if listing.returncode != 0:
                return False
            for container_id in listing.stdout.splitlines()[:16]:
                if re.fullmatch(r"[0-9a-f]{12,64}", container_id):
                    self._control(["rm", "-f", container_id], timeout=10.0)
            remaining = self._control(filters, timeout=5.0)
            return remaining.returncode == 0 and not remaining.stdout.strip()
        except SandboxError:
            # Do not delete the mounted workspace if termination cannot be verified.
            return False

    @staticmethod
    def _stop_client(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is not None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except (OSError, ProcessLookupError):
            try:
                process.terminate()
            except OSError:
                pass
        try:
            process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (OSError, ProcessLookupError):
                try:
                    process.kill()
                except OSError:
                    pass
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass

    def run(
        self,
        *,
        workspace: Path,
        job_id: str,
        attempt: int,
        profile: CommandProfile,
        cancellation_check: Callable[[], bool],
        timeout_seconds: float | None = None,
    ) -> SandboxResult:
        if os.name != "posix":
            raise SandboxError("Docker sandbox execution is supported only by the isolated Linux worker.")
        if not isinstance(profile, CommandProfile):
            raise SandboxError("Build commands must use an approved command profile.")
        if timeout_seconds is None:
            execution_timeout = float(self.limits.timeout_seconds)
        elif (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0.0 < float(timeout_seconds) <= self.limits.timeout_seconds
        ):
            raise SandboxError("Sandbox command timeout exceeds the configured limit.")
        else:
            execution_timeout = float(timeout_seconds)
        argv = self.command_argv(workspace, job_id, attempt, profile, timeout_seconds=execution_timeout)
        executable = self._resolve_docker()
        argv[0] = executable
        output = bytearray()
        output_lock = threading.Lock()
        output_limit_hit = threading.Event()
        reader_error: list[OSError] = []
        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                shell=False,
                env=self._minimal_env(executable),
                close_fds=True,
                start_new_session=True,
                bufsize=0,
            )
        except OSError as exc:
            raise SandboxError("Docker sandbox process could not be started.") from exc
        stream = process.stdout
        if stream is None:
            self.terminate_attempt(job_id, attempt)
            self._stop_client(process)
            raise SandboxError("Docker sandbox output stream could not be read.")

        def drain_output() -> None:
            try:
                while True:
                    chunk = stream.read(8192)
                    if not chunk:
                        return
                    with output_lock:
                        room = self.limits.max_output_bytes - len(output)
                        if room > 0:
                            output.extend(chunk[:room])
                        if len(chunk) > room:
                            output_limit_hit.set()
            except OSError as exc:
                reader_error.append(exc)

        reader = threading.Thread(target=drain_output, name=f"build-log-{job_id[:8]}", daemon=True)
        start = time.monotonic()
        reader.start()
        timed_out = False
        cancelled = False
        while process.poll() is None:
            try:
                if cancellation_check():
                    cancelled = True
                    self.terminate_attempt(job_id, attempt)
                    self._stop_client(process)
                    break
            except Exception:
                self.terminate_attempt(job_id, attempt)
                self._stop_client(process)
                raise SandboxError("Build cancellation status could not be verified.")
            if output_limit_hit.is_set():
                self.terminate_attempt(job_id, attempt)
                self._stop_client(process)
                break
            if time.monotonic() - start >= execution_timeout:
                timed_out = True
                self.terminate_attempt(job_id, attempt)
                self._stop_client(process)
                break
            time.sleep(0.05)
        try:
            process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            self.terminate_attempt(job_id, attempt)
            self._stop_client(process)
        reader.join(timeout=2.0)
        with output_lock:
            raw_output = bytes(output)
        decoded = raw_output.decode("utf-8", errors="replace")
        safe_output = redact_output(decoded, maximum=self.limits.max_output_bytes)
        if reader_error:
            safe_output += "\n[output stream was interrupted]"
        exit_code = process.returncode
        infra_error = not cancelled and not timed_out and not output_limit_hit.is_set() and exit_code == 125
        return SandboxResult(
            profile=profile,
            exit_code=exit_code,
            output=safe_output,
            duration_seconds=time.monotonic() - start,
            timed_out=timed_out,
            cancelled=cancelled,
            output_truncated=output_limit_hit.is_set(),
            resource_exhausted=output_limit_hit.is_set() or exit_code in {137, 143} and not timed_out and not cancelled,
            infrastructure_error=infra_error,
        )
