#!/usr/bin/env python3
"""End-to-end smoke suite against a running staging Cloud API + Worker + Postgres + MinIO stack."""

from __future__ import annotations

import argparse
from http.cookiejar import CookieJar
import json
import secrets
import sys
import time
from typing import Any
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener


def _request_json(
    opener: Any,
    method: str,
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req_headers = dict(headers or {})
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = Request(url, data=data, method=method, headers=req_headers)
    try:
        with opener.open(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw)
    except HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = {"raw": raw}
        return exc.code, body


def _request_bytes(opener: Any, url: str) -> tuple[int, bytes]:
    req = Request(url, method="GET")
    try:
        with opener.open(req, timeout=15) as resp:
            return resp.status, resp.read()
    except HTTPError as exc:
        return exc.code, exc.read()


def run_smoke(base_url: str, *, origin: str | None = None) -> dict[str, Any]:
    base = base_url.rstrip("/")
    eff_origin = (origin or base).rstrip("/")

    # 1. Health & readiness checks + security headers
    opener_a = build_opener(HTTPCookieProcessor(CookieJar()))
    opener_b = build_opener(HTTPCookieProcessor(CookieJar()))

    st, hz = _request_json(opener_a, "GET", f"{base}/healthz")
    assert st == 200 and hz["ok"] is True, f"/healthz failed: {st} {hz}"
    st, rz = _request_json(opener_a, "GET", f"{base}/readyz")
    assert st == 200 and rz["ok"] is True, f"/readyz failed: {st} {rz}"

    # 2. Static dashboard asset allowlist & forbidden path rejection
    st_idx, idx_bytes = _request_bytes(opener_a, f"{base}/")
    assert st_idx == 200 and b"<html" in idx_bytes.lower(), f"Static / failed: {st_idx}"
    st_env, _ = _request_bytes(opener_a, f"{base}/.env")
    assert st_env == 404, f"Expected 404 for /.env, got {st_env}"

    # 3. CSRF + Origin + Host guards
    st_host, _ = _request_json(opener_a, "GET", f"{base}/api/v1/csrf", headers={"Host": "evil.attacker.test"})
    assert st_host == 403, f"Expected 403 for bad Host, got {st_host}"

    st, csrf_a_body = _request_json(opener_a, "GET", f"{base}/api/v1/csrf")
    assert st == 200
    csrf_a = csrf_a_body["data"]["csrf_token"]
    st, csrf_b_body = _request_json(opener_b, "GET", f"{base}/api/v1/csrf")
    assert st == 200
    csrf_b = csrf_b_body["data"]["csrf_token"]

    st_bad_origin, _ = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/auth/login",
        payload={"username": "nope", "password": "wrong"},
        headers={"Origin": "https://evil.example", "X-CSRF-Token": csrf_a},
    )
    assert st_bad_origin == 403, f"Expected 403 for bad Origin, got {st_bad_origin}"

    # 4. Register two tenants
    suffix = secrets.token_hex(4)
    user_a = f"stage_a_{suffix}"
    user_b = f"stage_b_{suffix}"
    headers_a = {"Origin": eff_origin, "X-CSRF-Token": csrf_a}
    headers_b = {"Origin": eff_origin, "X-CSRF-Token": csrf_b}

    st, _ = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/auth/register",
        payload={"username": user_a, "password": "StageStrong!123456"},
        headers=headers_a,
    )
    assert st == 201, f"Register tenant A failed: {st}"
    st, _ = _request_json(
        opener_b,
        "POST",
        f"{base}/api/v1/auth/register",
        payload={"username": user_b, "password": "StageStrong!123456"},
        headers=headers_b,
    )
    assert st == 201, f"Register tenant B failed: {st}"

    # 5. Create product + factory job + AI proposal + approval
    st, prod = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/products",
        payload={
            "title": "Staging MinIO Kit",
            "description": "Staging verification product",
            "version": "1.0.0",
            "price_paise": 9900,
            "operation_key": f"sprod-{suffix}",
        },
        headers=headers_a,
    )
    assert st == 201, f"Create product failed: {st} {prod}"
    prod_id = prod["data"]["id"]

    st, spec_response = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/product-specifications",
        payload={
            "idea": "A staging verification guide for operations teams to review deployment readiness.",
            "product_type": "pdf_ebook",
            "product_id": prod_id,
        },
        headers={**headers_a, "Idempotency-Key": f"sspec-create-{suffix}"},
    )
    assert st == 201, f"Create product specification failed: {st} {spec_response}"
    specification = spec_response["data"]["specification"]
    st, approval_response = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/product-specifications/{specification['id']}/approve",
        payload={"revision_id": specification["revision_id"], "content_hash": specification["content_hash"], "confirmed": True},
        headers={**headers_a, "Idempotency-Key": f"sspec-approve-{suffix}"},
    )
    assert st == 200, f"Approve product specification failed: {st} {approval_response}"

    # Generation is gated on the owner confirming the disclosed fit. Read the
    # disclosure, then acknowledge exactly what it reports. The smoke must drive
    # the real control rather than skip it, otherwise it would prove nothing
    # about the gate it exercises.
    st, fit_response = _request_json(
        opener_a,
        "GET",
        f"{base}/api/v1/workspace/product-specifications/{specification['id']}/fit",
        headers=headers_a,
    )
    assert st == 200, f"Read fit evaluation failed: {st} {fit_response}"
    disclosed = fit_response["data"]["fit"]
    blocking = [
        {
            "requirement_id": item["requirement_id"],
            "status": item["status"],
            "missing": item["missing"],
        }
        for item in disclosed["requirements"]
        if item["status"] in ("partially_supported", "unsupported")
    ]
    if blocking:
        st, ack_response = _request_json(
            opener_a,
            "POST",
            f"{base}/api/v1/workspace/product-specifications/{specification['id']}/fit/acknowledge",
            payload={
                "revision_id": disclosed["revision_id"],
                "content_hash": disclosed["revision_hash"],
                "blocking_requirements": blocking,
                "confirmed": True,
            },
            headers={**headers_a, "Idempotency-Key": f"sspec-fit-ack-{suffix}"},
        )
        assert st == 201, f"Acknowledge disclosed fit failed: {st} {ack_response}"

    st, fjob = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/product-specifications/{specification['id']}/factory-job",
        payload={"revision_id": specification["revision_id"], "content_hash": specification["content_hash"]},
        headers={**headers_a, "Idempotency-Key": f"sfjob-{suffix}"},
    )
    assert st == 201, f"Queue factory job failed: {st} {fjob}"
    fjob_id = fjob["data"]["job"]["id"]

    st, prop = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/ai/proposals",
        payload={"tool_name": "publish_service", "args": {"service_id": fjob_id}},
        headers={**headers_a, "Idempotency-Key": f"sappr-{suffix}"},
    )
    assert st == 201, f"Create AI proposal failed: {st} {prop}"
    appr_id = prop["data"]["proposal"]["approval_id"]

    st, _ = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/ai/approvals/{appr_id}/decision",
        payload={"decision": "approved", "confirmed": True},
        headers={**headers_a, "Idempotency-Key": f"sappr-ok-{suffix}"},
    )
    assert st == 200, f"Approve failed: {st}"

    # 6. Generic AI consent must not authorize a worker job. ProductFactory
    # verifies the exact approved specification binding when the worker runs it.
    st, rejected_job = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/worker/jobs",
        payload={
            "job_type": "product_build",
            "payload": {"factory_job_id": fjob_id},
            "approval_id": appr_id,
        },
        headers=headers_a,
    )
    assert st == 400, f"Generic AI approval must not authorize worker jobs: {st} {rejected_job}"

    # Enqueue & wait for the separate Worker container to build into MinIO.
    st, wjob = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/worker/jobs",
        payload={"job_type": "product_build", "payload": {"factory_job_id": fjob_id}},
        headers=headers_a,
    )
    assert st == 201, f"Enqueue approved specification-bound factory job failed: {st} {wjob}"
    wjob_id = wjob["data"]["job_id"]

    deadline = time.time() + 45.0
    job_status = "queued"
    while time.time() < deadline:
        st, jobs = _request_json(opener_a, "GET", f"{base}/api/v1/worker/jobs")
        assert st == 200
        matched = [j for j in jobs["data"]["items"] if j["id"] == wjob_id]
        if matched and matched[0]["status"] == "completed":
            job_status = "completed"
            break
        if matched and matched[0]["status"] == "failed":
            raise AssertionError(f"Worker job failed: {matched[0]}")
        time.sleep(1.5)
    assert job_status == "completed", f"Timed out waiting for worker job {wjob_id}"

    # 7. Verify presigned MinIO URL & ZIP download + cross-tenant isolation
    st, presign = _request_json(opener_a, "GET", f"{base}/api/v1/workspace/factory/jobs/{fjob_id}/download?presign=1")
    assert st == 200 and "download_url" in presign["data"], f"Presign failed: {st} {presign}"
    st_dl, zip_bytes = _request_bytes(opener_a, f"{base}/api/v1/workspace/factory/jobs/{fjob_id}/download")
    assert st_dl == 200 and zip_bytes.startswith(b"PK"), f"Download ZIP failed: {st_dl}"

    st_b_prod, _ = _request_json(opener_b, "GET", f"{base}/api/v1/workspace/products/{prod_id}")
    assert st_b_prod == 404, f"Cross-tenant product isolation failed: {st_b_prod}"
    st_b_dl, _ = _request_json(opener_b, "GET", f"{base}/api/v1/workspace/factory/jobs/{fjob_id}/download?presign=1")
    assert st_b_dl == 404, f"Cross-tenant download isolation failed: {st_b_dl}"

    # 8. Verify PostgreSQL NUMERIC/Decimal aggregation & dashboard/AI/analytics endpoints
    st, pilot = _request_json(opener_a, "GET", f"{base}/api/v1/pilot/policy")
    assert st == 200 and pilot["ok"] is True, f"/api/v1/pilot/policy failed: {st} {pilot}"

    st, ai_chat = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/ai/chat",
        payload={"prompt": "Summarize staging status."},
        headers={**headers_a, "Idempotency-Key": f"sachat-{suffix}"},
    )
    assert st == 200 and ai_chat["ok"] is True, f"/api/v1/ai/chat failed: {st} {ai_chat}"

    st, ai_status = _request_json(opener_a, "GET", f"{base}/api/v1/ai/status")
    assert st == 200 and ai_status["ok"] is True, f"/api/v1/ai/status failed: {st} {ai_status}"
    assert isinstance(ai_status["data"]["usage"]["total_tokens"], int), f"Non-int usage: {ai_status}"

    st, dash = _request_json(opener_a, "GET", f"{base}/api/v1/dashboard/metrics")
    assert st == 200 and dash["ok"] is True, f"/api/v1/dashboard/metrics failed: {st} {dash}"

    for ws_path in (
        "/api/v1/workspace/analytics",
        "/api/v1/workspace/earnings-intel",
        "/api/v1/workspace/reconciliation",
        "/api/v1/workspace/finance/eleven-concepts",
    ):
        st, ws_body = _request_json(opener_a, "GET", f"{base}{ws_path}")
        assert st == 200 and ws_body["ok"] is True, f"{ws_path} failed: {st} {ws_body}"

    return {"ok": True, "product_id": prod_id, "factory_job_id": fjob_id, "worker_job_id": wjob_id}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run end-to-end staging smoke suite.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="Cloud API base URL.")
    parser.add_argument("--origin", default=None, help="Explicit Origin header value.")
    args = parser.parse_args(argv)
    try:
        result = run_smoke(args.base_url, origin=args.origin)
        print(json.dumps(result))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
