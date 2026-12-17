#!/usr/bin/env python3
"""Phase 5 PR #109 end-to-end staging rehearsal: business workflows, concurrency, Local Agent, and S3 recovery."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.cookiejar import CookieJar
import io
import json
import secrets
import sys
import time
from typing import Any
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
import zipfile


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


def _make_zip_bytes(marker: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("deliverable/README.txt", f"Ai-earn Phase 5 Rehearsal {marker}\n")
    return buf.getvalue()


def verify_s3_artifact_recovery(
    s3_client: Any,
    bucket: str,
    *,
    prefix: str = "tenants/rehearsal-probe",
) -> dict[str, Any]:
    """Verify S3 bucket versioning + delete/overwrite recovery preserves exact SHA-256 bytes."""
    ver = s3_client.get_bucket_versioning(Bucket=bucket)
    if ver.get("Status") != "Enabled":
        raise RuntimeError(f"S3 bucket '{bucket}' versioning is '{ver.get('Status')}', expected 'Enabled'.")

    probe_id = secrets.token_hex(8)
    key = f"{prefix.strip('/')}/{probe_id}/artifact.zip"
    original_bytes = _make_zip_bytes(probe_id)
    original_sha = hashlib.sha256(original_bytes).hexdigest()

    put1 = s3_client.put_object(
        Bucket=bucket,
        Key=key,
        Body=original_bytes,
        ContentType="application/zip",
    )
    orig_version_id = str(put1.get("VersionId") or "")
    if not orig_version_id or orig_version_id == "null":
        raise RuntimeError("S3 put_object did not return a valid VersionId.")

    # Overwrite with corrupted bytes, then delete to create a DeleteMarker
    s3_client.put_object(Bucket=bucket, Key=key, Body=b"CORRUPTED_BYTES", ContentType="application/zip")
    s3_client.delete_object(Bucket=bucket, Key=key)

    deleted_missing = False
    try:
        s3_client.head_object(Bucket=bucket, Key=key)
    except Exception:
        deleted_missing = True
    if not deleted_missing:
        raise RuntimeError("Deleted S3 object is still reachable without VersionId.")

    versions_resp = s3_client.list_object_versions(Bucket=bucket, Prefix=key)
    candidates = [
        v for v in (versions_resp.get("Versions") or [])
        if str(v.get("Key")) == key and str(v.get("VersionId")) == orig_version_id
    ]
    if not candidates:
        raise RuntimeError("Original object VersionId missing from list_object_versions.")

    recovered_obj = s3_client.get_object(Bucket=bucket, Key=key, VersionId=orig_version_id)
    recovered_bytes = bytes(recovered_obj["Body"].read())
    recovered_sha = hashlib.sha256(recovered_bytes).hexdigest()
    if recovered_sha != original_sha or not recovered_bytes.startswith(b"PK"):
        raise RuntimeError("Recovered S3 object bytes failed SHA-256 or ZIP header parity.")

    # Restore recovered version as the active head object and verify download
    s3_client.put_object(
        Bucket=bucket,
        Key=key,
        Body=recovered_bytes,
        ContentType="application/zip",
    )
    head_bytes = bytes(s3_client.get_object(Bucket=bucket, Key=key)["Body"].read())
    if hashlib.sha256(head_bytes).hexdigest() != original_sha:
        raise RuntimeError("Restored active S3 object failed SHA-256 parity.")

    # Clean up probe versions and delete markers
    cleanup_resp = s3_client.list_object_versions(Bucket=bucket, Prefix=key)
    to_delete = [
        {"Key": str(item["Key"]), "VersionId": str(item["VersionId"])}
        for item in [*(cleanup_resp.get("Versions") or []), *(cleanup_resp.get("DeleteMarkers") or [])]
        if str(item.get("Key")) == key and item.get("VersionId")
    ]
    if to_delete:
        s3_client.delete_objects(Bucket=bucket, Delete={"Objects": to_delete, "Quiet": True})

    return {
        "ok": True,
        "bucket": bucket,
        "versioning": "Enabled",
        "original_version_id": orig_version_id,
        "sha256": original_sha,
        "versions_cleaned": len(to_delete),
    }


def _new_tenant_session(base: str, eff_origin: str, username: str) -> tuple[Any, dict[str, str]]:
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    st, csrf_body = _request_json(opener, "GET", f"{base}/api/v1/csrf")
    if st != 200:
        raise RuntimeError(f"GET /api/v1/csrf failed: {st} {csrf_body}")
    csrf_token = str(csrf_body["data"]["csrf_token"])
    headers = {"Origin": eff_origin, "X-CSRF-Token": csrf_token}
    st, reg = _request_json(
        opener,
        "POST",
        f"{base}/api/v1/auth/register",
        payload={"username": username, "password": "Phase5Strong!123456"},
        headers=headers,
    )
    if st != 201:
        raise RuntimeError(f"Register {username} failed: {st} {reg}")
    return opener, headers


def run_phase5_rehearsal(
    base_url: str,
    *,
    origin: str | None = None,
    s3_endpoint_url: str | None = None,
    s3_bucket: str | None = None,
    concurrent_requests: int = 8,
) -> dict[str, Any]:
    base = base_url.rstrip("/")
    eff_origin = (origin or base).rstrip("/")
    suffix = secrets.token_hex(4)

    opener_a, headers_a = _new_tenant_session(base, eff_origin, f"p5_a_{suffix}")
    opener_b, headers_b = _new_tenant_session(base, eff_origin, f"p5_b_{suffix}")

    # 1. Full end-to-end business workflow (Customer -> Service -> Proposal -> Order -> Invoice -> Payment -> Reconciliation)
    st, cust = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/customers",
        payload={
            "name": "Phase 5 Rehearsal Corp",
            "contact": f"buyer-{suffix}@example.com",
            "operation_key": f"p5-cust-{suffix}",
        },
        headers=headers_a,
    )
    assert st == 201, f"Customer failed: {st} {cust}"
    cust_id = cust["data"]["id"]

    st, svc = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/services",
        payload={
            "title": "Cloud Security Audit Service",
            "scope": "End-to-end Phase 5 verification",
            "deliverable": "Verification audit report",
            "price_paise": 150000,
            "revisions": 1,
            "operation_key": f"p5-svc-{suffix}",
        },
        headers=headers_a,
    )
    assert st == 201, f"Service failed: {st} {svc}"
    svc_id = svc["data"]["id"]
    st, _ = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/services/{svc_id}/actions/publish",
        payload={"operation_key": f"p5-svcpub-{suffix}"},
        headers=headers_a,
    )
    assert st == 200, f"Publish service failed: {st}"

    st, prop = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/proposals",
        payload={
            "customer_id": cust_id,
            "service_id": svc_id,
            "title": "Phase 5 Rehearsal Proposal",
            "description": "End-to-end security & operations audit",
            "price_paise": 150000,
            "delivery_days": 5,
            "operation_key": f"p5-prop-{suffix}",
        },
        headers=headers_a,
    )
    assert st == 201, f"Proposal failed: {st} {prop}"
    prop_id = prop["data"]["id"]

    for action in ("approve", "send", "accept"):
        action_payload = {"operation_key": f"p5-prop-{action}-{suffix}"}
        if action == "send":
            # This disposable rehearsal records a synthetic manual confirmation;
            # the API does not transmit the proposal to an external destination.
            action_payload["submitted_externally"] = True
        st, act_res = _request_json(
            opener_a,
            "POST",
            f"{base}/api/v1/workspace/proposals/{prop_id}/actions/{action}",
            payload=action_payload,
            headers=headers_a,
        )
        assert st == 200, f"Proposal {action} failed: {st} {act_res}"

    st, order = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/orders",
        payload={
            "proposal_id": prop_id,
            "operation_key": f"p5-ord-{suffix}",
        },
        headers=headers_a,
    )
    assert st == 201, f"Order failed: {st} {order}"
    order_id = order["data"]["id"]

    st, inv = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/invoices",
        payload={
            "order_id": order_id,
            "operation_key": f"p5-inv-{suffix}",
        },
        headers=headers_a,
    )
    assert st == 201, f"Invoice failed: {st} {inv}"
    inv_id = inv["data"]["id"]
    st, _ = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/invoices/{inv_id}/actions/issue",
        payload={"operation_key": f"p5-inviss-{suffix}"},
        headers=headers_a,
    )
    assert st == 200, f"Issue invoice failed: {st}"

    provider_ref = f"P5-BANK-{suffix}"
    st, pay = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/payments",
        payload={
            "order_id": order_id,
            "invoice_id": inv_id,
            "amount_paise": 150000,
            "provider": "manual",
            "provider_ref": provider_ref,
            "operation_key": f"p5-pay-{suffix}",
        },
        headers=headers_a,
    )
    assert st == 201, f"Payment failed: {st} {pay}"
    pay_id = pay["data"]["id"]
    for p_act in ("received", "settled"):
        st, _ = _request_json(
            opener_a,
            "POST",
            f"{base}/api/v1/workspace/payments/{pay_id}/actions/{p_act}",
            payload={"operation_key": f"p5-pay-{p_act}-{suffix}"},
            headers=headers_a,
        )
        assert st == 200, f"Payment {p_act} failed: {st}"

    st, csv_rec = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/settlement/reconcile",
        payload={
            "csv_text": f"provider_ref,amount_paise\n{provider_ref},150000\n",
            "tolerance_paise": 100,
            "tolerance_bps": 0,
            "allow_fx_adjustment": False,
        },
        headers=headers_a,
    )
    assert st == 200 and csv_rec["data"]["matched"] == 1, f"CSV reconcile failed: {st} {csv_rec}"

    st, fee = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/fees",
        payload={
            "payment_id": pay_id,
            "fee_type": "gateway",
            "amount_paise": 3000,
            "note": "Rehearsal gateway fee",
            "operation_key": f"p5-fee-{suffix}",
        },
        headers=headers_a,
    )
    assert st == 201, f"Fee failed: {st} {fee}"
    fee_id = fee["data"]["id"]
    st, _ = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/fees/{fee_id}/actions/verify",
        payload={"verified": True, "operation_key": f"p5-fee-v-{suffix}"},
        headers=headers_a,
    )
    assert st == 200, f"Fee verify failed: {st}"

    st, refund = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/refunds",
        payload={
            "payment_id": pay_id,
            "amount_paise": 5000,
            "reason": "Rehearsal partial refund",
            "operation_key": f"p5-ref-{suffix}",
        },
        headers=headers_a,
    )
    assert st == 201, f"Refund failed: {st} {refund}"

    st, recon = _request_json(opener_a, "GET", f"{base}/api/v1/workspace/reconciliation")
    assert st == 200 and recon["ok"] is True, f"Reconciliation failed: {st} {recon}"

    # 2. Product + Factory + AI approval + Worker build -> S3 download + Marketplace listing
    st, prod = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/products",
        payload={
            "title": "Phase 5 Kit",
            "description": "Rehearsal product",
            "version": "1.0.0",
            "price_paise": 7900,
            "operation_key": f"p5-prod-{suffix}",
        },
        headers=headers_a,
    )
    assert st == 201, f"Product failed: {st} {prod}"
    prod_id = prod["data"]["id"]

    st, spec_response = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/product-specifications",
        payload={
            "idea": "A practical rehearsal guide for operations teams to verify deployment and recovery steps.",
            "product_type": "pdf_ebook",
            "product_id": prod_id,
        },
        headers={**headers_a, "Idempotency-Key": f"p5-spec-create-{suffix}"},
    )
    assert st == 201, f"Specification failed: {st} {spec_response}"
    specification = spec_response["data"]["specification"]
    st, spec_approval = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/product-specifications/{specification['id']}/approve",
        payload={"revision_id": specification["revision_id"], "content_hash": specification["content_hash"], "confirmed": True},
        headers={**headers_a, "Idempotency-Key": f"p5-spec-approve-{suffix}"},
    )
    assert st == 200, f"Specification approval failed: {st} {spec_approval}"

    # Generation is gated on the owner confirming the disclosed fit, so the
    # rehearsal acknowledges what the disclosure reports rather than bypassing it.
    st, fit_response = _request_json(
        opener_a,
        "GET",
        f"{base}/api/v1/workspace/product-specifications/{specification['id']}/fit",
        headers=headers_a,
    )
    assert st == 200, f"Fit evaluation failed: {st} {fit_response}"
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
            headers={**headers_a, "Idempotency-Key": f"p5-spec-fit-ack-{suffix}"},
        )
        assert st == 201, f"Fit acknowledgment failed: {st} {ack_response}"

    st, fjob = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/product-specifications/{specification['id']}/factory-job",
        payload={"revision_id": specification["revision_id"], "content_hash": specification["content_hash"]},
        headers={**headers_a, "Idempotency-Key": f"p5-fjob-{suffix}"},
    )
    assert st == 201, f"Factory job queue failed: {st} {fjob}"
    fjob_id = fjob["data"]["job"]["id"]

    # The exact Product Factory specification revision was approved above and
    # authorizes this build. Generic AI consent records are not worker tokens.
    st, wjob = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/worker/jobs",
        payload={"job_type": "product_build", "payload": {"factory_job_id": fjob_id}},
        headers=headers_a,
    )
    assert st == 201, f"Worker enqueue failed: {st} {wjob}"
    wjob_id = wjob["data"]["job_id"]

    deadline = time.time() + 45.0
    completed = False
    while time.time() < deadline:
        st, jobs = _request_json(opener_a, "GET", f"{base}/api/v1/worker/jobs")
        assert st == 200
        matched = [j for j in jobs["data"]["items"] if j["id"] == wjob_id]
        if matched and matched[0]["status"] == "completed":
            completed = True
            break
        if matched and matched[0]["status"] == "failed":
            raise RuntimeError(f"Worker job failed: {matched[0]}")
        time.sleep(1.0)
    assert completed, f"Timed out waiting for worker job {wjob_id}"

    st, dl_zip = _request_bytes(opener_a, f"{base}/api/v1/workspace/factory/jobs/{fjob_id}/download")
    assert st == 200 and dl_zip.startswith(b"PK"), f"Factory ZIP download failed: {st}"

    st, listing = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/workspace/marketplace/listings",
        payload={
            "product_id": prod_id,
            "provider": "gumroad",
            "title": "Phase 5 Marketplace Kit",
            "description": "Rehearsal listing",
            "price_paise": 7900,
            "operation_key": f"p5-mp-{suffix}",
        },
        headers=headers_a,
    )
    assert st == 201, f"Marketplace listing failed: {st} {listing}"

    # 3. Optional Local Agent pairing -> poll -> heartbeat -> complete -> revoke
    st, pair_res = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/agents/pairing-codes",
        payload={"agent_name": "Phase5-Rehearsal-Agent", "ttl_seconds": 180},
        headers=headers_a,
    )
    assert st == 201, f"Pairing code failed: {st} {pair_res}"
    pairing_code = pair_res["data"]["pairing_code"]

    agent_opener = build_opener()
    st, exch = _request_json(
        agent_opener,
        "POST",
        f"{base}/api/v1/agent/pair/exchange",
        payload={"pairing_code": pairing_code},
    )
    assert st == 200, f"Pair exchange failed: {st} {exch}"
    agent_id = exch["data"]["agent_id"]
    agent_token = exch["data"]["agent_token"]
    agent_headers = {"Authorization": f"Bearer {agent_token}"}

    st, ajob = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/agents/jobs",
        payload={
            "capability": "approved_folder_read",
            "payload": {"path": "notes.txt"},
            "ttl_seconds": 180,
        },
        headers=headers_a,
    )
    assert st == 201, f"Enqueue local agent job failed: {st} {ajob}"
    ajob_id = ajob["data"]["job_id"]

    st, poll = _request_json(agent_opener, "POST", f"{base}/api/v1/agent/jobs/poll", payload={}, headers=agent_headers)
    assert st == 200 and poll["data"]["job"]["job_id"] == ajob_id, f"Poll failed: {st} {poll}"
    lease_id = poll["data"]["job"]["lease_id"]

    st, hb = _request_json(
        agent_opener,
        "POST",
        f"{base}/api/v1/agent/jobs/{ajob_id}/heartbeat",
        payload={"lease_id": lease_id},
        headers=agent_headers,
    )
    assert st == 200 and hb["data"].get("cancelled") is False, f"Heartbeat failed: {st} {hb}"

    st, comp = _request_json(
        agent_opener,
        "POST",
        f"{base}/api/v1/agent/jobs/{ajob_id}/complete",
        payload={"lease_id": lease_id, "status": "completed", "result": {"bytes": 42}},
        headers=agent_headers,
    )
    assert st == 200 and comp["data"]["status"] == "completed", f"Complete failed: {st} {comp}"

    st, rev = _request_json(
        opener_a,
        "POST",
        f"{base}/api/v1/agents/{agent_id}/revoke",
        payload={},
        headers=headers_a,
    )
    assert st == 200 and rev["data"]["agent"]["revoked_at"] is not None, f"Revoke failed: {st} {rev}"

    st_revoked, _ = _request_json(
        agent_opener, "POST", f"{base}/api/v1/agent/jobs/poll", payload={}, headers=agent_headers
    )
    assert st_revoked == 401, f"Revoked agent token was not rejected: {st_revoked}"

    # 4. Concurrent multi-tenant load & cross-tenant isolation
    def _concurrent_create(idx: int) -> str:
        is_a = idx % 2 == 0
        op = opener_a if is_a else opener_b
        hdr = headers_a if is_a else headers_b
        code, res = _request_json(
            op,
            "POST",
            f"{base}/api/v1/workspace/products",
            payload={
                "title": f"Concurrent Kit {idx}",
                "description": "Concurrency soak",
                "version": "1.0.0",
                "price_paise": 1000 + idx,
                "operation_key": f"p5-conc-{idx}-{suffix}",
            },
            headers=hdr,
        )
        if code != 201:
            raise RuntimeError(f"Concurrent product {idx} failed: {code} {res}")
        return str(res["data"]["id"])

    with ThreadPoolExecutor(max_workers=4) as pool:
        created_ids = list(pool.map(_concurrent_create, range(concurrent_requests)))

    # Tenant B must never see Tenant A's product or order
    st_cross, _ = _request_json(opener_b, "GET", f"{base}/api/v1/workspace/products/{prod_id}")
    assert st_cross == 404, f"Cross-tenant product isolation failed: {st_cross}"
    st_cross2, _ = _request_json(opener_b, "GET", f"{base}/api/v1/workspace/orders/{order_id}")
    assert st_cross2 == 404, f"Cross-tenant order isolation failed: {st_cross2}"

    # 5. Audit integrity check
    st, audit = _request_json(opener_a, "GET", f"{base}/api/v1/workspace/audit")
    assert st == 200 and audit["data"]["count"] >= 5, f"Audit failed: {st} {audit}"

    # 6. Optional S3/MinIO versioned artifact recovery drill
    s3_report: dict[str, Any] = {"skipped": True}
    if s3_bucket:
        boto3 = __import__("boto3")
        botocore_cfg = __import__("botocore.config", fromlist=["Config"])
        s3_kwargs: dict[str, Any] = {
            "config": botocore_cfg.Config(s3={"addressing_style": "path"}),
        }
        if s3_endpoint_url:
            s3_kwargs["endpoint_url"] = s3_endpoint_url
        s3_client = boto3.client("s3", **s3_kwargs)
        s3_report = verify_s3_artifact_recovery(s3_client, s3_bucket)

    return {
        "ok": True,
        "workflow": {
            "customer_id": cust_id,
            "order_id": order_id,
            "invoice_id": inv_id,
            "payment_id": pay_id,
            "product_id": prod_id,
            "factory_job_id": fjob_id,
            "worker_job_id": wjob_id,
            "listing_id": listing["data"]["id"],
            "agent_id": agent_id,
            "agent_job_id": ajob_id,
        },
        "concurrent_products_created": len(created_ids),
        "s3_recovery": s3_report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Phase 5 PR #109 end-to-end staging rehearsal.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="Cloud API base URL.")
    parser.add_argument("--origin", default=None, help="Explicit Origin header.")
    parser.add_argument("--s3-endpoint-url", default=None, help="Optional S3/MinIO endpoint URL.")
    parser.add_argument("--s3-bucket", default=None, help="Optional S3 bucket for versioning recovery drill.")
    parser.add_argument("--concurrent", type=int, default=8, help="Number of concurrent API product creations.")
    parser.add_argument("--json", action="store_true", help="Print JSON summary.")
    args = parser.parse_args(argv)
    try:
        report = run_phase5_rehearsal(
            args.base_url,
            origin=args.origin,
            s3_endpoint_url=args.s3_endpoint_url,
            s3_bucket=args.s3_bucket,
            concurrent_requests=args.concurrent,
        )
        print(json.dumps(report, indent=2, sort_keys=True) if args.json else json.dumps(report))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
