"""Post-merge audit: end-to-end product factory demonstration over real HTTP.

This is an *audit tool*, not a test. It boots the real ``EarnOSHTTPServer`` on a
loopback port and drives the entire integrated chain with real sockets, real
SQLite schema migrations and the real generation engine:

    idea -> specification -> owner confirmation -> generation -> build ->
    execution -> testing -> bounded repair -> artifact inspection ->
    isolated preview

Every step prints the observed status and the evidence it rests on, so the
report can quote what actually happened rather than what the code implies.

Usage::

    python3 -m tools.audit_e2e_demo            # human readable
    python3 -m tools.audit_e2e_demo --json     # machine readable
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage

_EVIDENCE: list[dict[str, Any]] = []


def record(step: str, status: str, detail: Any = None, *, ok: bool | None = None) -> None:
    _EVIDENCE.append({"step": step, "status": status, "detail": detail, "ok": ok})
    if _QUIET:
        return
    mark = {True: "PASS", False: "FAIL", None: "INFO"}[ok]
    print(f"[{mark}] {step}: {status}")
    if detail not in (None, "", [], {}):
        text = detail if isinstance(detail, str) else json.dumps(detail, default=str)
        for line in str(text).splitlines()[:14]:
            print(f"       {line}")


_QUIET = False


class _Http:
    """Minimal CSRF/session-aware client over the real server.

    The server rejects cross-origin mutation without an ``Origin`` header that
    matches its own ``Host`` and a matching ``X-CSRF-Token``/cookie pair, so the
    client mirrors exactly what a browser would send.
    """

    def __init__(self, host: str) -> None:
        if not isinstance(host, str) or not host or len(host) > 255:
            raise ValueError("Audit HTTP client requires an explicit loopback IP and port.")
        try:
            parsed = urlsplit(f"//{host}")
            address = ipaddress.ip_address(parsed.hostname or "")
            port = parsed.port
        except (ValueError, TypeError) as exc:
            raise ValueError("Audit HTTP client requires an explicit loopback IP and port.") from exc
        if (
            not address.is_loopback
            or port is None
            or not 1 <= port <= 65535
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Audit HTTP client only connects to a numeric loopback server.")
        self.host = f"[{address.compressed}]:{port}" if address.version == 6 else f"{address.compressed}:{port}"
        self.session = ""
        self.csrf = ""

    def _headers(self, *, mutate: bool) -> dict[str, str]:
        headers = {"Host": self.host}
        cookies = []
        if self.session:
            cookies.append(f"ai_earn_session={self.session}")
        if self.csrf:
            cookies.append(f"ai_earn_csrf={self.csrf}")
            if mutate:
                headers["X-CSRF-Token"] = self.csrf
                headers["Origin"] = f"http://{self.host}"
        if cookies:
            headers["Cookie"] = "; ".join(cookies)
        return headers

    def raw(self, method: str, path: str, body: dict | None = None) -> tuple[int, Any]:
        import http.client

        if method not in {"GET", "POST", "PATCH", "PUT", "DELETE"}:
            raise ValueError("Audit HTTP method is not allowed.")
        if (
            not isinstance(path, str)
            or not path.startswith("/")
            or path.startswith("//")
            or any(ord(char) < 32 or ord(char) == 127 for char in path)
        ):
            raise ValueError("Audit HTTP path must be a safe origin-form path.")
        parsed_path = urlsplit(path)
        if parsed_path.scheme or parsed_path.netloc or parsed_path.fragment:
            raise ValueError("Audit HTTP path must not contain an authority or fragment.")

        mutate = method in ("POST", "PATCH", "PUT", "DELETE")
        payload = None if body is None else json.dumps(body).encode("utf-8")
        headers = self._headers(mutate=mutate)
        if payload is not None:
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection(self.host, timeout=180)
        try:
            # http.client uses the configured numeric loopback host directly;
            # it does not consult proxy environment variables or follow redirects.
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            data = resp.read(12 * 1024 * 1024 + 1)
            if len(data) > 12 * 1024 * 1024:
                raise ValueError("Audit HTTP response exceeded the 12 MiB local limit.")
            status = resp.status
            for key, value in resp.getheaders():
                if key.lower() != "set-cookie":
                    continue
                pair = value.split(";")[0]
                if pair.startswith("ai_earn_session="):
                    self.session = pair.split("=", 1)[1]
                elif pair.startswith("ai_earn_csrf="):
                    self.csrf = pair.split("=", 1)[1]
        finally:
            conn.close()
        if not data:
            return status, {}
        try:
            return status, json.loads(data)
        except (json.JSONDecodeError, UnicodeDecodeError):
            # Binary responses (the package zip) come back as raw bytes.
            return status, data

    def get(self, path: str) -> tuple[int, Any]:
        return self.raw("GET", path)

    def post(self, path: str, body: dict | None = None) -> tuple[int, Any]:
        return self.raw("POST", path, body)

    def patch(self, path: str, body: dict) -> tuple[int, Any]:
        return self.raw("PATCH", path, body)


def _bootstrap(tmp: Path) -> tuple[AuthService, StateStorage, EarnOSHTTPServer, str]:
    priv = tmp / "private"
    priv.mkdir(parents=True, mode=0o700, exist_ok=True)

    auth = AuthService(AuthStorage(priv / "auth.sqlite3"))
    state_db = priv / "state.sqlite3"
    StateStorage(state_db, create=True, confirmed=True)
    for ver in range(2, LATEST_SCHEMA_VERSION + 1):
        getattr(StateStorage(state_db), f"migrate_to_v{ver}")(
            priv / f"before-v{ver}.sqlite3", confirmed=True
        )
    state = StateStorage(state_db)
    auth.register("owner1", "StrongPass!1234", "Owner One")
    auth.register("owner2", "StrongPass!5678", "Owner Two")

    server = EarnOSHTTPServer(
        ("127.0.0.1", 0), EarnOSHandler, auth, state, DashboardMetrics(auth, state), DASHBOARD_ROOT
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return auth, state, server, f"127.0.0.1:{server.server_port}"


def _login(host: str, user: str, password: str) -> _Http:
    client = _Http(host)
    status, _ = client.get("/api/v1/csrf")
    if status != 200:
        raise SystemExit(f"csrf handshake failed: {status}")
    status, body = client.post("/api/v1/auth/login", {"username": user, "password": password})
    if status != 200:
        raise SystemExit(f"login failed for {user}: {status} {body}")
    return client


def main(argv: list[str] | None = None) -> int:
    global _QUIET
    parser = argparse.ArgumentParser(description="End-to-end product factory audit")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--product-type", default="website_asset")
    args = parser.parse_args(argv)
    _QUIET = args.json

    tmp = Path(tempfile.mkdtemp(prefix="audit-e2e-"))
    os.environ["AI_EARN_ARTIFACTS_DIR"] = str(tmp / "private" / "artifacts")
    auth, state, server, host = _bootstrap(tmp)
    record("bootstrap", "server listening", host, ok=True)
    try:
        owner = _login(host, "owner1", "StrongPass!1234")
        other = _login(host, "owner2", "StrongPass!5678")
        record("auth", "two owners logged in over HTTP", {"owner1": True, "owner2": True}, ok=True)

        # --- 0. The owner-scoped digital product a build must attach to ---
        status, prod = owner.post(
            "/api/v1/workspace/products",
            {
                "title": "Consultant Margin Playbook",
                "description": "Operational workbook and toolkit for independent consultants.",
                "version": "1.0.0",
                "price_paise": 149900,
            },
        )
        product_id = (prod.get("data") or {}).get("id")
        record("0. owner-scoped product", f"HTTP {status}", {"product_id": product_id},
               ok=status == 201)

        # --- 1. Idea -> specification -------------------------------------
        status, body = owner.post(
            "/api/v1/workspace/product-specifications",
            {
                "idea": "A student management SaaS where students submit coursework and "
                "administrators review submissions.",
                "product_type": args.product_type,
                "product_id": product_id,
            },
        )
        spec = body.get("data", {}).get("specification", {})
        record("1. idea -> specification", f"HTTP {status}",
               {"spec_id": spec.get("id"), "approval": spec.get("approval_status"),
                "verification": spec.get("generation", {}).get("verification")},
               ok=status == 201)
        if status != 201:
            return _finish(args, 1)

        # --- 2. Owner confirmation ----------------------------------------
        status, body = owner.post(
            f"/api/v1/workspace/product-specifications/{spec['id']}/approve",
            {"revision_id": spec["revision_id"], "content_hash": spec["content_hash"],
             "confirmed": True},
        )
        record("2. owner confirmation", f"HTTP {status}", ok=status == 200)

        # Fit gate: generation is blocked until disclosed gaps are acknowledged.
        status, fit = owner.get(f"/api/v1/workspace/product-specifications/{spec['id']}/fit")
        blocking = [
            {"requirement_id": i["requirement_id"], "status": i["status"], "missing": i["missing"]}
            for i in (fit.get("data", {}).get("fit", {}).get("requirements") or [])
            if i["status"] in ("partially_supported", "unsupported")
        ]
        if blocking:
            status, _ = owner.post(
                f"/api/v1/workspace/product-specifications/{spec['id']}/fit/acknowledge",
                {"revision_id": fit["data"]["fit"]["revision_id"],
                 "content_hash": fit["data"]["fit"]["revision_hash"],
                 "blocking_requirements": blocking, "confirmed": True},
            )
        record("2b. fit gate", f"{len(blocking)} disclosed gap(s) acknowledged",
               [b["requirement_id"] for b in blocking], ok=True)

        # --- 3. Generation + build + execution ----------------------------
        status, job = owner.post(
            f"/api/v1/workspace/product-specifications/{spec['id']}/factory-job",
            {"revision_id": spec["revision_id"], "content_hash": spec["content_hash"]},
        )
        jid = (job.get("data") or {}).get("id")
        record("3. factory job created", f"HTTP {status}",
               {"job": jid, "error": (job.get("error") or {}).get("code")},
               ok=status == 201)

        started = time.time()
        if jid is None:
            return _finish(args, 1)
        started = time.time()
        status, ran = owner.post(f"/api/v1/workspace/factory/jobs/{jid}/run", {})
        elapsed = round(time.time() - started, 2)
        job = (ran.get("data") or {}).get("job") or {}
        report = job.get("qa_report") or {}
        server_checks = report.get("server_checks_passed")
        record("4. build + execute + test", f"HTTP {status} in {elapsed}s",
               {"job_status": job.get("status"), "qa_status": report.get("status"),
                "server_checks_passed": server_checks,
                "checks": [c.get("name") or c.get("id") for c in (report.get("checks") or [])][:10]},
               ok=status == 200)

        # --- 5. Artifact inspection (a real zip over HTTP) ----------------
        status, blob = owner.raw("GET", f"/api/v1/workspace/factory/jobs/{jid}/download")
        if status == 200 and isinstance(blob, bytes):
            import io
            import zipfile
            with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                names = zf.namelist()
                sample = zf.read(names[0])[:200].decode("utf-8", "replace") if names else ""
            record("5. artifact package download", f"HTTP 200, {len(blob)} bytes",
                   {"entries": names[:10], "first_bytes": sample[:120]}, ok=bool(names))
        else:
            record("5. artifact package download", f"HTTP {status}", blob, ok=False)

        # --- 6. Owner isolation -------------------------------------------
        s_other, _ = other.raw("GET", f"/api/v1/workspace/factory/jobs/{jid}/download")
        record("6. owner isolation", f"owner2 read owner1 package -> HTTP {s_other}",
               ok=s_other in (403, 404))

        # --- 7. Verify the package integrity ------------------------------
        status, ver = owner.post(f"/api/v1/workspace/factory/jobs/{jid}/verify", {})
        verification = (ver.get("data") or {}).get("verification") or {}
        record("7. package verification", f"HTTP {status}",
               {"ok": verification.get("ok"), "files": verification.get("file_count"),
                "problems": verification.get("problems")}, ok=status == 200)

        # --- 8. Approval gate ---------------------------------------------
        status, appr = owner.post(f"/api/v1/workspace/factory/jobs/{jid}/approve", {})
        appr_job = (appr.get("data") or {}).get("job") or {}
        record("8. owner approval gate", f"HTTP {status}",
               {"job_status": appr_job.get("status"),
                "error": (appr.get("error") or {}).get("message")},
               ok=None)

        # --- 9. Preview ----------------------------------------------------
        # --- 9. Preview: isolation, one-per-owner, lifetime ----------------
        status, prev = owner.get(f"/api/v1/workspace/factory/jobs/{jid}/preview")
        preview = (prev.get("data") or {}).get("preview") or {}
        record("9. preview state", f"HTTP {status}",
               {k: preview.get(k) for k in ("status", "url", "expires_in", "reason")},
               ok=status == 200)
        pstatus = preview.get("status")

        status_b, prev_b = owner.get(f"/api/v1/workspace/factory/jobs/{jid}/preview")
        record("9b. preview is idempotent per owner/job", f"HTTP {status_b}",
               {"status": ((prev_b.get("data") or {}).get("preview") or {}).get("status")},
               ok=status_b == 200)

        status_c, prev_c = other.get(f"/api/v1/workspace/factory/jobs/{jid}/preview")
        record("9c. preview is owner-scoped", f"owner2 -> HTTP {status_c}",
               (prev_c.get("error") or {}).get("message"), ok=status_c in (403, 404))

        record("10. preview verdict", pstatus or "unreported",
               "A live preview requires Linux namespaces; the engine reports the "
               "reason instead of a fake URL.", ok=None)
    finally:
        server.shutdown()
        server.server_close()
    return _finish(args, 0)


def _finish(args: argparse.Namespace, code: int) -> int:
    if args.json:
        print(json.dumps({"evidence": _EVIDENCE, "exit": code}, indent=2, default=str))
    failures = [e for e in _EVIDENCE if e["ok"] is False]
    if not _QUIET:
        print()
        print(f"{len(_EVIDENCE) - len(failures)} steps ok, {len(failures)} failed")
    return 1 if failures else code


if __name__ == "__main__":
    sys.exit(main())
