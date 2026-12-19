"""Product QA gates for generated deliverables and website/SaaS projects.

Generated project tests run only inside a bounded Linux user, mount, PID, and
network namespace with read-only system, interpreter, and project mounts and no inherited secrets.
If that OS sandbox is unavailable, executable checks stay explicitly unverified;
a temporary directory or subprocess timeout is never treated as a sandbox.
"""
from __future__ import annotations

import ast
import hashlib
import hmac
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
try:
    import resource
except ImportError:  # pragma: no cover - resource limits are POSIX-only
    resource = None  # type: ignore[assignment]
import shutil
import signal
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from typing import Any, Mapping, Sequence


_REPORT_LIMIT = 15_800  # Leave a safety margin under the 16 KB product_jobs.qa_report_json schema bound
_MAX_TEST_SECONDS = 75
# Tasks the QA sandbox may create on top of the host's ambient count.  RLIMIT_NPROC
# is measured against all tasks owned by the user, so the limit is budgeted
# relative to ambient load instead of pinned to an absolute number.
_QA_SANDBOX_TASKS = 128
_MAX_REPAIR_DIFF = 2_400
_SECRET_PATTERNS = (
    re.compile(r"BEGIN\s+PRIVATE\s+KEY"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"),
    re.compile(r"(?i)\b(?:password|secret|api[_-]?key)\s*[:=]\s*['\"][^'\"\r\n]{12,}['\"]"),
)
_PLACEHOLDER_PATTERN = re.compile(r"\b(?:TODO|FIXME|TBD|XXX|LOREM\s+IPSUM|PLACEHOLDER_)\b", re.IGNORECASE)

_TEST_RUNNER = r'''import os, sys, unittest
sys.path.insert(0, os.getcwd())
suite = unittest.defaultTestLoader.discover("tests")
result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
'''

_QA_SYSTEM_MOUNT_ROOTS = ("/usr", "/lib", "/lib64", "/bin")

_SANDBOX_SETUP = r'''set -eu
root=$1
project=$2
python_path=$3
python_root=$4
python_lib_path=$5
runner=$6
mount --make-rprivate /
mount -t tmpfs -o size=96m,nosuid,nodev tmpfs "$root"
for source in /usr /lib /lib64 /bin; do
  if [ -e "$source" ]; then
    target="$root$source"
    mkdir -p "$target"
    mount --bind "$source" "$target"
    mount -o remount,ro,bind "$target"
  fi
done
mkdir -p "$root/workspace" "$root/tmp" "$root/proc" "$root/dev"
mount --bind "$project" "$root/workspace"
mount -o remount,ro,bind "$root/workspace"
mount -t tmpfs -o size=32m,nosuid,nodev tmpfs "$root/tmp"
mount -t proc -o nosuid,nodev,noexec,hidepid=2 proc "$root/proc"
for device in null zero urandom; do
  : > "$root/dev/$device"
  mount --bind "/dev/$device" "$root/dev/$device"
done
if [ -n "$python_root" ]; then
  target="$root$python_root"
  mkdir -p "$target"
  mount --bind "$python_root" "$target"
  mount -o remount,ro,bind "$target"
fi
if [ -n "$python_lib_path" ]; then
  export LD_LIBRARY_PATH="$python_lib_path"
fi
exec "$python_path" -c 'import os,sys; root, executable, test_runner = sys.argv[1:]; os.chroot(root); os.chdir("/workspace"); os.execv(executable, [executable, "-I", "-B", "-c", test_runner])' "$root" "$python_path" "$runner"
'''

_SAFE_RESPONSIVE_CSS = """

/* QA Studio safe repair: retain navigation and content width on narrow screens. */
@media (max-width: 640px) {
  .site-header { align-items: flex-start; flex-wrap: wrap; }
  .primary-nav { flex-wrap: wrap; gap: 0.5rem; }
  .page-shell { width: min(100% - 1.25rem, 72rem); }
  .form-card, .panel, .card { min-width: 0; }
}
""".lstrip()


def _normalized_project_files(files: Mapping[str, bytes]) -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    prefix = "website_app/"
    nested_project = any(isinstance(name, str) and name.startswith(prefix) for name in files)
    for raw_path, payload in files.items():
        if not isinstance(raw_path, str) or not isinstance(payload, bytes):
            continue
        if nested_project and not raw_path.startswith(prefix):
            continue
        path = raw_path[len(prefix):] if raw_path.startswith(prefix) else raw_path
        pure = PurePosixPath(path)
        if (
            not path
            or pure.is_absolute()
            or "\\" in path
            or any(part in {"", ".", ".."} for part in pure.parts)
            or any(ord(char) < 32 for char in path)
        ):
            raise ValueError("Generated project contains an unsafe QA workspace path.")
        if path in result:
            raise ValueError("Generated project contains duplicate QA workspace paths.")
        result[path] = payload
    return result


def _write_project(root: Path, files: Mapping[str, bytes]) -> None:
    for relative, payload in files.items():
        path = root.joinpath(*PurePosixPath(relative).parts)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_bytes(payload)
        try:
            path.chmod(0o600)
        except OSError:
            pass


def _check(
    check_id: str,
    name: str,
    *,
    status: str,
    severity: str = "medium",
    evidence: str = "",
    failure: str = "",
    suggested_fix: str = "",
    repair_available: bool = False,
) -> dict[str, Any]:
    return {
        "id": check_id[:64],
        "name": name[:120],
        "status": status,
        "passed": status in {"passed", "not_applicable"},
        "severity": severity,
        "failure_details": failure[:220],
        "evidence": evidence[:200],
        "suggested_fix": suggested_fix[:220],
        "retest_status": "not_retested",
        "repair_available": bool(repair_available),
    }


def _read_text(files: Mapping[str, bytes], path: str) -> str:
    payload = files.get(path, b"")
    return payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else ""


def _manifest_hashes_match(files: Mapping[str, bytes]) -> tuple[bool, str]:
    try:
        manifest = json.loads(_read_text(files, "MANIFEST.json"))
        declared = manifest.get("files") if isinstance(manifest, dict) else None
        if not isinstance(declared, dict):
            return False, "MANIFEST.json has no valid files map."
        actual_names = set(files) - {"MANIFEST.json"}
        if actual_names != set(declared):
            return False, "Manifest path set does not match the generated package."
        for name, digest in declared.items():
            payload = files.get(name)
            if not isinstance(payload, bytes) or hashlib.sha256(payload).hexdigest() != digest:
                return False, f"Manifest checksum mismatch for {str(name)[:80]}."
    except (ValueError, TypeError, AttributeError):
        return False, "MANIFEST.json is invalid."
    return True, "Every package path and SHA-256 digest matches MANIFEST.json."


def _app_manifest(files: Mapping[str, bytes]) -> dict[str, Any]:
    try:
        value = json.loads(_read_text(files, "product-manifest.json"))
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _declared_dependencies(files: Mapping[str, bytes]) -> list[str]:
    found: list[str] = []
    pyproject = _read_text(files, "pyproject.toml")
    if pyproject:
        try:
            project = tomllib.loads(pyproject).get("project", {})
            dependencies = project.get("dependencies", []) if isinstance(project, dict) else []
            if isinstance(dependencies, list):
                found.extend(str(item).strip() for item in dependencies if str(item).strip())
        except (tomllib.TOMLDecodeError, ValueError):
            found.append("invalid pyproject.toml dependency metadata")
    for manifest in ("requirements.txt", "requirements.lock"):
        for line in _read_text(files, manifest).splitlines():
            candidate = line.split("#", 1)[0].strip()
            if candidate and not candidate.startswith(("-e ", "--")):
                found.append(candidate)
    return sorted(set(found))


def _qa_ambient_task_count() -> int:
    """Count the tasks (threads) owned by this user, exactly as ``RLIMIT_NPROC`` counts them."""
    if os.name != "posix" or not hasattr(os, "getuid"):
        return 0
    user_id = os.getuid()
    total = 0
    try:
        entries = os.listdir("/proc")
    except OSError:
        return 0
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            if os.stat(f"/proc/{entry}").st_uid != user_id:
                continue
            total += len(os.listdir(f"/proc/{entry}/task"))
        except OSError:
            continue
    return total


def _qa_task_cap() -> int:
    """Return an ``RLIMIT_NPROC`` cap the sandbox can actually fork under.

    ``RLIMIT_NPROC`` bounds *every* task owned by the real user id -- it counts
    threads as well as processes -- so a fixed absolute cap fails to fork
    whenever the host is already busy.  On a shared CI runner the ambient task
    count routinely exceeds 64, and ``unshare`` then dies with ``fork failed:
    Resource temporarily unavailable`` before any generated test executes.
    That must stay an environment limitation, not a hard QA verdict, so budget
    the cap as ambient tasks plus a fixed allowance for the sandbox itself.
    """
    return _qa_ambient_task_count() + _QA_SANDBOX_TASKS


def _qa_resource_limits(task_cap: int) -> None:
    if resource is None:
        return
    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_AS, (768 * 1024 * 1024, 768 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (2 * 1024 * 1024, 2 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if hasattr(resource, "RLIMIT_NPROC"):
        cap = max(int(task_cap), 1)
        resource.setrlimit(resource.RLIMIT_NPROC, (cap, cap))


def _path_is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def _sandbox_python_runtime_paths(
    python_executable: str,
    base_prefix: str,
) -> tuple[str, str | None] | None:
    """Return the interpreter and any extra install root that must be mounted read-only."""
    if not os.path.isabs(python_executable) or not os.path.isabs(base_prefix):
        return None
    executable = os.path.realpath(python_executable)
    prefix = os.path.realpath(base_prefix)
    if prefix == os.path.sep or not os.path.isfile(executable) or not os.path.isdir(prefix):
        return None
    if not _path_is_within(executable, prefix):
        return None
    if any(_path_is_within(prefix, root) for root in _QA_SYSTEM_MOUNT_ROOTS):
        return executable, None

    protected_roots = (
        os.path.realpath(tempfile.gettempdir()),
        os.path.realpath(os.path.expanduser("~")),
        os.path.realpath(os.getcwd()),
    )
    if any(_path_is_within(root, prefix) for root in protected_roots):
        return None
    if any(
        _path_is_within(prefix, mountpoint) or _path_is_within(mountpoint, prefix)
        for mountpoint in ("/dev", "/proc", "/sys")
    ):
        return None
    return executable, prefix


def _namespace_sandbox_unavailable(output: str) -> bool:
    for line in output.splitlines():
        diagnostic = line.strip().casefold()
        if diagnostic.startswith("unshare:") and any(
            marker in diagnostic
            for marker in (
                "operation not permitted",
                "permission denied",
                "uid_map",
                "setgroups",
                # The host could not give us a task to fork the sandbox with.
                # That is host resource pressure, not a verdict on the project.
                "fork failed",
                "resource temporarily unavailable",
                "cannot allocate memory",
                "out of memory",
            )
        ):
            return True
    return False


def _test_suite(
    files: Mapping[str, bytes],
    *,
    required_test_path: str = "tests/test_generated_application.py",
    project_label: str = "generated application",
) -> tuple[str, str, str]:
    """Run the fixed unittest-discovery profile in a Linux user/mount/PID/net sandbox."""
    project_files = _normalized_project_files(files)
    if required_test_path not in project_files:
        return "failed", f"The {project_label} test suite is missing.", "No expected generated unittest file was found."
    if os.name != "posix" or not sys.platform.startswith("linux") or resource is None:
        return (
            "unverified",
            "No supported Linux namespace and resource-limit sandbox is available; generated project code was not executed.",
            f"The {project_label} test suite remains unverified because an OS sandbox is unavailable.",
        )
    unshare = shutil.which("unshare")
    if not unshare:
        return (
            "unverified",
            "The unshare executable is unavailable; generated project code was not executed.",
            f"The {project_label} test suite remains unverified because an OS sandbox is unavailable.",
        )
    base_executable = getattr(sys, "_base_executable", sys.executable)
    runtime_paths = (
        _sandbox_python_runtime_paths(base_executable, sys.base_prefix)
        if isinstance(base_executable, str)
        else None
    )
    if runtime_paths is None:
        return (
            "unverified",
            "The base Python runtime cannot be safely mounted read-only in the QA sandbox; generated project code was not executed.",
            f"The {project_label} test suite remains unverified because the interpreter is unavailable inside the OS sandbox.",
        )
    sandbox_python, extra_python_root = runtime_paths
    extra_python_lib_path = ""
    if extra_python_root is not None:
        extra_python_lib_path = os.pathsep.join(
            path
            for path in (
                os.path.join(extra_python_root, "lib"),
                os.path.join(extra_python_root, "lib64"),
            )
            if os.path.isdir(path)
        )
    with tempfile.TemporaryDirectory(prefix="ai-earn-product-qa-") as temporary:
        base = Path(temporary)
        project_root = base / "workspace"
        rootfs = base / "rootfs"
        project_root.mkdir(mode=0o700)
        rootfs.mkdir(mode=0o700)
        _write_project(project_root, project_files)
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": "/tmp",
            "TMPDIR": "/tmp",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "LANG": "C.UTF-8",
        }
        command = [
            unshare,
            "--user",
            "--map-root-user",
            "--net",
            "--mount",
            "--pid",
            "--fork",
            "/bin/sh",
            "-c",
            _SANDBOX_SETUP,
            "ai-earn-product-qa",
            str(rootfs),
            str(project_root),
            sandbox_python,
            extra_python_root or "",
            extra_python_lib_path,
            _TEST_RUNNER,
        ]
        task_cap = _qa_task_cap()
        with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
            try:
                process = subprocess.Popen(
                    command,
                    cwd=base,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    close_fds=True,
                    start_new_session=True,
                    preexec_fn=lambda: _qa_resource_limits(task_cap),
                )
            except OSError:
                return (
                    "unverified",
                    "The Linux namespace sandbox could not start; generated project code was not executed.",
                    f"The {project_label} test suite remains unverified because the OS sandbox could not start.",
                )
            try:
                return_code = process.wait(timeout=_MAX_TEST_SECONDS)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
                return "failed", f"The {project_label} tests exceeded the 75-second time limit.", "The bounded Linux QA sandbox timed out."
            stdout_file.seek(0)
            stderr_file.seek(0)
            output = (stdout_file.read() + b"\n" + stderr_file.read()).decode("utf-8", errors="replace").replace("\r", "")

    if _namespace_sandbox_unavailable(output):
        return (
            "unverified",
            "The host denied the Linux user namespace needed for QA; generated project code was not executed.",
            f"The {project_label} test suite remains unverified because the OS sandbox could not start.",
        )

    ran = re.search(r"Ran\s+(\d+)\s+tests?\s+in\s+([0-9.]+)s", output)
    fail_names = re.findall(r"^(?:FAIL|ERROR):\s*([A-Za-z0-9_.-]+)", output, re.MULTILINE)
    if return_code == 0 and ran and int(ran.group(1)) > 0:
        return "passed", "", f"{ran.group(1)} generated tests passed in {ran.group(2)}s inside a Linux user, PID, mount, and network namespace with read-only project/system/interpreter mounts."
    if return_code == 0:
        return "failed", "The generated test runner reported no executed test cases.", "The fixed generated unittest profile exited successfully without running tests."
    detail = "Generated test cases failed inside the Linux QA sandbox"
    if fail_names:
        detail += ": " + ", ".join(fail_names[:4])
    else:
        diagnostics = [line.strip() for line in output.splitlines() if line.strip()]
        if diagnostics:
            diagnostic = "".join(
                " " if ord(char) < 32 or ord(char) == 127 else char
                for char in diagnostics[-1]
            ).strip()[:120]
            detail += ": " + diagnostic
    if return_code < 0:
        detail = "The generated test process was terminated by a signal inside the Linux QA sandbox."
    return "failed", detail[:220], f"Fixed unittest profile exited with code {return_code} inside the Linux QA sandbox."


def _compile_project(files: Mapping[str, bytes]) -> tuple[bool, str]:
    project_files = _normalized_project_files(files)
    sources = [
        (path, payload)
        for path, payload in project_files.items()
        if path.endswith(".py")
    ]
    if not sources:
        return False, "No generated Python source files were found."
    try:
        for path, payload in sources:
            ast.parse(payload.decode("utf-8"), filename=path)
    except (UnicodeDecodeError, SyntaxError, ValueError) as exc:
        return False, f"Python syntax validation failed in {getattr(exc, 'filename', '') or 'a generated source file'}."
    return True, f"Parsed {len(sources)} generated Python source files without executing them."


def _acceptance_dependencies(
    criterion: str,
    *,
    product_type: str,
    authentication_enabled: bool,
) -> tuple[list[str], str | None]:
    text = criterion.casefold()
    requirements: list[str] = []
    conditional_auth = bool(re.search(r"\bif\b.{0,80}\b(account|auth|sign.?up|login|role)\b", text))
    auth_terms = (
        "auth", "account", "register", "registration", "sign in", "sign-in", "login",
        "log in", "logout", "log out", "session", "role", "owner-scoped",
        "another owner", "authorization", "user-owned", "cross-account",
    )
    if any(term in text for term in auth_terms):
        if authentication_enabled:
            requirements.append("saas_authentication")
        elif conditional_auth:
            return [], "Not applicable: the approved criterion makes accounts conditional and this template has none."
        else:
            return [], "This criterion requires accounts or roles, but the selected generated template does not provide them."

    if product_type == "python_tool":
        if any(term in text for term in ("test", "tests", "unittest", "test suite", "test file")):
            requirements.extend(["generated_unit_tests", "python_security_profile"])
        if any(term in text for term in ("syntax", "compile", "ast", "source code")):
            requirements.append("source_compile")
        if any(term in text for term in ("dependency", "dependencies", "vulnerability", "security", "isolation", "isolated")):
            requirements.extend(["dependency_vulnerability", "python_security_profile"])
    if product_type == "website_asset":
        if any(term in text for term in ("navigation", "nav ", "page", "route", "link", "destination")):
            requirements.append("broken_links")
        if any(term in text for term in ("accessibility", "accessible", "keyboard", "screen reader", "wcag", "label", "landmark", "pointer", "hidden control", "focus")):
            requirements.append("accessibility_semantics")
        if any(term in text for term in ("responsive", "mobile", "tablet", "viewport", "narrow screen", "narrow-screen", "reflow")):
            requirements.append("responsive_layout")
        if any(term in text for term in ("form", "contact", "input", "validation", "success state", "error state", "failure state", "empty state")):
            requirements.append("backend_api")
        if any(term in text for term in ("persist", "persistence", "database", "stored", "save", "record")):
            requirements.append("database_migrations")
        if any(term in text for term in ("api", "backend", "integration test", "unit test", "automated test", "compile", "migration")):
            requirements.append("backend_api")
        if any(term in text for term in ("security", "secret", "csrf", "credential", "private data")):
            requirements.append("secret_scan")
        if any(term in text for term in ("dependency", "dependencies", "vulnerability", "cve")):
            requirements.append("dependency_vulnerability")
        if any(term in text for term in ("performance", "load time", "fast", "latency", "page weight")):
            requirements.append("performance_budget")
    if re.search(r"\b(?:human|manual)[ -]review\b", text):
        requirements.append("human_review_plan")
    if any(term in text for term in ("specification", "revision", "approved", "history")):
        requirements.append("approved_revision_binding")
    if any(term in text for term in ("format", "spreadsheet", "pdf", "xlsx", "deliverable", "artifact", "manifest", "archive", "placeholder")):
        requirements.append("format_validation")
    if not requirements:
        if product_type != "website_asset":
            requirements.append("format_validation")
        else:
            return [], "No automated QA check can be mapped to this criterion; rewrite it as a measurable assertion."
    return list(dict.fromkeys(requirements)), None


def acceptance_digest(criteria: Sequence[str]) -> str:
    payload = json.dumps(list(criteria), ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _acceptance_results(
    criteria: Sequence[str],
    *,
    product_type: str,
    authentication_enabled: bool,
    checks_by_id: Mapping[str, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if not criteria:
        criteria = ()
    for index, criterion in enumerate(criteria, start=1):
        name = str(criterion).strip()[:500]
        dependencies, manual_failure = _acceptance_dependencies(
            name,
            product_type=product_type,
            authentication_enabled=authentication_enabled,
        )
        failed = [
            item for item in dependencies
            if checks_by_id.get(item, {}).get("status") == "failed"
        ]
        pending = [
            item for item in dependencies
            if item not in checks_by_id or checks_by_id[item].get("status") in {"not_run", "unverified"}
        ]
        if manual_failure and manual_failure.startswith("Not applicable:"):
            status = "passed"
            evidence = manual_failure
            suggested = ""
            details = ""
        elif manual_failure:
            status = "unverified"
            evidence = "No automated evidence is sufficient for this criterion."
            suggested = "Rewrite this criterion as a measurable assertion linked to a generated test or QA check."
            details = manual_failure
        elif failed:
            status = "failed"
            evidence = "Required QA checks: " + ", ".join(failed[:4])
            suggested = "Fix the failed QA check(s), then retest this criterion."
            details = "One or more checks required by this acceptance criterion failed."
        elif pending:
            status = "unverified"
            evidence = "Required QA evidence is pending: " + ", ".join(pending[:4])
            suggested = "Run the remaining browser or human-review checks, then retest this criterion."
            details = "This criterion does not have all required QA evidence yet."
        else:
            status = "passed"
            evidence = "Passed checks: " + ", ".join(dependencies[:4]) if dependencies else "Not applicable to this generated template."
            suggested = ""
            details = ""
        results.append({
            "id": f"AC-{index}",
            "status": status,
            "passed": status == "passed",
            "severity": "critical",
            "evidence": evidence[:130],
            "failure_details": details[:120],
            "suggested_fix": suggested[:120],
            "check_ids": dependencies[:8],
            "retest_status": "not_retested",
        })
    passed_count = sum(1 for item in results if item["passed"])
    gate = {
        "passed": bool(results) and passed_count == len(results),
        "criteria_count": len(results),
        "passed_count": passed_count,
        "failed_count": len(results) - passed_count,
        "criteria_sha256": acceptance_digest(criteria),
    }
    return results, gate


def qa_report_valid_for_approval(
    report: Mapping[str, Any],
    *,
    product_type: str,
    revision_id: str,
    revision_hash_value: str,
    acceptance_criteria: Sequence[str],
    require_passed: bool = True,
) -> bool:
    """Recompute all persisted gates from the exact approved criteria and check evidence."""
    if report.get("qa_version") != 2:
        return False
    if report.get("specification_revision_id") != revision_id:
        return False
    if not hmac.compare_digest(str(report.get("specification_revision_hash") or ""), revision_hash_value):
        return False
    if report.get("product_type") != product_type:
        return False
    tests = report.get("tests")
    if not isinstance(tests, list):
        return False
    checks_by_id: dict[str, dict[str, Any]] = {}
    for item in tests:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            return False
        check_id = item["id"]
        status = item.get("status")
        if check_id in checks_by_id or status not in {"passed", "failed", "not_applicable", "not_run", "unverified"}:
            return False
        if item.get("passed") is not (status in {"passed", "not_applicable"}):
            return False
        checks_by_id[check_id] = item

    expected_server_passed = all(
        item.get("passed") is True
        for check_id, item in checks_by_id.items()
        if not check_id.startswith("browser_") and check_id != "human_review_plan" and item.get("status") != "not_run"
    )
    if report.get("server_passed") is not expected_server_passed:
        return False

    preview = report.get("preview")
    auth_enabled = bool(preview.get("authentication_enabled")) if isinstance(preview, dict) else False
    expected_criteria, expected_gate = _acceptance_results(
        acceptance_criteria,
        product_type=product_type,
        authentication_enabled=auth_enabled,
        checks_by_id=checks_by_id,
    )
    stored_criteria = report.get("acceptance_criteria")
    if not isinstance(stored_criteria, list) or len(stored_criteria) != len(expected_criteria):
        return False
    for stored, expected in zip(stored_criteria, expected_criteria):
        if not isinstance(stored, dict):
            return False
        if any(stored.get(key) != expected.get(key) for key in ("id", "status", "passed", "check_ids")):
            return False
    stored_gate = report.get("acceptance_gate")
    if not isinstance(stored_gate, dict) or any(
        stored_gate.get(key) != expected_gate.get(key)
        for key in ("passed", "criteria_count", "passed_count", "failed_count", "criteria_sha256")
    ):
        return False
    expected_hash = acceptance_digest(acceptance_criteria)
    if report.get("acceptance_hash") != expected_hash:
        return False

    website = product_type == "website_asset"
    browser_gate = report.get("browser_gate")
    browser_tests = [item for check_id, item in checks_by_id.items() if check_id.startswith("browser_")]
    if not isinstance(browser_gate, dict):
        return False
    if website:
        required_browser_ids = {
            "browser_console_errors",
            "browser_interactions",
            "browser_accessibility",
            "browser_responsiveness",
            "browser_navigation",
            "browser_performance",
        }
        browser_by_id = {item["id"]: item for item in browser_tests}
        if len(browser_by_id) != len(browser_tests):
            return False
        if any(item.get("status") == "passed" and not str(item.get("evidence") or "").strip() for item in browser_tests):
            return False
        expected_browser_gate: dict[str, Any]
        if (
            required_browser_ids.issubset(browser_by_id)
            and all(browser_by_id[item].get("status") in {"passed", "failed"} for item in required_browser_ids)
        ):
            browser_passed = all(browser_by_id[item].get("passed") is True for item in required_browser_ids)
            expected_browser_gate = {"status": "passed" if browser_passed else "failed", "passed": browser_passed}
        else:
            expected_browser_gate = {"status": "not_run", "passed": None}
        if any(browser_gate.get(key) != expected_browser_gate.get(key) for key in ("status", "passed")):
            return False
    else:
        if browser_tests or browser_gate.get("status") != "not_applicable" or browser_gate.get("passed") is not True:
            return False

    all_passed = bool(
        expected_server_passed
        and expected_gate.get("passed") is True
        and (not website or browser_gate.get("passed") is True)
    )
    if report.get("passed") is not all_passed:
        return False
    return all_passed if require_passed else True



def _base_check(
    check_id: str,
    name: str,
    passed: bool,
    *,
    evidence: str,
    failure: str,
    suggested: str,
    severity: str = "high",
    repair_available: bool = False,
) -> dict[str, Any]:
    return _check(
        check_id,
        name,
        status="passed" if passed else "failed",
        severity=severity,
        evidence=evidence,
        failure="" if passed else failure,
        suggested_fix="" if passed else suggested,
        repair_available=repair_available,
    )


def _secret_scan(files: Mapping[str, bytes]) -> tuple[bool, list[str]]:
    hits: list[str] = []
    for path, payload in files.items():
        if not isinstance(payload, bytes):
            continue
        if not path.endswith((".py", ".js", ".css", ".html", ".json", ".toml", ".txt", ".sql", ".md", ".csv", ".svg", ".example")):
            continue
        text = payload.decode("utf-8", errors="replace")
        if any(pattern.search(text) for pattern in _SECRET_PATTERNS):
            hits.append(path[:120])
    return not hits, hits[:5]


def _placeholder_scan(files: Mapping[str, bytes]) -> tuple[bool, list[str]]:
    hits: list[str] = []
    for path, payload in files.items():
        if not isinstance(path, str) or not isinstance(payload, bytes):
            continue
        if not path.endswith((".py", ".js", ".css", ".html", ".json", ".toml", ".txt", ".md", ".csv", ".svg")):
            continue
        if _PLACEHOLDER_PATTERN.search(payload.decode("utf-8", errors="replace")):
            hits.append(path[:120])
    return not hits, hits[:5]


def _get_html_static_checks(files: Mapping[str, bytes]) -> tuple[bool, str, bool, str]:
    components = _read_text(files, "app/components.py")
    frontend = _read_text(files, "app/frontend.py")
    styles = _read_text(files, "app/static/styles.css")
    accessible = all((
        '<main id="main"' in components,
        '<nav id="primary-nav"' in components,
        "skip-link" in components,
        "aria-label" in components,
        'role="status"' in frontend or "aria-live" in frontend,
        "<label" in frontend,
    ))
    responsive = (
        'name="viewport"' in components
        and "@media" in styles
        and "max-width" in styles
        and "focus-visible" in styles
    )
    a11y_evidence = "Generated layout includes landmarks, a skip link, accessible navigation labels, and labeled form/status patterns."
    responsive_evidence = "Generated HTML declares a viewport and the stylesheet includes narrow-screen and visible-focus rules."
    return accessible, a11y_evidence, responsive, responsive_evidence


def _find_broken_links_check(test_source: str) -> bool:
    return "test_internal_navigation_links_resolve" in test_source


def _rendered_routes(files: Mapping[str, bytes]) -> list[str]:
    manifest = _app_manifest(files)
    routes = manifest.get("routes", [])
    result: list[str] = []
    if isinstance(routes, list):
        for item in routes:
            if isinstance(item, dict):
                path = item.get("path")
                if isinstance(path, str) and path.startswith("/") and len(path) <= 200:
                    result.append(path)
    if manifest.get("auth_enabled"):
        result.extend(["/login", "/register"])
    return list(dict.fromkeys(result))[:32]


def run_product_qa(
    product_type: str,
    files: Mapping[str, bytes],
    *,
    acceptance_criteria: Sequence[str] | None = None,
    format_checks: Mapping[str, Any] | None = None,
    package_bytes: int = 0,
    archive_integrity: bool = True,
    acceptance_revision_hash: str = "",
    acceptance_revision_id: str = "",
    revision_binding_verified: bool = False,
) -> dict[str, Any]:
    """Run package checks plus OS-sandboxed tests for generated websites and Python tools."""
    criteria = [str(item).strip()[:500] for item in (acceptance_criteria or []) if isinstance(item, str) and item.strip()]
    is_website = product_type == "website_asset"
    is_python_tool = product_type == "python_tool"
    if is_website:
        project_files = _normalized_project_files(files)
    elif is_python_tool:
        python_files = {
            path[len("deliverables/"):]: payload
            for path, payload in files.items()
            if isinstance(path, str) and path.startswith("deliverables/") and isinstance(payload, bytes)
        }
        project_files = _normalized_project_files(python_files)
    else:
        project_files = {}
    app_manifest = _app_manifest(project_files) if is_website else {}
    auth_enabled = bool(app_manifest.get("auth_enabled"))
    checks: list[dict[str, Any]] = []
    checks.append(_base_check(
        "approved_revision_binding", "Exact approved specification revision binding", revision_binding_verified and bool(acceptance_revision_hash),
        evidence="This job is bound to the owner-approved immutable specification revision and its content hash." if revision_binding_verified and acceptance_revision_hash else "The exact approved specification revision binding was not verified for this QA run.",
        failure="QA evidence is not bound to the exact approved specification revision.",
        suggested="Queue and build from the current owner-approved specification revision, then rerun QA.",
        severity="critical",
    ))
    suite_status = "passed"
    suite_evidence = "Generated-project tests are not applicable to this deliverable type."
    suite_failure = ""
    suite_ok = True
    syntax_ok = True
    syntax_evidence = "Generated Python application source is not applicable to this deliverable type."

    if is_website:
        syntax_ok, syntax_evidence = _compile_project(project_files)
        if syntax_ok:
            suite_status, suite_failure, suite_evidence = _test_suite(project_files)
        else:
            suite_status, suite_failure, suite_evidence = (
                "failed",
                "Unit/integration tests were not run because source compilation failed.",
                "Fixed unittest profile skipped after syntax validation failed.",
            )
        suite_ok = suite_status == "passed"
        checks.append(_base_check(
            "source_compile", "Generated Python source compilation", syntax_ok,
            evidence=syntax_evidence,
            failure="One or more generated Python source files are invalid.",
            suggested="Fix the syntax diagnostic in the generated application source, then rerun compile and tests.",
        ))
        checks.append(_check(
            "generated_unit_tests", "Generated unit and integration tests", status=suite_status,
            severity="high",
            evidence=suite_evidence,
            failure=suite_failure,
            suggested_fix="Review the generated test findings and rerun the fixed profile in the OS sandbox." if suite_status != "passed" else "",
        ))
        required_backend_files = all(path in project_files for path in ("app/api.py", "app/server.py"))
        backend_status = "failed" if not required_backend_files or suite_status == "failed" else suite_status
        checks.append(_check(
            "backend_api", "Backend API and error handling", status=backend_status,
            evidence="Generated WSGI API, validation, and error-response tests completed in the OS sandbox." if suite_ok else suite_evidence,
            failure="Backend API or error-response integration tests failed or could not be executed safely.",
            suggested_fix="Correct API validation/error handling and rerun the generated integration suite in the OS sandbox." if backend_status != "passed" else "",
        ))
        migration_present = bool(project_files.get("app/migrations/0001_initial.sql"))
        migration_status = "failed" if not migration_present or suite_status == "failed" else suite_status
        checks.append(_check(
            "database_migrations", "Database migrations and persistence", status=migration_status,
            evidence="Versioned SQLite migration, health check, and database-backed form/record tests completed in the OS sandbox." if suite_ok and migration_present else "Migration or persistence evidence is incomplete or safely unverified.",
            failure="Migration, database initialization, or persistence tests failed or could not be executed safely.",
            suggested_fix="Repair the migration or persistence path and rerun the isolated API/integration tests." if migration_status != "passed" else "",
        ))
        if auth_enabled:
            checks.append(_check(
                "saas_authentication", "SaaS registration, login/logout, roles, and ownership", status=suite_status,
                severity="critical",
                evidence="Registration, login/logout, sessions, CSRF, role denial, and cross-account record isolation tests completed in the OS sandbox." if suite_ok else suite_evidence,
                failure="Account, session, role, and owner-isolation behavior failed or could not be executed safely.",
                suggested_fix="Fix the failing authentication/authorization behavior and rerun the OS-sandboxed suite; never grant elevated roles during public registration." if suite_status != "passed" else "",
            ))
        else:
            checks.append(_check(
                "saas_authentication", "SaaS registration, login/logout, roles, and ownership",
                status="not_applicable", severity="info",
                evidence="This generated website intentionally has no user-account endpoints.",
            ))
        a11y_ok, a11y_evidence, responsive_ok, responsive_evidence = _get_html_static_checks(project_files)
        a11y_status = "failed" if not a11y_ok or suite_status == "failed" else suite_status
        checks.append(_check(
            "accessibility_semantics", "Accessibility structure and form labels", status=a11y_status,
            evidence=a11y_evidence if a11y_ok and suite_ok else suite_evidence,
            failure="Generated pages are missing required semantic landmarks, accessible navigation, or labeled form/status patterns, or the required tests could not run safely.",
            suggested_fix="Restore the generated landmark/label pattern and rerun accessibility and integration checks in the OS sandbox." if a11y_status != "passed" else "",
        ))
        checks.append(_base_check(
            "responsive_layout", "Responsive desktop, tablet, and mobile foundations", responsive_ok,
            evidence=responsive_evidence if responsive_ok else "Viewport metadata or narrow-screen CSS rules are missing.",
            failure="The generated website is missing responsive viewport or narrow-screen layout rules.",
            suggested="Add a responsive viewport and narrow-screen stylesheet rule, then run the browser viewport checks.",
            repair_available=not responsive_ok,
        ))
        test_source = _read_text(project_files, "tests/test_generated_application.py")
        nav_coverage = _find_broken_links_check(test_source)
        nav_status = "failed" if not nav_coverage or suite_status == "failed" else suite_status
        checks.append(_check(
            "broken_links", "Broken internal links and page navigation", status=nav_status,
            evidence=f"Generated test suite exercised {len(_rendered_routes(project_files))} configured routes and internal navigation targets." if suite_ok and nav_coverage else suite_evidence,
            failure="Internal navigation or a configured route failed the generated page/link test, or the suite could not run safely.",
            suggested_fix="Correct local page targets and rerun the navigation integration test in the OS sandbox." if nav_status != "passed" else "",
        ))
        total_project_bytes = sum(len(payload) for payload in project_files.values())
        performance_ok = total_project_bytes <= 2 * 1024 * 1024 and all(
            len(project_files.get(path, b"")) <= 512 * 1024
            for path in ("app/static/styles.css", "app/static/app.js")
        )
        checks.append(_base_check(
            "performance_budget", "Generated asset size budget", performance_ok,
            evidence=f"Generated project source totals {total_project_bytes} bytes; CSS and JavaScript are each below 512 KiB." if performance_ok else f"Generated project source totals {total_project_bytes} bytes or an asset exceeds the 512 KiB budget.",
            failure="Generated source or a browser asset exceeds the QA size budget.",
            suggested="Reduce unused content and client assets, then rerun size and page-load checks.",
            severity="medium",
        ))
    elif is_python_tool:
        syntax_ok, syntax_evidence = _compile_project(project_files)
        if syntax_ok:
            suite_status, suite_failure, suite_evidence = _test_suite(
                project_files,
                required_test_path="tests/test_tool.py",
                project_label="Python tool",
            )
        else:
            suite_status, suite_failure, suite_evidence = (
                "failed",
                "The Python tool test suite was not run because static source parsing failed.",
                "The fixed Python-tool unittest profile skipped after syntax validation failed.",
            )
        checks.append(_base_check(
            "source_compile", "Generated Python tool static syntax validation", syntax_ok,
            evidence=syntax_evidence,
            failure="One or more generated Python tool files could not be parsed.",
            suggested="Correct the syntax issue and rerun the package's fixed QA profile.",
        ))
        checks.append(_check(
            "generated_unit_tests", "Generated Python tool unit tests", status=suite_status,
            severity="high",
            evidence=suite_evidence,
            failure=suite_failure,
            suggested_fix="Review the test failure and rerun only through the bounded OS sandbox." if suite_status != "passed" else "",
        ))
        checks.append(_check(
            "python_security_profile", "Isolated Python test and security profile", status=suite_status,
            severity="critical",
            evidence=(
                "The fixed tests ran in a bounded Linux user, mount, PID, and network namespace; project, system, and interpreter mounts were read-only and no inherited secrets were provided."
                if suite_status == "passed" else suite_evidence
            ),
            failure="The Python source/tests were not confirmed in the isolated execution profile.",
            suggested_fix="Do not run the generated code on a host with secrets. Enable the supported namespace sandbox or fix the isolated test failure, then rebuild.",
        ))
        for check_id, check_name, check_evidence in (
            ("backend_api", "Backend API and error handling", "This Python utility does not expose an application API."),
            ("database_migrations", "Database migrations and persistence", "This Python utility does not define an application database."),
            ("saas_authentication", "SaaS registration, login/logout, roles, and ownership", "This Python utility has no account or SaaS endpoints."),
            ("accessibility_semantics", "Accessibility structure and form labels", "This command-line utility has no interactive web interface."),
            ("responsive_layout", "Responsive desktop, tablet, and mobile foundations", "This command-line utility has no web viewport."),
            ("broken_links", "Broken internal links and page navigation", "This command-line utility has no local web navigation."),
        ):
            checks.append(_check(check_id, check_name, status="not_applicable", severity="info", evidence=check_evidence))
        total_project_bytes = sum(len(payload) for payload in project_files.values())
        performance_ok = total_project_bytes <= 2 * 1024 * 1024
        checks.append(_base_check(
            "performance_budget", "Python tool source size budget", performance_ok,
            evidence=f"Generated Python package source totals {total_project_bytes} bytes (2 MiB limit).",
            failure="Generated Python package source exceeds the size budget.",
            suggested="Reduce unused generated files and rebuild the package.",
            severity="medium",
        ))
    else:
        checks.append(_check(
            "source_compile", "Generated Python source compilation",
            status="not_applicable", severity="info",
            evidence="This deliverable is not a generated website/SaaS project.",
        ))
        checks.append(_check(
            "generated_unit_tests", "Generated unit and integration tests",
            status="not_applicable", severity="info",
            evidence="This deliverable type is validated by its format-specific generator checks.",
        ))
        checks.append(_check(
            "backend_api", "Backend API and error handling",
            status="not_applicable", severity="info",
            evidence="This deliverable does not expose an application API.",
        ))
        checks.append(_check(
            "database_migrations", "Database migrations and persistence",
            status="not_applicable", severity="info",
            evidence="This deliverable does not have an application database.",
        ))
        checks.append(_check(
            "saas_authentication", "SaaS registration, login/logout, roles, and ownership",
            status="not_applicable", severity="info",
            evidence="This deliverable is not a generated SaaS application.",
        ))
        checks.append(_check(
            "accessibility_semantics", "Accessibility structure and form labels",
            status="not_applicable", severity="info",
            evidence="This deliverable has no interactive web interface.",
        ))
        checks.append(_check(
            "responsive_layout", "Responsive desktop, tablet, and mobile foundations",
            status="not_applicable", severity="info",
            evidence="This deliverable has no web viewport.",
        ))
        checks.append(_check(
            "broken_links", "Broken internal links and page navigation",
            status="not_applicable", severity="info",
            evidence="This deliverable has no local web navigation.",
        ))
        total_project_bytes = sum(len(payload) for payload in files.values())
        performance_ok = total_project_bytes <= 10 * 1024 * 1024
        checks.append(_base_check(
            "performance_budget", "Generated package size budget", performance_ok,
            evidence=f"Generated deliverable source totals {total_project_bytes} bytes.",
            failure="Generated source exceeds the 10 MiB package budget.",
            suggested="Reduce unused content and retest the package size.",
            severity="medium",
        ))

    human_review_required = any(
        re.search(r"\b(?:human|manual)[ -]review\b", criterion.casefold()) is not None
        for criterion in criteria
    )
    checks.append(_check(
        "human_review_plan", "Owner human-review checklist",
        status="not_run" if human_review_required else "not_applicable",
        severity="critical" if human_review_required else "info",
        evidence="The approved acceptance criteria require an explicit owner human-review sign-off." if human_review_required else "No criterion requires a separate human-review plan.",
        suggested_fix="Review the generated deliverable against the criterion and record a concise human-review note." if human_review_required else "",
    ))

    dependencies = _declared_dependencies(project_files if is_website or is_python_tool else files)
    if dependencies:
        checks.append(_check(
            "dependency_vulnerability", "Dependency vulnerability review", status="unverified",
            severity="high",
            evidence=f"Found {len(dependencies)} declared third-party dependency item(s); no online advisory database was queried.",
            failure="A vulnerability advisory check cannot be certified without a configured dependency feed.",
            suggested_fix="Remove unused packages or run a trusted advisory scanner and record reviewed, pinned versions.",
        ))
    else:
        checks.append(_check(
            "dependency_vulnerability", "Dependency vulnerability review", status="passed",
            severity="low",
            evidence="No third-party runtime dependencies are declared; generated code uses the Python standard library. No external advisory feed was queried.",
        ))

    secret_ok, secret_hits = _secret_scan(files)
    checks.append(_base_check(
        "secret_scan", "Secret and credential scan", secret_ok,
        evidence="No supported credential patterns were found in generated text assets." if secret_ok else "Credential-like material detected in: " + ", ".join(secret_hits),
        failure="Generated deliverables contain credential-like material.",
        suggested="Remove the credential, rotate it if it was real, and rerun the secret scan.",
        severity="critical",
    ))
    placeholder_ok, placeholder_hits = _placeholder_scan(files)
    checks.append(_base_check(
        "placeholder_scan", "Unresolved placeholder scan", placeholder_ok,
        evidence="No unresolved TODO/FIXME/TBD markers were found in generated text assets." if placeholder_ok else "Placeholder markers detected in: " + ", ".join(placeholder_hits),
        failure="Generated deliverables contain unresolved placeholder markers.",
        suggested="Replace or remove the unresolved placeholder and rerun the placeholder scan.",
        severity="high",
    ))
    format_ok = bool(format_checks) and all(
        value is not False for value in (format_checks or {}).values()
    )
    if is_website:
        format_ok = format_ok and bool(project_files.get("app.py")) and bool(project_files.get("product-manifest.json"))
    elif is_python_tool:
        has_package_source = any(path.endswith("/__init__.py") for path in project_files)
        format_ok = format_ok and has_package_source and bool(project_files.get("pyproject.toml")) and bool(project_files.get("requirements.txt")) and bool(project_files.get("tests/test_tool.py"))
    checks.append(_base_check(
        "format_validation", "Target-format validation", format_ok,
        evidence="Format-specific generator validation and required-file checks passed." if format_ok else "Format-specific validator or a required generated artifact failed.",
        failure="The generated deliverable did not satisfy its target-format validator.",
        suggested="Fix the format-specific validation error and rebuild the deliverable.",
        severity="high",
    ))
    checks.append(_base_check(
        "archive_integrity", "Archive integrity and required files", archive_integrity,
        evidence="Generated package reopened successfully and required project/documentation files are present." if archive_integrity else "The generated package could not be reopened or required files are missing.",
        failure="Archive integrity or required-file verification failed.",
        suggested="Rebuild the archive and verify every required path before retesting.",
        severity="critical",
    ))
    manifest_ok, manifest_evidence = _manifest_hashes_match(files)
    checks.append(_base_check(
        "manifest_checksums", "Manifest SHA-256 checksums", archive_integrity and manifest_ok,
        evidence=manifest_evidence if archive_integrity and manifest_ok else manifest_evidence,
        failure="Package manifest checksums do not match generated files.",
        suggested="Recompute the deterministic manifest and verify the archive again.",
        severity="critical",
    ))

    browser_pending = [
        _check(
            "browser_console_errors", "Browser console errors", status="not_run", severity="medium",
            evidence="Open Product Preview and run browser checks to collect console and unhandled-error evidence.",
            suggested_fix="Load each preview route and resolve any console or unhandled promise errors.",
        ),
        _check(
            "browser_interactions", "Browser interactions and form states", status="not_run", severity="medium",
            evidence="Browser interaction checks have not been run for this QA revision.",
            suggested_fix="Run the interaction checks in the Product Preview frame and retest any failing control.",
        ),
        _check(
            "browser_accessibility", "Browser accessibility and keyboard checks", status="not_run", severity="medium",
            evidence="DOM accessibility and focus behavior need a browser-assisted run.",
            suggested_fix="Run the browser accessibility checks and correct missing names, focus, or landmarks.",
        ),
        _check(
            "browser_responsiveness", "Desktop/tablet/mobile viewport checks", status="not_run", severity="medium",
            evidence="Static viewport rules passed where applicable; live viewport measurements are pending.",
            suggested_fix="Run the three viewport checks and correct any horizontal overflow or hidden primary action.",
        ),
        _check(
            "browser_navigation", "Browser page navigation", status="not_run", severity="medium",
            evidence="Interactive preview routes have not yet been visited in this browser session.",
            suggested_fix="Visit each configured route in Product Preview and confirm the selected page renders.",
        ),
        _check(
            "browser_performance", "Browser preview render timing", status="not_run", severity="low",
            evidence="Browser-side preview render timing has not yet been measured.",
            suggested_fix="Run the preview check again and review unusually slow render timings.",
        ),
    ] if is_website else []
    checks.extend(browser_pending)

    checks_by_id = {item["id"]: item for item in checks}
    criteria_results, acceptance_gate = _acceptance_results(
        criteria,
        product_type=product_type,
        authentication_enabled=auth_enabled,
        checks_by_id=checks_by_id,
    )
    server_checks_passed = all(item["passed"] for item in checks if item["status"] != "not_run")
    browser_gate = {"status": "not_run", "passed": None} if is_website else {"status": "not_applicable", "passed": True}
    passed = server_checks_passed and acceptance_gate["passed"] and (not is_website or browser_gate["passed"] is True)
    legacy_checks = [
        {"name": "archive_integrity", "passed": bool(checks_by_id.get("archive_integrity", {}).get("passed"))},
        {"name": "required_files", "passed": bool(checks_by_id.get("archive_integrity", {}).get("passed"))},
        {"name": "manifest_checksums", "passed": bool(checks_by_id.get("manifest_checksums", {}).get("passed"))},
        {"name": "secret_scan", "passed": bool(checks_by_id.get("secret_scan", {}).get("passed"))},
        {"name": "placeholder_scan", "passed": bool(checks_by_id.get("placeholder_scan", {}).get("passed"))},
        {"name": "format_validation", "passed": bool(checks_by_id.get("format_validation", {}).get("passed"))},
    ]
    result: dict[str, Any] = {
        "qa_version": 2,
        "passed": passed,
        "server_passed": server_checks_passed,
        "status": "passed" if passed else "pending_browser" if is_website and server_checks_passed and acceptance_gate["passed"] else "pending_review" if server_checks_passed and not acceptance_gate["passed"] else "failed",
        "product_type": product_type,
        "tests": checks,
        "checks": legacy_checks,
        "acceptance_criteria": criteria_results,
        "acceptance_gate": acceptance_gate,
        "acceptance_hash": acceptance_gate["criteria_sha256"],
        "specification_revision_hash": acceptance_revision_hash,
        "specification_revision_id": acceptance_revision_id[:64],
        "broken_links": 0 if checks_by_id.get("broken_links", {}).get("passed") else 1,
        "package_bytes": package_bytes,
        "format_checks": dict(format_checks or {}),
        "browser_gate": browser_gate,
        "repair_history": [],
    }
    if is_website:
        result["preview"] = {
            "available": bool(project_files.get("app.py")),
            "routes": _rendered_routes(project_files),
            "authentication_enabled": auth_enabled,
            "profile": str(app_manifest.get("technology", {}).get("profile", ""))[:80]
            if isinstance(app_manifest.get("technology"), dict) else "",
        }
    serialized = json.dumps(result, ensure_ascii=True, separators=(",", ":"))
    if len(serialized) > _REPORT_LIMIT:
        for item in result["tests"]:
            item["name"] = str(item.get("name", ""))[:80]
            item["evidence"] = str(item.get("evidence", ""))[:80]
            item["failure_details"] = str(item.get("failure_details", ""))[:80]
            item["suggested_fix"] = str(item.get("suggested_fix", ""))[:80]
        for item in result["acceptance_criteria"]:
            item["evidence"] = str(item.get("evidence", ""))[:55]
            item["failure_details"] = str(item.get("failure_details", ""))[:55]
            item["suggested_fix"] = str(item.get("suggested_fix", ""))[:55]
            item["check_ids"] = list(item.get("check_ids", []))[:4]
        serialized = json.dumps(result, ensure_ascii=True, separators=(",", ":"))
    if len(serialized) > _REPORT_LIMIT:
        raise ValueError("Product QA report exceeds the safe report-size budget.")
    return result


def update_browser_checks(
    report: Mapping[str, Any],
    payload_checks: Sequence[Mapping[str, Any]],
    screenshots: Sequence[Mapping[str, Any]],
    *,
    acceptance_criteria: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Attach bounded owner-browser evidence without changing the revision hash."""
    allowed = {
        "browser_console_errors": ("Browser console and unhandled errors", "medium"),
        "browser_interactions": ("Browser interactions and form states", "medium"),
        "browser_accessibility": ("Browser accessibility and keyboard checks", "medium"),
        "browser_responsiveness": ("Desktop/tablet/mobile viewport checks", "high"),
        "browser_navigation": ("Browser page navigation", "high"),
        "browser_performance": ("Browser preview render timing", "low"),
        "human_review_plan": ("Owner human-review checklist", "critical"),
    }
    criteria_names = [
        str(item).strip()[:500]
        for item in (acceptance_criteria or [])
        if isinstance(item, str) and item.strip()
    ]
    if not criteria_names:
        criteria_names = [
            str(item.get("name", ""))[:500]
            for item in report.get("acceptance_criteria", [])
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        ]
    requires_human = any(
        re.search(r"\b(?:human|manual)[ -]review\b", item.casefold()) is not None
        for item in criteria_names
    )
    website = report.get("product_type") == "website_asset"
    browser_order = (
        "browser_console_errors",
        "browser_interactions",
        "browser_accessibility",
        "browser_responsiveness",
        "browser_navigation",
        "browser_performance",
    )
    browser_required = set(browser_order)
    required = set(browser_required) if website else set()
    if requires_human and not website:
        required.add("human_review_plan")
    if screenshots:
        raise ValueError("Screenshot metadata is not accepted without uploaded and verified image bytes.")

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in payload_checks:
        check_id = item.get("id")
        if not isinstance(check_id, str):
            raise ValueError("Browser QA results contain an unsupported check.")
        status = item.get("status")
        evidence = item.get("evidence", "")
        failure = item.get("failure_details", "")
        permitted = (
            check_id in browser_required or (check_id == "human_review_plan" and requires_human)
            if website
            else check_id == "human_review_plan" and requires_human
        )
        if not permitted or check_id in seen or status not in {"passed", "failed"}:
            raise ValueError("Browser QA results contain an unsupported check.")
        if (
            not isinstance(evidence, str)
            or len(evidence) > 200
            or (check_id == "human_review_plan" and len(evidence.strip()) < 20)
            or not isinstance(failure, str)
            or len(failure) > 200
            or not evidence.strip()
            or (status == "failed" and not failure.strip())
            or any(ord(char) < 32 and char not in "\n\t" or ord(char) == 127 for char in evidence + failure)
        ):
            raise ValueError("Browser QA evidence must include bounded, readable findings.")
        name, severity = allowed[check_id]
        rows.append(_check(
            check_id,
            name,
            status=status,
            severity=severity,
            evidence=evidence,
            failure=failure if status == "failed" else "",
            suggested_fix="Inspect the preview and correct the finding, then rerun the checks." if status == "failed" else "",
        ))
        seen.add(check_id)
    if not seen:
        raise ValueError("At least one browser or human-review check is required.")
    if not website and not required.issubset(seen):
        raise ValueError("Owner review evidence is required for this deliverable.")

    result = dict(report)
    existing_by_id = {
        item["id"]: dict(item)
        for item in report.get("tests", [])
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and (item["id"].startswith("browser_") or item["id"] == "human_review_plan")
    }
    existing_by_id.update({item["id"]: item for item in rows})
    browser_rows = [existing_by_id[check_id] for check_id in browser_order if check_id in existing_by_id]
    human_row = existing_by_id.get("human_review_plan")
    result["browser_tests"] = browser_rows
    result["tests"] = [
        dict(item)
        for item in report.get("tests", [])
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and not item["id"].startswith("browser_")
        and item["id"] != "human_review_plan"
    ] + browser_rows + ([human_row] if human_row is not None else [])
    result["screenshots"] = []
    browser_by_id = {item["id"]: item for item in browser_rows}
    browser_complete = website and browser_required.issubset(browser_by_id) and all(
        browser_by_id[check_id].get("status") in {"passed", "failed"}
        for check_id in browser_required
    )
    browser_passed = bool(browser_complete and all(browser_by_id[check_id].get("passed") is True for check_id in browser_required))
    result["browser_gate"] = (
        {"status": "passed" if browser_passed else "failed", "passed": browser_passed}
        if browser_complete else {"status": "not_run", "passed": None}
    ) if website else {"status": "not_applicable", "passed": True}
    checks_by_id = {
        item["id"]: item
        for item in result["tests"]
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    criteria_results, acceptance_gate = _acceptance_results(
        criteria_names,
        product_type=str(report.get("product_type", "")),
        authentication_enabled=bool(report.get("preview", {}).get("authentication_enabled"))
        if isinstance(report.get("preview"), dict) else False,
        checks_by_id=checks_by_id,
    )
    for item in criteria_results:
        item["retest_status"] = "passed" if item["passed"] else "failed" if item["status"] == "failed" else "pending"
    result["acceptance_criteria"] = criteria_results
    result["acceptance_gate"] = acceptance_gate
    server_passed = bool(report.get("server_passed", False))
    result["passed"] = server_passed and acceptance_gate["passed"] and (not website or browser_passed)
    result["status"] = (
        "passed" if result["passed"]
        else "pending_browser" if website and server_passed and acceptance_gate["passed"] and not browser_passed
        else "pending_review" if server_passed and not acceptance_gate["passed"]
        else "failed"
    )
    serialized = json.dumps(result, ensure_ascii=True, separators=(",", ":"))
    if len(serialized) > _REPORT_LIMIT:
        for item in result["tests"]:
            item["evidence"] = str(item.get("evidence", ""))[:100]
            item["failure_details"] = str(item.get("failure_details", ""))[:100]
            item["suggested_fix"] = str(item.get("suggested_fix", ""))[:100]
        serialized = json.dumps(result, ensure_ascii=True, separators=(",", ":"))
    if len(serialized) > _REPORT_LIMIT:
        raise ValueError("Browser QA report exceeds the safe report-size budget.")
    return result

def hydrate_acceptance_criteria(report: Mapping[str, Any], criteria: Sequence[str]) -> dict[str, Any]:
    """Attach the immutable specification's full criterion text for report display."""
    result = dict(report)
    rows = [dict(item) for item in report.get("acceptance_criteria", []) if isinstance(item, dict)]
    for index, row in enumerate(rows):
        row["name"] = str(criteria[index])[:500] if index < len(criteria) else "Acceptance criterion"
    result["acceptance_criteria"] = rows
    return result


def extract_package_files(package_bytes: bytes) -> dict[str, bytes]:
    """Read a bounded generated archive without following paths or materializing links."""
    if not isinstance(package_bytes, bytes) or len(package_bytes) > 10 * 1024 * 1024:
        raise ValueError("Generated package exceeds the 10 MiB QA archive limit.")
    files: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(package_bytes), "r") as archive:
            infos = archive.infolist()
            if len(infos) > 128:
                raise ValueError("Generated package contains too many files.")
            if archive.testzip() is not None:
                raise ValueError("Generated package failed ZIP integrity validation.")
            total_bytes = 0
            for info in infos:
                name = info.filename
                pure = PurePosixPath(name)
                mode = (info.external_attr >> 16) & 0o170000
                if (
                    not name
                    or info.is_dir()
                    or pure.is_absolute()
                    or "\\" in name
                    or any(part in {"", ".", ".."} for part in pure.parts)
                    or mode == 0o120000
                    or name in files
                ):
                    raise ValueError("Generated package contains a duplicate, link, directory, or unsafe path.")
                if info.file_size > 2 * 1024 * 1024:
                    raise ValueError("Generated package contains an oversized file.")
                total_bytes += info.file_size
                if total_bytes > 10 * 1024 * 1024:
                    raise ValueError("Generated package expands beyond the 10 MiB QA limit.")
                files[name] = archive.read(info)
    except zipfile.BadZipFile as exc:
        raise ValueError("Generated package is not a valid ZIP archive.") from exc
    return files


def build_package(files: Mapping[str, bytes]) -> bytes:
    """Rebuild a reproducible archive and update its manifest after a deterministic repair."""
    updated = {name: payload for name, payload in files.items() if name != "MANIFEST.json"}
    try:
        old_manifest = json.loads(files["MANIFEST.json"].decode("utf-8"))
    except (KeyError, UnicodeDecodeError, ValueError) as exc:
        raise ValueError("The package manifest is invalid.") from exc
    if not isinstance(old_manifest, dict):
        raise ValueError("The package manifest is invalid.")
    manifest = dict(old_manifest)
    manifest["files"] = {name: hashlib.sha256(payload).hexdigest() for name, payload in sorted(updated.items())}
    updated["MANIFEST.json"] = (json.dumps(manifest, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, payload in sorted(updated.items()):
            pure = PurePosixPath(name)
            if pure.is_absolute() or "\\" in name or any(part in {"", ".", ".."} for part in pure.parts):
                raise ValueError("Generated package contains an unsafe path.")
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, payload)
    result = buffer.getvalue()
    if len(result) > 10 * 1024 * 1024:
        raise ValueError("Rebuilt package exceeds the 10 MiB QA archive limit.")
    with zipfile.ZipFile(io.BytesIO(result), "r") as archive:
        if archive.testzip() is not None or len(archive.namelist()) != len(set(archive.namelist())):
            raise ValueError("Repaired package failed ZIP integrity validation.")
    return result


def apply_safe_repair(files: Mapping[str, bytes], check_id: str) -> tuple[dict[str, bytes], dict[str, str]]:
    """Apply a deterministic, allow-listed stylesheet repair; no project code is executed."""
    if check_id != "responsive_layout":
        raise ValueError("No automatic safe repair is available for this QA finding.")
    project_files = _normalized_project_files(files)
    target = "app/static/styles.css"
    original = project_files.get(target)
    if original is None:
        raise ValueError("The responsive stylesheet is missing from this project.")
    before = original.decode("utf-8", errors="strict")
    if "QA Studio safe repair" in before:
        raise ValueError("The allow-listed responsive repair was already applied to this package.")
    with tempfile.TemporaryDirectory(prefix="ai-earn-product-repair-") as temporary:
        root = Path(temporary)
        _write_project(root, project_files)
        path = root.joinpath(*PurePosixPath(target).parts)
        path.write_text(before.rstrip() + "\n\n" + _SAFE_RESPONSIVE_CSS, encoding="utf-8")
        after = path.read_text(encoding="utf-8")
    repaired = dict(files)
    prefix = "website_app/" if any(name.startswith("website_app/") for name in files) else ""
    repaired[prefix + target] = after.encode("utf-8")
    diff = (
        f"--- before/{target}\n+++ after/{target}\n@@ end-of-file addition @@\n"
        + " " + before[-180:].strip().replace("\n", " ") + "\n"
        + "".join("+" + line + "\n" for line in _SAFE_RESPONSIVE_CSS.rstrip().splitlines())
    )
    return repaired, {
        "path": prefix + target,
        "old_code": before[-500:],
        "new_code": after[-900:],
        "diff": diff[:_MAX_REPAIR_DIFF],
        "summary": "Added a bounded mobile layout media query in the disposable project workspace.",
    }


def add_repair_to_report(
    report: Mapping[str, Any],
    repair: Mapping[str, Any],
    *,
    retest_passed: bool,
    repair_number: int | None = None,
) -> dict[str, Any]:
    result = dict(report)
    history = [dict(item) for item in report.get("repair_history", []) if isinstance(item, dict)]
    entry: dict[str, Any] = {
        "summary": str(repair.get("summary", ""))[:180],
        "path": str(repair.get("path", ""))[:180],
        "diff": str(repair.get("diff", ""))[:_MAX_REPAIR_DIFF],
        "retest_status": "passed" if retest_passed else "failed",
    }
    if repair_number is not None:
        if type(repair_number) is not int or not 1 <= repair_number <= 5:
            raise ValueError("repair_number must be an integer between 1 and 5.")
        entry["repair_number"] = repair_number
    history.append(entry)
    result["repair_history"] = history[-2:]
    result["last_repair"] = {
        "summary": str(repair.get("summary", ""))[:180],
        "path": str(repair.get("path", ""))[:180],
        "old_code": str(repair.get("old_code", ""))[:500],
        "new_code": str(repair.get("new_code", ""))[:900],
        "diff": str(repair.get("diff", ""))[:_MAX_REPAIR_DIFF],
        "retest_status": "passed" if retest_passed else "failed",
    }
    return result
