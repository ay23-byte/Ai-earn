"""Controlled live marketplace test-store verification harness (PR 4).

Default mode is strictly read-only (`validate_channel_credentials` + bounded sales-sync
probe). Passing `--allow-live-write` additionally executes a draft-only Shopify/Etsy
listing create + mandatory GET read-back verification in a temporary isolated DB.
Never prints or persists secret tokens.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.marketplace_engine import MarketplaceEngine, MarketplaceEngineError
from ai_earn.product_factory import ProductFactory
from ai_earn.product_specifications import ProductSpecificationEngine
from ai_earn.products import Products
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage

_ALL_PROVIDERS = ("shopify", "etsy", "gumroad", "lemonsqueezy")


def configured_providers() -> list[str]:
    out: list[str] = []
    if os.environ.get("AI_EARN_SHOPIFY_SHOP", "").strip() and os.environ.get("AI_EARN_SHOPIFY_TOKEN", "").strip():
        out.append("shopify")
    if (
        os.environ.get("AI_EARN_ETSY_SHOP_ID", "").strip()
        and os.environ.get("AI_EARN_ETSY_API_KEY", "").strip()
        and os.environ.get("AI_EARN_ETSY_OAUTH_TOKEN", "").strip()
    ):
        out.append("etsy")
    if os.environ.get("AI_EARN_GUMROAD_TOKEN", "").strip():
        out.append("gumroad")
    if os.environ.get("AI_EARN_LEMONSQUEEZY_API_KEY", "").strip():
        out.append("lemonsqueezy")
    return out


def run_harness(
    *,
    providers: list[str] | None = None,
    allow_live_write: bool = False,
    require_configured: bool = False,
    publishers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] | None = None,
    sales_fetchers: dict[str, Callable[[int], list[dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    avail = configured_providers()
    if publishers:
        for p in publishers:
            if p not in avail:
                avail.append(p)
    if sales_fetchers:
        for p in sales_fetchers:
            if p not in avail:
                avail.append(p)

    targets = [p for p in (providers or list(_ALL_PROVIDERS)) if p in _ALL_PROVIDERS]
    selected = [p for p in targets if p in avail]
    missing = [p for p in targets if p not in avail]
    if require_configured and missing:
        return {
            "ok": False,
            "skipped": False,
            "configured_providers": avail,
            "missing_providers": missing,
            "results": [],
            "message": f"Credentials are not configured for requested provider(s): {', '.join(missing)}.",
        }
    if not selected:
        return {
            "ok": not require_configured,
            "skipped": not require_configured,
            "configured_providers": avail,
            "results": [],
            "message": "No live marketplace credentials configured for requested providers.",
        }

    with tempfile.TemporaryDirectory() as tmp:
        priv = Path(tmp) / "private"
        if os.name == "nt":
            from ai_earn.windows_security import create_private_directory
            create_private_directory(priv)
        else:
            priv.mkdir(mode=0o700, parents=True, exist_ok=True)
        old_artifacts = os.environ.get("AI_EARN_ARTIFACTS_DIR")
        os.environ["AI_EARN_ARTIFACTS_DIR"] = str(priv / "artifacts")
        try:
            auth = AuthService(AuthStorage(priv / "auth.sqlite3"))
            state_db = priv / "state.sqlite3"
            StateStorage(state_db, create=True, confirmed=True)
            for ver in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(StateStorage(state_db), f"migrate_to_v{ver}")(
                    priv / f"before-v{ver}.sqlite3",
                    confirmed=True,
                )
            state = StateStorage(state_db)
            auth.register("harness_owner", "HarnessPass!1234", "Harness Operator")
            tok = auth.login("harness_owner", "HarnessPass!1234")

            mp = MarketplaceEngine(auth, state, publishers=publishers, sales_fetchers=sales_fetchers)
            prods = Products(auth, state)
            factory = ProductFactory(auth, state)
            pid = prods.create(
                tok,
                "Harness Verification Pack",
                "Controlled read-back verification kit.",
                "1.0.0",
                49900,
                operation_key="harness_prod_1",
            )
            specification_engine = ProductSpecificationEngine(auth, state, product_factory=factory)
            specification_engine.set_fit_evaluator_from_module()
            specification = specification_engine.create(
                tok,
                idea="A concise marketplace QA guide for reviewing consistent verification results.",
                product_type="pdf_ebook",
                product_id=pid,
                operation_key="harness_spec_create",
            )
            specification = specification_engine.approve(
                tok,
                specification["id"],
                revision_id=specification["revision_id"],
                content_hash=specification["content_hash"],
                confirmed=True,
                operation_key="harness_spec_approve",
            )
            # Generation is gated on the owner confirming the disclosed fit.
            from ai_earn.product_fit import to_acknowledgment_fit
            from ai_earn.product_specifications import _normalize_current_fit

            blocking = _normalize_current_fit(
                to_acknowledgment_fit(
                    specification_engine.fit_evaluation(tok, specification["id"])
                )
            )
            if blocking:
                specification_engine.acknowledge_fit(
                    tok,
                    specification["id"],
                    revision_id=specification["revision_id"],
                    content_hash=specification["content_hash"],
                    blocking_requirements=[
                        {"requirement_id": requirement_id, **entry}
                        for requirement_id, entry in blocking.items()
                    ],
                    confirmed=True,
                    operation_key="harness_spec_fit_ack",
                )
            job = specification_engine.queue_factory_job(
                tok,
                specification["id"],
                revision_id=specification["revision_id"],
                content_hash=specification["content_hash"],
                operation_key="harness_spec_queue",
            )
            factory.run_job(tok, job["id"])
            factory.approve_job(tok, job["id"])

            results: list[dict[str, Any]] = []
            all_ok = True
            for prov in selected:
                entry: dict[str, Any] = {"provider": prov, "credential_check": None, "sales_probe": None, "draft_readback": None}
                try:
                    entry["credential_check"] = mp.validate_channel_credentials(prov)
                    fetcher = mp._resolve_sales_fetcher(prov)
                    if fetcher is not None:
                        orders = fetcher(5)
                        entry["sales_probe"] = {"ok": True, "fetched_count": len(orders)}
                    if allow_live_write and prov in {"shopify", "etsy"}:
                        lst = mp.create_listing_draft(tok, product_id=pid, provider=prov)
                        staged = mp.approve_and_publish(tok, lst["id"], confirm_publish=True, publish_active=False)
                        verified = mp.verify_listing_status(tok, lst["id"])
                        entry["draft_readback"] = {
                            "ok": True,
                            "status": verified["status"],
                            "external_listing_id": verified["external_listing_id"],
                            "readback_matched": bool((staged.get("evidence") or {}).get("readback_matched", True)),
                        }
                    entry["ok"] = True
                except (MarketplaceEngineError, Exception) as exc:
                    all_ok = False
                    entry["ok"] = False
                    entry["error"] = str(exc)[:300]
                results.append(entry)

            return {
                "ok": all_ok,
                "skipped": False,
                "configured_providers": selected,
                "allow_live_write": allow_live_write,
                "results": results,
            }
        finally:
            if old_artifacts is None:
                os.environ.pop("AI_EARN_ARTIFACTS_DIR", None)
            else:
                os.environ["AI_EARN_ARTIFACTS_DIR"] = old_artifacts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Controlled marketplace live test-store verification harness.")
    parser.add_argument("--provider", action="append", dest="providers", help="Target provider(s) (shopify, etsy, gumroad, lemonsqueezy)")
    parser.add_argument("--allow-live-write", action="store_true", help="Create a draft-only test listing and verify GET read-back")
    parser.add_argument(
        "--require-configured",
        action="store_true",
        help="Fail if any requested provider lacks credentials",
    )
    args = parser.parse_args(argv)
    report = run_harness(
        providers=args.providers,
        allow_live_write=bool(args.allow_live_write),
        require_configured=bool(args.require_configured),
    )
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
