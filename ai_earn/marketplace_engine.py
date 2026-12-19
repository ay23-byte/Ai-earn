"""Marketplace Publishing & Marketing Studio Engine (Phases F & G).

Aligned 1-to-1 with schema v31 (`marketplace_listings`, `marketing_assets`):
  - providers: gumroad, lemonsqueezy, etsy, shopify, manual_export
  - honest publication statuses:
      * draft
      * approved
      * manual_publication_required (with verification='manual_export_ready' + JSON export pack)
      * published (ONLY when authorized API adapter returns verified external_listing_id + https:// external_url, OR owner explicitly records manual confirmation)
      * publish_failed
      * archived
  - Marketing Studio generates editable drafts (`seo_title`, `description`, `tags`,
    `launch_plan`, `promo_post`, `email_draft`, `faq`) stored in `marketing_assets`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .auth import AccessDenied, AuthService
from .connectors.safe_http import open_request
from .connectors.sources import _parse_timestamp, validate_public_fetch_url
from .finance import FeeRecords, PaymentRecords, RefundRecords
from .product_factory import ProductFactory, ProductFactoryError
from .product_qa import qa_report_valid_for_approval
from .product_workspace import ProductSales
from .products import Products
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError
from .storage.artifact_store import ArtifactStore, LocalArtifactStore
from .storage.backend import schema_version

_HTTP_TIMEOUT_SECONDS = 12
_MAX_API_RESPONSE_BYTES = 262_144
_MAX_HTTP_ATTEMPTS = 3
_MAX_RETRY_AFTER_SECONDS = 5.0


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        return None


def _default_marketplace_opener(request: urllib.request.Request, *, timeout: int = _HTTP_TIMEOUT_SECONDS) -> Any:
    """Keep provider requests DNS-pinned, direct, and non-redirecting."""
    return open_request(request, timeout=timeout)


def _resp_headers_dict(resp: Any) -> dict[str, str]:
    hdrs = getattr(resp, "headers", None)
    if hdrs is None:
        return {}
    try:
        return {str(k).lower(): str(v) for k, v in hdrs.items()}
    except Exception:
        return {}


def _http_request_json(
    url: str,
    *,
    method: str,
    headers: dict[str, str],
    opener: Callable[..., Any],
    data: bytes | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Bounded HTTP JSON request with 429/5xx exponential backoff."""
    last_exc: Exception | None = None
    for attempt in range(_MAX_HTTP_ATTEMPTS):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            resp = opener(req, timeout=_HTTP_TIMEOUT_SECONDS)
            try:
                status = resp.getcode()
                resp_hdrs = _resp_headers_dict(resp)
                raw = resp.read(_MAX_API_RESPONSE_BYTES + 1)
            finally:
                resp.close()
        except urllib.error.HTTPError as exc:
            status = int(getattr(exc, "code", 0) or 0)
            resp_hdrs = _resp_headers_dict(exc)
            last_exc = MarketplaceEngineError(f"Marketplace API returned HTTP {status}.")
            if status in {401, 403}:
                raise MarketplaceEngineError(f"Marketplace authentication/scope rejected (HTTP {status}).") from exc
            if status in {429, 502, 503, 504} and attempt + 1 < _MAX_HTTP_ATTEMPTS:
                delay = min(_MAX_RETRY_AFTER_SECONDS, 0.5 * (2**attempt))
                ra = resp_hdrs.get("retry-after", "")
                if ra.isdigit():
                    delay = min(_MAX_RETRY_AFTER_SECONDS, max(0.05, float(ra)))
                sleep_fn(delay)
                continue
            raise last_exc from exc
        except Exception as exc:
            last_exc = exc
            if attempt + 1 < _MAX_HTTP_ATTEMPTS:
                sleep_fn(0.25 * (2**attempt))
                continue
            raise MarketplaceEngineError(f"Marketplace API request failed: {exc}") from exc

        if type(status) is int and status in {401, 403}:
            raise MarketplaceEngineError(f"Marketplace authentication/scope rejected (HTTP {status}).")
        if type(status) is int and status in {429, 502, 503, 504} and attempt + 1 < _MAX_HTTP_ATTEMPTS:
            delay = min(_MAX_RETRY_AFTER_SECONDS, 0.5 * (2**attempt))
            ra = resp_hdrs.get("retry-after", "")
            if ra.isdigit():
                delay = min(_MAX_RETRY_AFTER_SECONDS, max(0.05, float(ra)))
            sleep_fn(delay)
            continue
        if type(status) is int and not 200 <= status < 300:
            raise MarketplaceEngineError(f"Marketplace API returned HTTP {status}.")
        if not isinstance(raw, bytes) or len(raw) > _MAX_API_RESPONSE_BYTES:
            raise MarketplaceEngineError("Marketplace response exceeded 256 KB safety limit.")
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
        if not isinstance(parsed, dict):
            raise MarketplaceEngineError("Invalid JSON object from marketplace API.")
        return parsed, resp_hdrs
    raise MarketplaceEngineError(f"Marketplace API exhausted retries: {last_exc}")


class ShopifyAdminPublisher:
    """Official Shopify Admin REST API product create/update/read-back verification adapter."""

    API_VERSION = "2024-10"

    def __init__(
        self,
        *,
        shop: str,
        access_token: str,
        opener: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        clean_shop = shop.strip().lower().removesuffix(".myshopify.com")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", clean_shop):
            raise MarketplaceEngineError("Invalid Shopify shop slug.")
        clean_token = access_token.strip()
        if not clean_token:
            raise MarketplaceEngineError("Shopify Admin access token is required.")
        self._shop = clean_shop
        self._token = clean_token
        self._opener: Callable[..., Any] = opener if opener is not None else _default_marketplace_opener
        self._sleep = sleep_fn

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Shopify-Access-Token": self._token,
        }

    def validate_credentials(self) -> dict[str, Any]:
        url = f"https://{self._shop}.myshopify.com/admin/api/{self.API_VERSION}/shop.json"
        data, _ = _http_request_json(url, method="GET", headers=self._headers(), opener=self._opener, sleep_fn=self._sleep)
        shop = data.get("shop") if isinstance(data, dict) else None
        if not isinstance(shop, dict) or not shop.get("id"):
            raise MarketplaceEngineError("Shopify shop verification failed.")
        return {"ok": True, "provider": "shopify", "shop_id": str(shop["id"]), "domain": str(shop.get("domain") or "")}

    def fetch_listing(self, external_id: str) -> dict[str, Any]:
        pid = str(external_id or "").strip()
        if not pid:
            raise MarketplaceEngineError("external_id is required.")
        url = f"https://{self._shop}.myshopify.com/admin/api/{self.API_VERSION}/products/{urllib.parse.quote(pid)}.json"
        data, _ = _http_request_json(url, method="GET", headers=self._headers(), opener=self._opener, sleep_fn=self._sleep)
        prod = data.get("product") if isinstance(data, dict) else None
        if not isinstance(prod, dict) or not prod.get("id"):
            raise MarketplaceEngineError("Shopify read-back response missing product.")
        resolved_id = str(prod["id"])
        handle = str(prod.get("handle") or resolved_id).strip("/")
        remote_status = str(prod.get("status") or "draft").strip().lower()
        ext_url = f"https://{self._shop}.myshopify.com/admin/products/{urllib.parse.quote(resolved_id)}"
        if handle and remote_status == "active":
            ext_url = f"https://{self._shop}.myshopify.com/products/{urllib.parse.quote(handle)}"
        out: dict[str, Any] = {
            "external_id": resolved_id,
            "external_url": ext_url,
            "remote_status": remote_status,
            "readback_verified": True,
        }
        if isinstance(prod.get("title"), str):
            out["remote_title"] = prod["title"]
        if isinstance(prod.get("body_html"), str):
            out["remote_description"] = prod["body_html"]
        variants = prod.get("variants")
        if isinstance(variants, list) and variants and isinstance(variants[0], dict) and variants[0].get("price") is not None:
            out["remote_price_paise"] = _to_paise_from_major(variants[0].get("price"))
        if isinstance(prod.get("tags"), str):
            out["remote_tags"] = [t.strip() for t in prod["tags"].split(",") if t.strip()]
        return out

    def __call__(self, listing: dict[str, Any]) -> dict[str, Any]:
        existing_ext_id = str(listing.get("external_listing_id") or "").strip()
        price_str = f"{(int(listing.get('price_paise') or 0) / 100):.2f}"
        requested_status = "active" if bool(listing.get("publish_active")) else "draft"
        product_body: dict[str, Any] = {
            "title": str(listing.get("title") or "")[:200],
            "body_html": str(listing.get("description") or "")[:5000],
            "tags": ", ".join(listing.get("tags") or []),
            "status": requested_status,
            "variants": [{"price": price_str}],
        }
        if existing_ext_id:
            url = f"https://{self._shop}.myshopify.com/admin/api/{self.API_VERSION}/products/{urllib.parse.quote(existing_ext_id)}.json"
            method = "PUT"
            product_body["id"] = existing_ext_id
        else:
            url = f"https://{self._shop}.myshopify.com/admin/api/{self.API_VERSION}/products.json"
            method = "POST"
        data, _ = _http_request_json(
            url,
            method=method,
            headers=self._headers(),
            opener=self._opener,
            data=json.dumps({"product": product_body}, ensure_ascii=True).encode("utf-8"),
            sleep_fn=self._sleep,
        )
        prod = data.get("product") if isinstance(data, dict) else None
        if not isinstance(prod, dict) or not prod.get("id"):
            raise MarketplaceEngineError("Shopify response missing created/updated product id.")
        pid = str(prod["id"])
        # Mandatory subsequent provider read-back verification before declaring active
        verified = self.fetch_listing(pid)
        return verified


class EtsyOpenAPIPublisher:
    """Official Etsy Open API v3 draft/update listing, digital-file upload, activation & read-back verification."""

    def __init__(
        self,
        *,
        shop_id: str,
        api_key: str,
        oauth_token: str,
        refresh_token: str = "",
        client_id: str = "",
        opener: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        clean_shop_id = shop_id.strip()
        if not re.fullmatch(r"[0-9]{1,20}", clean_shop_id):
            raise MarketplaceEngineError("Invalid Etsy shop_id.")
        if not api_key.strip() or not oauth_token.strip():
            raise MarketplaceEngineError("Etsy API key and OAuth token are required.")
        self._shop_id = clean_shop_id
        self._api_key = api_key.strip()
        self._oauth_token = oauth_token.strip()
        self._refresh_token = refresh_token.strip()
        self._client_id = client_id.strip()
        self._opener: Callable[..., Any] = opener if opener is not None else _default_marketplace_opener
        self._sleep = sleep_fn

    def _headers(self, *, content_type: str = "application/json") -> dict[str, str]:
        return {
            "Content-Type": content_type,
            "Accept": "application/json",
            "x-api-key": self._api_key,
            "Authorization": f"Bearer {self._oauth_token}",
        }

    def refresh_access_token(self) -> str:
        if not self._refresh_token or not self._client_id:
            raise MarketplaceEngineError("Etsy refresh_token and client_id are required to refresh OAuth token.")
        form_bytes = urllib.parse.urlencode({
            "grant_type": "refresh_token",
            "client_id": self._client_id,
            "refresh_token": self._refresh_token,
        }).encode("utf-8")
        data, _ = _http_request_json(
            "https://api.etsy.com/v3/public/oauth/token",
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            opener=self._opener,
            data=form_bytes,
            sleep_fn=self._sleep,
        )
        new_tok = str(data.get("access_token") or "").strip()
        if not new_tok:
            raise MarketplaceEngineError("Etsy token refresh response missing access_token.")
        self._oauth_token = new_tok
        if data.get("refresh_token"):
            self._refresh_token = str(data["refresh_token"]).strip()
        return new_tok

    def _request_json(self, url: str, *, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = None if payload is None else json.dumps(payload, ensure_ascii=True).encode("utf-8")
        try:
            data, _ = _http_request_json(url, method=method, headers=self._headers(), opener=self._opener, data=body, sleep_fn=self._sleep)
            return data
        except MarketplaceEngineError as exc:
            if "HTTP 401" in str(exc) and self._refresh_token and self._client_id:
                self.refresh_access_token()
                data, _ = _http_request_json(url, method=method, headers=self._headers(), opener=self._opener, data=body, sleep_fn=self._sleep)
                return data
            raise

    def validate_credentials(self) -> dict[str, Any]:
        data = self._request_json(f"https://openapi.etsy.com/v3/application/shops/{self._shop_id}", method="GET")
        return {"ok": True, "provider": "etsy", "shop_id": str(data.get("shop_id") or self._shop_id)}

    def fetch_listing(self, external_id: str) -> dict[str, Any]:
        lid = str(external_id or "").strip()
        if not lid:
            raise MarketplaceEngineError("external_id is required.")
        data = self._request_json(
            f"https://openapi.etsy.com/v3/application/listings/{urllib.parse.quote(lid)}",
            method="GET",
        )
        remote_state = str(data.get("state") or "draft").strip().lower()
        ext_url = str(data.get("url") or f"https://www.etsy.com/listing/{urllib.parse.quote(lid)}").strip()
        if not ext_url.startswith("https://"):
            ext_url = f"https://www.etsy.com/listing/{urllib.parse.quote(lid)}"
        out: dict[str, Any] = {
            "external_id": lid,
            "external_url": ext_url,
            "remote_status": remote_state,
            "readback_verified": True,
        }
        if isinstance(data.get("title"), str):
            out["remote_title"] = data["title"]
        if isinstance(data.get("description"), str):
            out["remote_description"] = data["description"]
        price_obj = data.get("price")
        if isinstance(price_obj, dict) and price_obj.get("amount") is not None:
            amt = int(price_obj.get("amount") or 0)
            div = max(1, int(price_obj.get("divisor") or 100))
            out["remote_price_paise"] = max(0, int(round((amt / div) * 100)))
        elif isinstance(price_obj, (int, float, str)) and str(price_obj).strip():
            out["remote_price_paise"] = _to_paise_from_major(price_obj)
        if isinstance(data.get("tags"), list):
            out["remote_tags"] = [str(t).strip() for t in data["tags"] if str(t).strip()]
        return out

    def _upload_digital_file(self, listing_id: str, filename: str, file_bytes: bytes) -> bool:
        boundary = f"----EarnOSEtsy{secrets.token_hex(12)}"
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename)[:100] or "deliverable.zip"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="name"\r\n\r\n{safe_name}\r\n'
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
            "Content-Type: application/zip\r\n\r\n"
        ).encode("utf-8") + file_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")
        req = urllib.request.Request(
            f"https://openapi.etsy.com/v3/application/shops/{self._shop_id}/listings/{urllib.parse.quote(listing_id)}/files",
            data=body,
            headers=self._headers(content_type=f"multipart/form-data; boundary={boundary}"),
            method="POST",
        )
        resp = self._opener(req, timeout=_HTTP_TIMEOUT_SECONDS)
        try:
            status = resp.getcode()
            if type(status) is int and not 200 <= status < 300:
                raise MarketplaceEngineError(f"Etsy file upload returned HTTP {status}.")
            _ = resp.read(_MAX_API_RESPONSE_BYTES + 1)
        finally:
            resp.close()
        return True

    def __call__(self, listing: dict[str, Any]) -> dict[str, Any]:
        existing_ext_id = str(listing.get("external_listing_id") or "").strip()
        payload = {
            "quantity": 999,
            "title": str(listing.get("title") or "")[:140],
            "description": str(listing.get("description") or "")[:5000],
            "price": round(int(listing.get("price_paise") or 0) / 100.0, 2),
            "who_made": "i_did",
            "when_made": "made_to_order",
            "taxonomy_id": 2078,
            "type": "download",
            "tags": [str(t)[:20] for t in (listing.get("tags") or [])[:13]],
        }
        if existing_ext_id:
            data = self._request_json(
                f"https://openapi.etsy.com/v3/application/shops/{self._shop_id}/listings/{urllib.parse.quote(existing_ext_id)}",
                method="PATCH",
                payload=payload,
            )
            lid = str(data.get("listing_id") or existing_ext_id).strip()
        else:
            url = f"https://openapi.etsy.com/v3/application/shops/{self._shop_id}/listings"
            data = self._request_json(url, method="POST", payload=payload)
            lid = str(data.get("listing_id") or "").strip()
        if not lid:
            raise MarketplaceEngineError("Etsy response missing listing_id.")

        file_uploaded = False
        pkg_bytes = listing.get("package_bytes")
        pkg_name = str(listing.get("package_filename") or "deliverable.zip")
        if isinstance(pkg_bytes, (bytes, bytearray)) and len(pkg_bytes) > 0:
            file_uploaded = self._upload_digital_file(lid, pkg_name, bytes(pkg_bytes))

        if bool(listing.get("publish_active")) and file_uploaded:
            self._request_json(
                f"https://openapi.etsy.com/v3/application/shops/{self._shop_id}/listings/{urllib.parse.quote(lid)}",
                method="PATCH",
                payload={"state": "active"},
            )

        # Mandatory subsequent provider read-back verification
        verified = self.fetch_listing(lid)
        verified["file_uploaded"] = file_uploaded
        return verified


def _http_get_json(url: str, headers: dict[str, str], opener: Callable[..., Any]) -> dict[str, Any]:
    data, _ = _http_request_json(url, method="GET", headers=headers, opener=opener)
    return data


def _to_paise_from_major(value: Any) -> int:
    try:
        return max(0, min(1_000_000_000_000, int(round(float(str(value or "0")) * 100))))
    except Exception:
        return 0


class ShopifyOrdersFetcher:
    """Fetch paginated, normalized orders from Shopify Admin REST API."""

    API_VERSION = "2024-10"

    def __init__(
        self,
        *,
        shop: str,
        access_token: str,
        opener: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        clean_shop = shop.strip().lower().removesuffix(".myshopify.com")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", clean_shop):
            raise MarketplaceEngineError("Invalid Shopify shop slug.")
        if not access_token.strip():
            raise MarketplaceEngineError("Shopify Admin access token is required.")
        self._shop = clean_shop
        self._token = access_token.strip()
        self._opener: Callable[..., Any] = opener if opener is not None else _default_marketplace_opener
        self._sleep = sleep_fn

    def validate_credentials(self) -> dict[str, Any]:
        url = f"https://{self._shop}.myshopify.com/admin/api/{self.API_VERSION}/shop.json"
        data, _ = _http_request_json(
            url,
            method="GET",
            headers={"Accept": "application/json", "X-Shopify-Access-Token": self._token},
            opener=self._opener,
            sleep_fn=self._sleep,
        )
        return {"ok": True, "provider": "shopify", "shop": str((data.get("shop") or {}).get("domain") or self._shop)}

    @staticmethod
    def _next_link(headers: dict[str, str]) -> str | None:
        link = headers.get("link") or ""
        m = re.search(r'<([^>]+)>;\s*rel="next"', link)
        return m.group(1) if m else None

    def __call__(self, limit: int = 50) -> list[dict[str, Any]]:
        next_url: str | None = f"https://{self._shop}.myshopify.com/admin/api/{self.API_VERSION}/orders.json?status=any&limit={min(50, max(1, limit))}"
        out: list[dict[str, Any]] = []
        pages = 0
        while next_url and len(out) < limit and pages < 5:
            pages += 1
            data, resp_hdrs = _http_request_json(
                next_url,
                method="GET",
                headers={"Accept": "application/json", "X-Shopify-Access-Token": self._token},
                opener=self._opener,
                sleep_fn=self._sleep,
            )
            orders = data.get("orders") or []
            if not orders:
                break
            for o in orders:
                if len(out) >= limit:
                    break
                if not isinstance(o, dict) or not o.get("id"):
                    continue
                oid = str(o["id"])
                gross = _to_paise_from_major(o.get("total_price"))
                discount = _to_paise_from_major(o.get("total_discounts"))
                tax = _to_paise_from_major(o.get("total_tax"))
                refunds = sum(
                    _to_paise_from_major(t.get("amount"))
                    for r in (o.get("refunds") or []) if isinstance(r, dict)
                    for t in (r.get("transactions") or []) if isinstance(t, dict)
                )
                line_items = o.get("line_items") or []
                ext_prod = str(line_items[0].get("product_id") or "") if line_items and isinstance(line_items[0], dict) else ""
                qty = max(1, sum(int(li.get("quantity") or 1) for li in line_items if isinstance(li, dict))) if line_items else 1
                fin_status = str(o.get("financial_status") or "pending").lower()
                is_cancelled = bool(o.get("cancelled_at"))
                status_norm = (
                    "cancelled" if is_cancelled
                    else ("refunded" if fin_status == "refunded" else ("settled" if fin_status in {"paid", "partially_refunded"} else "pending"))
                )
                out.append({
                    "external_order_id": oid,
                    "external_listing_id": ext_prod,
                    "quantity": qty,
                    "gross_paise": gross,
                    "discount_paise": discount,
                    "tax_paise": tax,
                    "fee_paise": 0,
                    "gateway_fee_paise": 0,
                    "refund_paise": min(gross, refunds),
                    "currency": str(o.get("currency") or "INR").upper(),
                    "sale_at": _parse_timestamp(o.get("created_at")) or int(time.time()),
                    "evidence_url": f"https://{self._shop}.myshopify.com/admin/orders/{urllib.parse.quote(oid)}",
                    "status": status_norm,
                    "settlement_verified_by_provider": False,
                })
            next_url = self._next_link(resp_hdrs)
        return out


class EtsyReceiptsFetcher:
    """Fetch paginated, normalized receipts from Etsy Open API v3."""

    def __init__(
        self,
        *,
        shop_id: str,
        api_key: str,
        oauth_token: str,
        opener: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        clean_shop_id = shop_id.strip()
        if not re.fullmatch(r"[0-9]{1,20}", clean_shop_id):
            raise MarketplaceEngineError("Invalid Etsy shop_id.")
        if not api_key.strip() or not oauth_token.strip():
            raise MarketplaceEngineError("Etsy credentials are required.")
        self._shop_id = clean_shop_id
        self._api_key = api_key.strip()
        self._oauth_token = oauth_token.strip()
        self._opener: Callable[..., Any] = opener if opener is not None else _default_marketplace_opener
        self._sleep = sleep_fn

    def validate_credentials(self) -> dict[str, Any]:
        url = f"https://openapi.etsy.com/v3/application/shops/{self._shop_id}"
        data, _ = _http_request_json(
            url,
            method="GET",
            headers={"Accept": "application/json", "x-api-key": self._api_key, "Authorization": f"Bearer {self._oauth_token}"},
            opener=self._opener,
            sleep_fn=self._sleep,
        )
        return {"ok": True, "provider": "etsy", "shop_id": str(data.get("shop_id") or self._shop_id)}

    def __call__(self, limit: int = 50) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        offset = 0
        page_size = min(25, max(1, limit))
        pages = 0
        while len(out) < limit and pages < 5:
            pages += 1
            url = f"https://openapi.etsy.com/v3/application/shops/{self._shop_id}/receipts?limit={page_size}&offset={offset}"
            data, _ = _http_request_json(
                url,
                method="GET",
                headers={"Accept": "application/json", "x-api-key": self._api_key, "Authorization": f"Bearer {self._oauth_token}"},
                opener=self._opener,
                sleep_fn=self._sleep,
            )
            rows = data.get("results") or []
            if not rows:
                break
            for r in rows:
                if len(out) >= limit:
                    break
                if not isinstance(r, dict) or not r.get("receipt_id"):
                    continue
                rid = str(r["receipt_id"])
                gt = r.get("grandtotal") or {}
                amt = int(gt.get("amount") or 0) if isinstance(gt, dict) else 0
                div = int(gt.get("divisor") or 100) if isinstance(gt, dict) else 100
                gross = max(0, int(round((amt / max(1, div)) * 100)))
                disc_obj = r.get("discount_amt") or {}
                disc = max(0, int(round((int(disc_obj.get("amount") or 0) / max(1, int(disc_obj.get("divisor") or 100))) * 100))) if isinstance(disc_obj, dict) else 0
                tax_obj = r.get("total_tax_cost") or {}
                tax = max(0, int(round((int(tax_obj.get("amount") or 0) / max(1, int(tax_obj.get("divisor") or 100))) * 100))) if isinstance(tax_obj, dict) else 0
                txs = r.get("transactions") or []
                ext_lid = str(txs[0].get("listing_id") or "") if txs and isinstance(txs[0], dict) else ""
                qty = max(1, sum(int(t.get("quantity") or 1) for t in txs if isinstance(t, dict))) if txs else 1
                paid = bool(r.get("is_paid"))
                raw_status = str(r.get("status") or "").lower()
                st_norm = "cancelled" if "cancel" in raw_status else ("settled" if paid else "pending")
                out.append({
                    "external_order_id": rid,
                    "external_listing_id": ext_lid,
                    "quantity": qty,
                    "gross_paise": gross,
                    "discount_paise": disc,
                    "tax_paise": tax,
                    "fee_paise": 0,
                    "gateway_fee_paise": 0,
                    "refund_paise": 0,
                    "currency": str(gt.get("currency_code") or "INR").upper() if isinstance(gt, dict) else "INR",
                    "sale_at": int(r.get("create_timestamp") or int(time.time())),
                    "evidence_url": f"https://www.etsy.com/your/orders/sold?order_id={urllib.parse.quote(rid)}",
                    "status": st_norm,
                    "settlement_verified_by_provider": False,
                })
            if len(rows) < page_size:
                break
            offset += len(rows)
        return out


class GumroadSalesFetcher:
    """Fetch paginated, normalized sales from Gumroad v2 Sales API."""

    def __init__(
        self,
        *,
        access_token: str,
        opener: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not access_token.strip():
            raise MarketplaceEngineError("Gumroad access token is required.")
        self._token = access_token.strip()
        self._opener: Callable[..., Any] = opener if opener is not None else _default_marketplace_opener
        self._sleep = sleep_fn

    def validate_credentials(self) -> dict[str, Any]:
        url = "https://api.gumroad.com/v2/user?access_token=" + urllib.parse.quote(self._token)
        data, _ = _http_request_json(url, method="GET", headers={"Accept": "application/json"}, opener=self._opener, sleep_fn=self._sleep)
        user = data.get("user") if isinstance(data, dict) else None
        if not isinstance(user, dict):
            raise MarketplaceEngineError("Gumroad user validation failed.")
        return {"ok": True, "provider": "gumroad", "user_id": str(user.get("user_id") or user.get("email") or "verified")}

    def __call__(self, limit: int = 50) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        page_key = ""
        pages = 0
        while len(out) < limit and pages < 5:
            pages += 1
            url = "https://api.gumroad.com/v2/sales?access_token=" + urllib.parse.quote(self._token)
            if page_key:
                url += "&page_key=" + urllib.parse.quote(page_key)
            data, _ = _http_request_json(url, method="GET", headers={"Accept": "application/json"}, opener=self._opener, sleep_fn=self._sleep)
            sales = data.get("sales") or []
            if not sales:
                break
            for s in sales:
                if len(out) >= limit:
                    break
                if not isinstance(s, dict) or not s.get("id"):
                    continue
                sid = str(s["id"])
                gross = max(0, int(s.get("price") or 0))
                fee = max(0, int(s.get("gumroad_fee") or 0))
                tax = max(0, int(s.get("tax") or 0))
                discount = max(0, int(s.get("discount_amount") or 0))
                refunded = bool(s.get("refunded")) or bool(s.get("chargebacked"))
                cancelled = bool(s.get("cancelled"))
                cur = str(s.get("currency_symbol") or "INR").upper()
                if cur in {"$", "USD"}:
                    cur = "USD"
                elif cur in {"₹", "INR", "RS"}:
                    cur = "INR"
                out.append({
                    "external_order_id": sid,
                    "external_listing_id": str(s.get("product_id") or ""),
                    "quantity": max(1, int(s.get("quantity") or 1)),
                    "gross_paise": gross,
                    "discount_paise": discount,
                    "tax_paise": tax,
                    "fee_paise": min(gross, fee),
                    "gateway_fee_paise": 0,
                    "refund_paise": gross if refunded else 0,
                    "currency": cur,
                    "sale_at": _parse_timestamp(s.get("created_at")) or int(time.time()),
                    "evidence_url": str(s.get("order_url") or f"https://app.gumroad.com/sales/{urllib.parse.quote(sid)}"),
                    "status": "refunded" if refunded else ("cancelled" if cancelled else ("settled" if bool(s.get("paid", True)) else "pending")),
                    "settlement_verified_by_provider": False,
                })
            next_key = str(data.get("next_page_key") or "").strip()
            if not next_key or next_key == page_key:
                break
            page_key = next_key
        return out


class LemonSqueezyOrdersFetcher:
    """Fetch paginated, normalized orders from Lemon Squeezy JSON:API."""

    def __init__(
        self,
        *,
        api_key: str,
        opener: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key.strip():
            raise MarketplaceEngineError("Lemon Squeezy API key is required.")
        self._api_key = api_key.strip()
        self._opener: Callable[..., Any] = opener if opener is not None else _default_marketplace_opener
        self._sleep = sleep_fn

    def validate_credentials(self) -> dict[str, Any]:
        data, _ = _http_request_json(
            "https://api.lemonsqueezy.com/v1/users/me",
            method="GET",
            headers={"Accept": "application/vnd.api+json", "Authorization": f"Bearer {self._api_key}"},
            opener=self._opener,
            sleep_fn=self._sleep,
        )
        return {"ok": True, "provider": "lemonsqueezy", "user_id": str((data.get("data") or {}).get("id") or "verified")}

    def __call__(self, limit: int = 50) -> list[dict[str, Any]]:
        next_url: str | None = f"https://api.lemonsqueezy.com/v1/orders?page[size]={min(50, max(1, limit))}"
        out: list[dict[str, Any]] = []
        pages = 0
        while next_url and len(out) < limit and pages < 5:
            pages += 1
            data, _ = _http_request_json(
                next_url,
                method="GET",
                headers={"Accept": "application/vnd.api+json", "Authorization": f"Bearer {self._api_key}"},
                opener=self._opener,
                sleep_fn=self._sleep,
            )
            items = data.get("data") or []
            if not items:
                break
            for item in items:
                if len(out) >= limit:
                    break
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                oid = str(item["id"])
                attrs = item.get("attributes") or {}
                gross = max(0, int(attrs.get("total") or 0))
                discount = max(0, int(attrs.get("discount_total") or 0))
                tax = max(0, int(attrs.get("tax") or 0))
                fee = max(0, int(attrs.get("fee") or 0))
                refunded = bool(attrs.get("refunded"))
                st = str(attrs.get("status") or "pending").lower()
                first_item = attrs.get("first_order_item") or {}
                ext_pid = str(first_item.get("product_id") or "") if isinstance(first_item, dict) else ""
                out.append({
                    "external_order_id": oid,
                    "external_listing_id": ext_pid,
                    "quantity": 1,
                    "gross_paise": gross,
                    "discount_paise": discount,
                    "tax_paise": tax,
                    "fee_paise": min(gross, fee),
                    "gateway_fee_paise": 0,
                    "refund_paise": max(0, int(attrs.get("refunded_amount") or (gross if refunded else 0))),
                    "currency": str(attrs.get("currency") or "INR").upper(),
                    "sale_at": _parse_timestamp(attrs.get("created_at")) or int(time.time()),
                    "evidence_url": f"https://app.lemonsqueezy.com/orders/{urllib.parse.quote(oid)}",
                    "status": "refunded" if refunded else ("settled" if st == "paid" else ("cancelled" if st == "void" else "pending")),
                    "settlement_verified_by_provider": False,
                })
            links = data.get("links") or {}
            cand = str(links.get("next") or "").strip()
            next_url = cand if cand.startswith("https://api.lemonsqueezy.com/") else None
        return out

_CHANNELS = {
    "gumroad": {
        "label": "Gumroad",
        "supports_api_publish": False,
        "supports_sales_sync": True,
        "auth_type": "OAuth2 / Access Token",
        "notes": "Gumroad API v2 supports products/sales read & webhooks; new product file upload uses manual export pack.",
    },
    "lemonsqueezy": {
        "label": "Lemon Squeezy",
        "supports_api_publish": False,
        "supports_sales_sync": True,
        "auth_type": "Bearer API Key",
        "notes": "Lemon Squeezy API supports stores/products/orders read; product creation & file attach use manual export pack.",
    },
    "etsy": {
        "label": "Etsy Open API v3",
        "supports_api_publish": True,
        "supports_sales_sync": True,
        "auth_type": "OAuth2 PKCE + x-api-key",
        "notes": "Supports draft listing & digital file upload when authorized shop OAuth credentials are configured.",
    },
    "shopify": {
        "label": "Shopify Admin API",
        "supports_api_publish": True,
        "supports_sales_sync": True,
        "auth_type": "Admin Access Token",
        "notes": "Supports product draft/publish creation when shop domain & Admin token are configured.",
    },
    "manual_export": {
        "label": "Manual Export Pack",
        "supports_api_publish": False,
        "supports_sales_sync": False,
        "auth_type": "None (Local Export)",
        "notes": "Generates structured listing copy, tags, pricing summary, and upload checklist for any marketplace.",
    },
}

_VALID_ASSET_TYPES = frozenset({
    "description", "seo_title", "tags", "launch_plan", "promo_post",
    "email_draft", "social_thread", "video_script", "comparison_page",
    "landing_page", "faq", "support_reply",
})


class MarketplaceEngineError(Exception):
    """Validation or publishing error."""


def _exports_root() -> Path:
    root = LocalArtifactStore().root_dir() / "marketplace_exports"
    root.mkdir(parents=True, exist_ok=True)
    return root


class MarketplaceEngine:
    """Marketplace listing lifecycle, sales sync & AI Marketing Studio."""

    def __init__(
        self,
        auth: AuthService,
        state: StateStorage,
        *,
        publishers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] | None = None,
        sales_fetchers: dict[str, Callable[[int], list[dict[str, Any]]]] | None = None,
        url_opener: Callable[..., Any] | None = None,
        artifact_store: ArtifactStore | None = None,
    ) -> None:
        self._auth = auth
        self._state = state
        self._products = Products(auth, state)
        self._sales = ProductSales(auth, state)
        self._payments = PaymentRecords(auth, state)
        self._fees = FeeRecords(auth, state)
        self._refunds = RefundRecords(auth, state)
        self._publishers = dict(publishers or {})
        self._sales_fetchers = dict(sales_fetchers or {})
        self._url_opener: Callable[..., Any] = url_opener if url_opener is not None else _default_marketplace_opener
        self._artifact_store: ArtifactStore = artifact_store if artifact_store is not None else LocalArtifactStore()

    def _resolve_publisher(self, provider: str) -> Callable[[dict[str, Any]], dict[str, Any]] | None:
        if provider in self._publishers:
            return self._publishers[provider]
        if provider == "shopify":
            shop = os.environ.get("AI_EARN_SHOPIFY_SHOP", "").strip()
            tok = os.environ.get("AI_EARN_SHOPIFY_TOKEN", "").strip()
            if shop and tok:
                return ShopifyAdminPublisher(shop=shop, access_token=tok)
        if provider == "etsy":
            shop_id = os.environ.get("AI_EARN_ETSY_SHOP_ID", "").strip()
            api_key = os.environ.get("AI_EARN_ETSY_API_KEY", "").strip()
            oauth_tok = os.environ.get("AI_EARN_ETSY_OAUTH_TOKEN", "").strip()
            if shop_id and api_key and oauth_tok:
                return EtsyOpenAPIPublisher(shop_id=shop_id, api_key=api_key, oauth_token=oauth_tok)
        return None

    def _resolve_sales_fetcher(self, provider: str) -> Callable[[int], list[dict[str, Any]]] | None:
        if provider in self._sales_fetchers:
            return self._sales_fetchers[provider]
        if provider == "shopify":
            shop = os.environ.get("AI_EARN_SHOPIFY_SHOP", "").strip()
            tok = os.environ.get("AI_EARN_SHOPIFY_TOKEN", "").strip()
            if shop and tok:
                return ShopifyOrdersFetcher(shop=shop, access_token=tok)
        if provider == "etsy":
            shop_id = os.environ.get("AI_EARN_ETSY_SHOP_ID", "").strip()
            api_key = os.environ.get("AI_EARN_ETSY_API_KEY", "").strip()
            oauth_tok = os.environ.get("AI_EARN_ETSY_OAUTH_TOKEN", "").strip()
            if shop_id and api_key and oauth_tok:
                return EtsyReceiptsFetcher(shop_id=shop_id, api_key=api_key, oauth_token=oauth_tok)
        if provider == "gumroad":
            tok = os.environ.get("AI_EARN_GUMROAD_TOKEN", "").strip()
            if tok:
                return GumroadSalesFetcher(access_token=tok)
        if provider == "lemonsqueezy":
            key = os.environ.get("AI_EARN_LEMONSQUEEZY_API_KEY", "").strip()
            if key:
                return LemonSqueezyOrdersFetcher(api_key=key)
        return None

    def list_supported_channels(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for k, v in _CHANNELS.items():
            pub_configured = k == "manual_export" or self._resolve_publisher(k) is not None
            sync_configured = self._resolve_sales_fetcher(k) is not None
            out.append({
                "provider": k,
                "channel": k,
                "configured": pub_configured or sync_configured,
                "sales_sync_configured": sync_configured,
                **v,
            })
        return out

    @staticmethod
    def _dump_evidence(ev: dict[str, Any]) -> str:
        raw = json.dumps(ev, ensure_ascii=True)
        if len(raw) <= 4000:
            return raw
        trimmed = dict(ev)
        if isinstance(trimmed.get("last_error"), str):
            trimmed["last_error"] = trimmed["last_error"][:300]
        if isinstance(trimmed.get("readback_comparison"), dict):
            rc = dict(trimmed["readback_comparison"])
            if isinstance(rc.get("mismatches"), list):
                rc["mismatches"] = rc["mismatches"][:5]
            trimmed["readback_comparison"] = rc
        raw = json.dumps(trimmed, ensure_ascii=True)
        if len(raw) <= 4000:
            return raw
        trimmed.pop("upload_checklist", None)
        trimmed.pop("channel_capabilities", None)
        raw = json.dumps(trimmed, ensure_ascii=True)
        return raw if len(raw) <= 4000 else json.dumps({"truncated": True, "readback_matched": bool(ev.get("readback_matched", True))})

    @staticmethod
    def _compare_listing_readback(
        listing: dict[str, Any],
        remote: dict[str, Any],
        *,
        expected_active: bool | None = None,
    ) -> dict[str, Any]:
        """Compare returned remote listing fields against local listing expectations."""
        provider = str(listing.get("provider") or "")
        title_limit = 140 if provider == "etsy" else 200
        checked: list[str] = []
        mismatches: list[dict[str, Any]] = []

        remote_status = str(remote.get("remote_status") or "").strip().lower()
        if remote_status:
            checked.append("status")
            if expected_active is True and remote_status not in {"active", "published", "live"}:
                mismatches.append({"field": "status", "expected": "active", "actual": remote_status})
            elif expected_active is False and remote_status in {"active", "published", "live"}:
                mismatches.append({"field": "status", "expected": "draft", "actual": remote_status})

        if "remote_title" in remote and remote["remote_title"] is not None:
            checked.append("title")
            exp_title = str(listing.get("title") or "").strip()[:title_limit]
            act_title = str(remote["remote_title"]).strip()[:title_limit]
            if act_title != exp_title:
                mismatches.append({"field": "title", "expected": exp_title[:80], "actual": act_title[:80]})

        if "remote_price_paise" in remote and remote["remote_price_paise"] is not None:
            checked.append("price_paise")
            exp_price = int(listing.get("price_paise") or 0)
            act_price = int(remote["remote_price_paise"])
            if act_price != exp_price:
                mismatches.append({"field": "price_paise", "expected": exp_price, "actual": act_price})

        if "remote_description" in remote and remote["remote_description"] is not None:
            checked.append("description")
            exp_desc = str(listing.get("description") or "").strip()[:5000]
            act_desc = str(remote["remote_description"]).strip()[:5000]
            if act_desc != exp_desc:
                mismatches.append({"field": "description", "expected_len": len(exp_desc), "actual_len": len(act_desc)})

        if "remote_tags" in remote and remote["remote_tags"] is not None:
            checked.append("tags")
            tag_limit = 13 if provider == "etsy" else 12
            tag_chars = 20 if provider == "etsy" else 32
            exp_tags = {str(t).strip()[:tag_chars].lower() for t in (listing.get("tags") or [])[:tag_limit] if str(t).strip()}
            act_tags = {str(t).strip()[:tag_chars].lower() for t in (remote["remote_tags"] or []) if str(t).strip()}
            if act_tags != exp_tags:
                mismatches.append({"field": "tags", "expected": sorted(exp_tags)[:10], "actual": sorted(act_tags)[:10]})

        return {
            "matched": len(mismatches) == 0,
            "checked_fields": checked,
            "mismatches": mismatches,
        }

    def create_listing_draft(
        self,
        token: str,
        *,
        product_id: str,
        provider: str,
        title: str | None = None,
        description: str | None = None,
        tags: list[str] | None = None,
        price_paise: int | None = None,
    ) -> dict[str, Any]:
        norm_provider = "lemonsqueezy" if provider == "lemon_squeezy" else provider
        if norm_provider not in _CHANNELS:
            raise MarketplaceEngineError(f"Unsupported marketplace provider: {provider}")
        product = self._products.get(token, product_id)
        listing_title = (title or product["title"]).strip()[:200]
        if not listing_title:
            raise MarketplaceEngineError("Listing title cannot be empty.")
        listing_desc = (description or product["description"]).strip()[:5000]
        clean_tags = [str(t).strip()[:32] for t in (tags or ["digital-product", "template", "productivity"])[:12] if str(t).strip()]
        price = product["price_paise"] if price_paise is None else int(price_paise)
        if price < 0 or price > 1_000_000_000_000:
            raise MarketplaceEngineError("Invalid price_paise.")

        listing_id = secrets.token_hex(16)
        evidence = {
            "channel_capabilities": _CHANNELS[norm_provider],
            "upload_checklist": [
                "Verify deliverable ZIP passed QA checks.",
                f"Review listing title ({len(listing_title)} chars) and tags ({len(clean_tags)}).",
                "Upload deliverable ZIP and preview image.",
                "Record external URL once published.",
            ],
        }

        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            if schema_version(conn) < 31:
                raise StateStorageError("State schema version 31 is required.")
            existing = conn.execute(
                "SELECT id, status FROM marketplace_listings "
                "WHERE owner_id=? AND product_id=? AND provider=? AND status != 'archived' "
                "ORDER BY created_at DESC LIMIT 1",
                (owner, product_id, norm_provider),
            ).fetchone()
            if existing is not None:
                raise MarketplaceEngineError(
                    f"Active listing '{existing['id']}' (status={existing['status']}) already exists for product on {norm_provider}; update or archive it first."
                )
            conn.execute(
                "INSERT INTO marketplace_listings(id, owner_id, product_id, provider, title, description, tags_json, price_paise, status, external_listing_id, external_url, manual_export_path, verification, evidence_json, approval_id, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,'draft','','','','unverified',?,'',?,?)",
                (
                    listing_id,
                    owner,
                    product_id,
                    norm_provider,
                    listing_title,
                    listing_desc,
                    json.dumps(clean_tags, ensure_ascii=True),
                    price,
                    self._dump_evidence(evidence),
                    now,
                    now,
                ),
            )
            self._audit(conn, now, owner, "marketplace_listing_created", "marketplace_listing", listing_id)
        return self.get_listing(token, listing_id)

    def update_listing_draft(
        self,
        token: str,
        listing_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        tags: list[str] | None = None,
        price_paise: int | None = None,
    ) -> dict[str, Any]:
        """Update editable fields of a non-published, non-archived listing."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute(
                "SELECT * FROM marketplace_listings WHERE id=? AND owner_id=?",
                (listing_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if row["status"] in {"published", "archived"}:
                raise MarketplaceEngineError(f"Cannot edit listing in status '{row['status']}'.")
            new_title = row["title"] if title is None else str(title).strip()[:200]
            if not new_title:
                raise MarketplaceEngineError("Listing title cannot be empty.")
            new_desc = row["description"] if description is None else str(description).strip()[:5000]
            new_tags = (
                json.loads(row["tags_json"])
                if tags is None
                else [str(t).strip()[:32] for t in tags[:12] if str(t).strip()]
            )
            new_price = int(row["price_paise"]) if price_paise is None else int(price_paise)
            if new_price < 0 or new_price > 1_000_000_000_000:
                raise MarketplaceEngineError("Invalid price_paise.")
            conn.execute(
                "UPDATE marketplace_listings SET title=?, description=?, tags_json=?, price_paise=?, updated_at=? WHERE id=? AND owner_id=?",
                (new_title, new_desc, json.dumps(new_tags, ensure_ascii=True), new_price, now, listing_id, owner),
            )
            self._audit(conn, now, owner, "marketplace_listing_updated", "marketplace_listing", listing_id)
        return self.get_listing(token, listing_id)

    def archive_listing(self, token: str, listing_id: str) -> dict[str, Any]:
        """Archive a listing so a replacement listing can be created for the same product/provider."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute(
                "SELECT id, status FROM marketplace_listings WHERE id=? AND owner_id=?",
                (listing_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if row["status"] == "archived":
                raise MarketplaceEngineError("Listing is already archived.")
            conn.execute(
                "UPDATE marketplace_listings SET status='archived', updated_at=? WHERE id=? AND owner_id=?",
                (now, listing_id, owner),
            )
            self._audit(conn, now, owner, "marketplace_listing_archived", "marketplace_listing", listing_id)
        return self.get_listing(token, listing_id)

    def get_listing(self, token: str, listing_id: str) -> dict[str, Any]:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            row = conn.execute(
                "SELECT * FROM marketplace_listings WHERE id=? AND owner_id=?",
                (listing_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            return self._listing_to_dict(row)

    def list_listings(self, token: str, *, product_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise MarketplaceEngineError("Invalid limit.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            if product_id:
                rows = conn.execute(
                    "SELECT * FROM marketplace_listings WHERE owner_id=? AND product_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
                    (owner, product_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM marketplace_listings WHERE owner_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
                    (owner, limit),
                ).fetchall()
            return [self._listing_to_dict(r) for r in rows]

    @staticmethod
    def _audit(conn: Any, now: int, owner: str, event: str, resource_type: str, resource_id: str) -> None:
        conn.execute(
            "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
            (now, owner, event[:120], resource_type[:80], resource_id[:120]),
        )

    def validate_channel_credentials(self, provider: str) -> dict[str, Any]:
        """Validate live API credentials/scopes for a configured marketplace channel."""
        norm_provider = "lemonsqueezy" if provider == "lemon_squeezy" else provider
        if norm_provider not in _CHANNELS:
            raise MarketplaceEngineError(f"Unsupported marketplace provider: {provider}")
        if norm_provider == "manual_export":
            return {"ok": True, "provider": "manual_export", "mode": "local_export"}
        pub = self._resolve_publisher(norm_provider)
        fetcher = self._resolve_sales_fetcher(norm_provider)
        target: Any = pub if hasattr(pub, "validate_credentials") else (fetcher if hasattr(fetcher, "validate_credentials") else None)
        if target is None:
            return {"ok": False, "provider": norm_provider, "configured": False, "detail": "Credentials not configured."}
        return dict(target.validate_credentials())

    @staticmethod
    def _factory_qa_snapshot(conn: Any, owner: str, product_id: str) -> dict[str, Any]:
        """Read and validate the latest exact-revision factory approval inside a state transaction."""
        job = conn.execute(
            "SELECT * FROM product_jobs WHERE owner_id=? AND product_id=? ORDER BY updated_at DESC, id DESC LIMIT 1",
            (owner, product_id),
        ).fetchone()
        if job is None:
            raise MarketplaceEngineError("A completed Product Factory QA job and explicit owner approval are required before publication.")
        if schema_version(conn) < 34:
            raise MarketplaceEngineError("Product Factory publication requires schema v34 exact-revision QA records.")
        if job["status"] != "completed" or job["stage"] != "ready_to_sell":
            raise MarketplaceEngineError("Product Factory QA and explicit owner approval must pass before publication.")
        approval = conn.execute(
            "SELECT id FROM state_audit WHERE actor_id=? AND event='factory_job_approved' "
            "AND resource_type='product_factory_job' AND resource_id=? ORDER BY id DESC LIMIT 1",
            (owner, job["id"]),
        ).fetchone()
        if approval is None:
            raise MarketplaceEngineError("Explicit owner approval of the Product Factory job is required before publication.")
        if not isinstance(job["package_path"], str) or not job["package_path"]:
            raise MarketplaceEngineError("The approved Product Factory package is unavailable.")
        binding = conn.execute(
            "SELECT * FROM product_specification_job_bindings WHERE job_id=? AND owner_id=?",
            (job["id"], owner),
        ).fetchone()
        if binding is None:
            raise MarketplaceEngineError("Product Factory publication requires an exact approved specification binding.")
        try:
            _root, _revision, model = ProductFactory._approved_specification_snapshot(
                conn,
                owner,
                product_id=job["product_id"],
                product_type=job["product_type"],
                specification_id=binding["specification_id"],
                revision_id=binding["revision_id"],
                expected_hash=binding["revision_hash"],
            )
            qa = json.loads(job["qa_report_json"])
        except (AccessDenied, ProductFactoryError, StateStorageError, TypeError, ValueError, KeyError) as exc:
            raise MarketplaceEngineError("The factory job no longer matches a current, owner-approved specification revision.") from exc
        if not isinstance(qa, dict) or not qa_report_valid_for_approval(
            qa,
            product_type=job["product_type"],
            revision_id=binding["revision_id"],
            revision_hash_value=binding["revision_hash"],
            acceptance_criteria=list(model.acceptance_criteria),
        ):
            raise MarketplaceEngineError("Cannot publish until all exact-revision server, acceptance, browser, and required owner-review QA gates pass.")
        package_sha = qa.get("package_sha256")
        if not isinstance(package_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", package_sha):
            raise MarketplaceEngineError("The approved package is missing its QA-bound SHA-256 digest.")
        return {
            "job_id": job["id"],
            "product_id": job["product_id"],
            "owner_id": owner,
            "product_type": job["product_type"],
            "package_path": job["package_path"],
            "package_sha256": package_sha,
            "qa_report_json": job["qa_report_json"],
            "specification_id": binding["specification_id"],
            "revision_id": binding["revision_id"],
            "revision_hash": binding["revision_hash"],
        }

    def _verified_product_factory_package(self, token: str, product_id: str) -> dict[str, Any]:
        """Require current explicit QA approval and return the exact artifact validated by that report."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            snapshot = self._factory_qa_snapshot(conn, owner, product_id)
        try:
            package_bytes = self._artifact_store.get_bytes(snapshot["owner_id"], snapshot["package_path"])
        except Exception as exc:
            raise MarketplaceEngineError("The approved Product Factory package could not be read from artifact storage.") from exc
        if not isinstance(package_bytes, bytes) or not package_bytes or len(package_bytes) > 10 * 1024 * 1024:
            raise MarketplaceEngineError("The approved Product Factory package is empty or exceeds the QA archive limit.")
        actual_hash = hashlib.sha256(package_bytes).hexdigest()
        if not hmac.compare_digest(actual_hash, snapshot["package_sha256"]):
            raise MarketplaceEngineError("The Product Factory package changed after QA approval; rerun QA before publication.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            current = self._factory_qa_snapshot(conn, owner, product_id)
            if any(
                current.get(key) != snapshot.get(key)
                for key in ("job_id", "product_id", "owner_id", "product_type", "package_path", "package_sha256", "qa_report_json", "specification_id", "revision_id", "revision_hash")
            ):
                raise MarketplaceEngineError("Product Factory approval or package binding changed during publication; reload and review QA again.")
        return {
            **snapshot,
            "package_bytes": package_bytes,
            "package_filename": self._artifact_store.display_name(snapshot["package_path"]),
        }

    def _approve_marketplace_distribution(
        self,
        token: str,
        listing: dict[str, Any],
        factory_package: dict[str, Any],
        *,
        publish_active: bool,
        operation_key: str | None,
    ) -> str:
        """Persist a short-lived, exact-package-bound owner approval before publish side effects."""
        key = operation_key if operation_key is not None else secrets.token_urlsafe(24)
        if not isinstance(key, str) or re.fullmatch(r"[A-Za-z0-9_-]{8,128}", key) is None:
            raise MarketplaceEngineError("A valid marketplace approval idempotency key is required.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            if schema_version(conn) < 36:
                raise MarketplaceEngineError("Distribution approval requires state schema v36.")
            row = conn.execute(
                "SELECT * FROM marketplace_listings WHERE id=? AND owner_id=?",
                (listing["id"], owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            try:
                current_tags = json.loads(row["tags_json"])
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise MarketplaceEngineError("Marketplace listing tags are invalid.") from exc
            if any((
                row["product_id"] != listing["product_id"],
                row["provider"] != listing["provider"],
                row["title"] != listing["title"],
                row["description"] != listing["description"],
                current_tags != listing["tags"],
                row["price_paise"] != listing["price_paise"],
            )):
                raise MarketplaceEngineError("Marketplace listing changed while its approval was being prepared.")
            current_factory = self._factory_qa_snapshot(conn, owner, listing["product_id"])
            if any(
                current_factory.get(key_name) != factory_package.get(key_name)
                for key_name in ("job_id", "package_sha256", "revision_id", "revision_hash")
            ):
                raise MarketplaceEngineError("Product Factory approval changed while marketplace approval was being prepared.")
            bound_request = {
                "action": "marketplace_publish",
                "listing_id": listing["id"],
                "product_id": row["product_id"],
                "provider": row["provider"],
                "title": row["title"],
                "description": row["description"],
                "tags": current_tags,
                "price_paise": row["price_paise"],
                "publish_active": bool(publish_active),
                "factory_job_id": current_factory["job_id"],
                "package_sha256": current_factory["package_sha256"],
                "revision_id": current_factory["revision_id"],
                "revision_hash": current_factory["revision_hash"],
            }
            request_bytes = json.dumps(
                bound_request, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode("ascii")
            request_hash = hashlib.sha256(request_bytes).digest()
            prior_key = conn.execute(
                "SELECT id,request_hash,target_type,target_id,action,status,consumed_at FROM distribution_approvals "
                "WHERE owner_id=? AND operation_key=?",
                (owner, key),
            ).fetchone()
            if prior_key is not None:
                if (
                    not hmac.compare_digest(bytes(prior_key["request_hash"]), request_hash)
                    or prior_key["target_type"] != "marketplace_listing"
                    or prior_key["target_id"] != listing["id"]
                    or prior_key["action"] != "marketplace_publish"
                    or prior_key["status"] != "consumed"
                    or prior_key["consumed_at"] is None
                ):
                    raise MarketplaceEngineError("Approval idempotency key was already used for a different distribution request.")
                if row["approval_id"] != prior_key["id"]:
                    conn.execute(
                        "UPDATE marketplace_listings SET approval_id=?,updated_at=? WHERE id=? AND owner_id=?",
                        (prior_key["id"], now, listing["id"], owner),
                    )
                return str(prior_key["id"])
            # A distinct owner confirmation gets a fresh approval record even
            # when the content is unchanged; replays with the same key returned
            # above are the only requests that reuse an approval.
            approval_id = secrets.token_hex(16)
            conn.execute(
                "INSERT INTO distribution_approvals(id,owner_id,action,target_type,target_id,request_hash,operation_key,status,created_at,expires_at,decided_at,consumed_at) "
                "VALUES(?,?,?,?,?,?,?,'consumed',?,?,?,?)",
                (approval_id, owner, "marketplace_publish", "marketplace_listing", listing["id"],
                 request_hash, key, now, min(now + 300, 4_102_444_800), now, now),
            )
            conn.execute(
                "UPDATE marketplace_listings SET approval_id=?,updated_at=? WHERE id=? AND owner_id=?",
                (approval_id, now, listing["id"], owner),
            )
            self._audit(conn, now, owner, "marketplace_distribution_approved", "marketplace_listing", listing["id"])
            return approval_id

    def approve_and_publish(
        self,
        token: str,
        listing_id: str,
        *,
        confirm_publish: bool = False,
        publish_active: bool = False,
        operation_key: str | None = None,
    ) -> dict[str, Any]:
        """Approve a listing; external work remains gated by an exact bound owner approval."""
        if type(confirm_publish) is not bool or type(publish_active) is not bool:
            raise MarketplaceEngineError("confirm_publish and publish_active must be booleans.")
        listing = self.get_listing(token, listing_id)
        if confirm_publish and listing["status"] == "published" and listing["verification"] == "externally_confirmed":
            return listing
        provider = listing["provider"]
        publisher = self._resolve_publisher(provider)

        if not confirm_publish:
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                conn.execute(
                    "UPDATE marketplace_listings SET status='approved', updated_at=? WHERE id=? AND owner_id=?",
                    (now, listing_id, owner),
                )
                self._audit(conn, now, owner, "marketplace_listing_approved", "marketplace_listing", listing_id)
            return self.get_listing(token, listing_id)

        factory_package = self._verified_product_factory_package(token, listing["product_id"])
        self._approve_marketplace_distribution(
            token,
            listing,
            factory_package,
            publish_active=publish_active,
            operation_key=operation_key,
        )

        if publisher is not None and _CHANNELS[provider]["supports_api_publish"]:
            publish_payload = dict(listing)
            publish_payload["publish_active"] = bool(publish_active)
            publish_payload["package_bytes"] = factory_package["package_bytes"]
            publish_payload["package_filename"] = factory_package["package_filename"]
            try:
                res = publisher(publish_payload)
                ext_id = str(res.get("external_id") or res.get("external_listing_id") or "").strip()
                ext_url = str(res.get("external_url") or "").strip()
                if not ext_id or not ext_url.startswith("https://"):
                    raise MarketplaceEngineError("Marketplace adapter did not return a verified external_id and https external_url.")
                readback_verified = bool(res.get("readback_verified"))
                if not readback_verified and hasattr(publisher, "fetch_listing"):
                    rb = publisher.fetch_listing(ext_id)
                    res = {**res, **rb}
                    readback_verified = bool(rb.get("readback_verified"))
                comparison = self._compare_listing_readback(listing, res, expected_active=bool(publish_active))
                ev = dict(listing["evidence"])
                ev["readback_comparison"] = comparison
                ev["readback_matched"] = comparison["matched"]
                if not comparison["matched"]:
                    ev["last_error"] = f"Provider read-back field mismatch: {comparison['mismatches']}"
                    with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                        conn.execute(
                            "UPDATE marketplace_listings SET status='publish_failed', verification='unverified', evidence_json=?, updated_at=? WHERE id=? AND owner_id=?",
                            (self._dump_evidence(ev), now, listing_id, owner),
                        )
                        self._audit(conn, now, owner, "marketplace_listing_mismatch", "marketplace_listing", listing_id)
                    raise MarketplaceEngineError(f"Provider read-back verification failed: {comparison['mismatches']}")
                remote_status = str(res.get("remote_status") or "draft").strip().lower()
                is_live = readback_verified and remote_status in {"active", "published", "live"}
                local_status = "published" if is_live else "approved"
                verification = "externally_confirmed" if is_live else "unverified"
                ev["remote_status"] = remote_status
                ev["readback_verified"] = readback_verified
                ev["verified_at"] = int(time.time())
                if "file_uploaded" in res:
                    ev["file_uploaded"] = bool(res["file_uploaded"])
                with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                    dup_ext = conn.execute(
                        "SELECT id FROM marketplace_listings WHERE owner_id=? AND provider=? AND external_listing_id=? AND id != ? AND status != 'archived' LIMIT 1",
                        (owner, provider, ext_id[:200], listing_id),
                    ).fetchone()
                    if dup_ext is not None:
                        raise MarketplaceEngineError(f"External listing '{ext_id}' is already linked to listing '{dup_ext['id']}'.")
                    conn.execute(
                        "UPDATE marketplace_listings SET status=?, verification=?, external_listing_id=?, external_url=?, evidence_json=?, updated_at=? WHERE id=? AND owner_id=?",
                        (local_status, verification, ext_id[:200], ext_url[:2048], self._dump_evidence(ev), now, listing_id, owner),
                    )
                    self._audit(
                        conn,
                        now,
                        owner,
                        "marketplace_listing_published" if is_live else "marketplace_listing_staged_readback",
                        "marketplace_listing",
                        listing_id,
                    )
                return self.get_listing(token, listing_id)
            except Exception as exc:
                if isinstance(exc, MarketplaceEngineError) and "read-back verification failed" in str(exc):
                    raise
                ev = dict(listing["evidence"])
                ev["last_error"] = str(exc)[:500]
                with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                    conn.execute(
                        "UPDATE marketplace_listings SET status='publish_failed', evidence_json=?, updated_at=? WHERE id=? AND owner_id=?",
                        (self._dump_evidence(ev), now, listing_id, owner),
                    )
                    self._audit(conn, now, owner, "marketplace_listing_publish_failed", "marketplace_listing", listing_id)
                raise MarketplaceEngineError(str(exc)) from exc

        # Honest fallback: write manual export JSON pack via ArtifactStore (never mark externally published without confirmation)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            export_payload = json.dumps(
                {
                    "provider": provider,
                    "title": listing["title"],
                    "description": listing["description"],
                    "tags": listing["tags"],
                    "price_paise": listing["price_paise"],
                    "checklist": listing["evidence"].get("upload_checklist", []),
                    "note": "Manual marketplace upload required; do not treat as published until external listing is confirmed.",
                },
                indent=2,
                ensure_ascii=True,
            ).encode("utf-8")
            export_ref = self._artifact_store.put_bytes(
                owner,
                "marketplace_exports",
                f"{listing_id}.json",
                export_payload,
            )
            conn.execute(
                "UPDATE marketplace_listings SET status='manual_publication_required', verification='manual_export_ready', manual_export_path=?, updated_at=? WHERE id=? AND owner_id=?",
                (export_ref, now, listing_id, owner),
            )
            self._audit(conn, now, owner, "marketplace_manual_export", "marketplace_listing", listing_id)
        return self.get_listing(token, listing_id)

    def verify_listing_status(self, token: str, listing_id: str) -> dict[str, Any]:
        """Re-read a published/staged external listing directly from its marketplace provider."""
        listing = self.get_listing(token, listing_id)
        ext_id = listing["external_listing_id"]
        if not ext_id:
            raise MarketplaceEngineError("Listing has no external_listing_id to verify.")
        publisher = self._resolve_publisher(listing["provider"])
        if publisher is not None and hasattr(publisher, "fetch_listing"):
            rb = publisher.fetch_listing(ext_id)
            remote_status = str(rb.get("remote_status") or "draft").strip().lower()
            comparison = self._compare_listing_readback(listing, rb, expected_active=None)
            is_live = (
                bool(rb.get("readback_verified"))
                and remote_status in {"active", "published", "live"}
                and comparison["matched"]
            )
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                ev = dict(listing["evidence"])
                ev["remote_status"] = remote_status
                ev["readback_verified"] = bool(rb.get("readback_verified"))
                ev["readback_comparison"] = comparison
                ev["readback_matched"] = comparison["matched"]
                ev["verified_at"] = now
                conn.execute(
                    "UPDATE marketplace_listings SET status=?, verification=?, external_url=?, evidence_json=?, updated_at=? WHERE id=? AND owner_id=?",
                    (
                        "published" if is_live else "approved",
                        "externally_confirmed" if is_live else "unverified",
                        str(rb.get("external_url") or listing["external_url"])[:2048],
                        self._dump_evidence(ev),
                        now,
                        listing_id,
                        owner,
                    ),
                )
                self._audit(
                    conn,
                    now,
                    owner,
                    "marketplace_listing_verified" if comparison["matched"] else "marketplace_listing_mismatch",
                    "marketplace_listing",
                    listing_id,
                )
            return self.get_listing(token, listing_id)
        if listing["external_url"].startswith("https://"):
            http_status = self._verify_public_listing_url(listing["external_url"])
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                ev = dict(listing["evidence"])
                ev["url_http_status"] = http_status
                ev["url_verified_at"] = now
                conn.execute(
                    "UPDATE marketplace_listings SET evidence_json=?, updated_at=? WHERE id=? AND owner_id=?",
                    (self._dump_evidence(ev), now, listing_id, owner),
                )
                self._audit(conn, now, owner, "marketplace_listing_url_verified", "marketplace_listing", listing_id)
            return self.get_listing(token, listing_id)
        raise MarketplaceEngineError("No provider read-back adapter or https URL available to verify listing.")

    def _verify_public_listing_url(self, url: str) -> int:
        try:
            validate_public_fetch_url(url)
        except Exception as exc:
            raise MarketplaceEngineError(f"Unsafe or invalid external_url: {exc}") from exc
        req = urllib.request.Request(url, headers={"User-Agent": "ai-earn-marketplace/1.0"}, method="GET")
        try:
            resp = self._url_opener(req, timeout=_HTTP_TIMEOUT_SECONDS)
            try:
                status = resp.getcode()
                if type(status) is not int or not 200 <= status < 300:
                    raise MarketplaceEngineError(f"External URL check returned HTTP {status}.")
                _ = resp.read(4096)
                return status
            finally:
                resp.close()
        except MarketplaceEngineError:
            raise
        except Exception as exc:
            raise MarketplaceEngineError(f"External URL verification failed: {exc}") from exc

    def record_manual_publication(
        self,
        token: str,
        listing_id: str,
        *,
        external_url: str,
        external_id: str = "",
        verify_url: bool = False,
        operation_key: str | None = None,
    ) -> dict[str, Any]:
        """Allow the owner to record an external URL after manually uploading the export pack."""
        if type(verify_url) is not bool:
            raise MarketplaceEngineError("verify_url must be a boolean.")
        if not isinstance(external_url, str) or not isinstance(external_id, str):
            raise MarketplaceEngineError("external_url and external_id must be strings.")
        url = external_url.strip()
        if not url.startswith("https://") or len(url) > 2048:
            raise MarketplaceEngineError("external_url must be a valid https:// URL.")
        try:
            validate_public_fetch_url(url)
        except Exception as exc:
            raise MarketplaceEngineError(f"external_url blocked by URL safety check: {exc}") from exc
        listing_snapshot = self.get_listing(token, listing_id)
        factory_package = self._verified_product_factory_package(token, listing_snapshot["product_id"])
        self._approve_marketplace_distribution(
            token,
            listing_snapshot,
            factory_package,
            publish_active=True,
            operation_key=operation_key,
        )
        verified_status: int | None = None
        if verify_url:
            verified_status = self._verify_public_listing_url(url)
        # Recheck the QA-bound bytes after any network verification and immediately before commit.
        factory_package = self._verified_product_factory_package(token, listing_snapshot["product_id"])
        clean_ext_id = (external_id or "manual").strip()[:200]
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute("SELECT provider, evidence_json, product_id FROM marketplace_listings WHERE id=? AND owner_id=?", (listing_id, owner)).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            current_factory_package = self._factory_qa_snapshot(conn, owner, row["product_id"])
            if any(
                current_factory_package.get(key) != factory_package.get(key)
                for key in ("job_id", "product_id", "owner_id", "product_type", "package_path", "package_sha256", "qa_report_json", "specification_id", "revision_id", "revision_hash")
            ):
                raise MarketplaceEngineError("Product Factory QA approval changed during manual publication; reload and review again.")
            if clean_ext_id != "manual":
                dup_ext = conn.execute(
                    "SELECT id FROM marketplace_listings WHERE owner_id=? AND provider=? AND external_listing_id=? AND id != ? AND status != 'archived' LIMIT 1",
                    (owner, row["provider"], clean_ext_id, listing_id),
                ).fetchone()
                if dup_ext is not None:
                    raise MarketplaceEngineError(f"External listing '{clean_ext_id}' is already linked to listing '{dup_ext['id']}'.")
            dup_url = conn.execute(
                "SELECT id FROM marketplace_listings WHERE owner_id=? AND provider=? AND external_url=? AND id != ? AND status != 'archived' LIMIT 1",
                (owner, row["provider"], url, listing_id),
            ).fetchone()
            if dup_url is not None:
                raise MarketplaceEngineError(f"External URL '{url}' is already linked to listing '{dup_url['id']}'.")
            ev = json.loads(row["evidence_json"]) if row["evidence_json"] else {}
            if verified_status is not None:
                ev["url_http_status"] = verified_status
                ev["url_verified_at"] = now
            conn.execute(
                "UPDATE marketplace_listings SET status='published', verification='externally_confirmed', external_listing_id=?, external_url=?, evidence_json=?, updated_at=? WHERE id=? AND owner_id=?",
                (clean_ext_id, url, self._dump_evidence(ev), now, listing_id, owner),
            )
            self._audit(conn, now, owner, "marketplace_manual_published", "marketplace_listing", listing_id)
        return self.get_listing(token, listing_id)

    @staticmethod
    def _convert_minor_to_paise(amount_minor: int, currency: str, fx_rates: dict[str, float] | None) -> tuple[int, str | None]:
        cur = (currency or "INR").strip().upper()
        if cur in {"INR", "RS", "₹"}:
            return amount_minor, None
        rate = None
        if fx_rates and cur in fx_rates:
            rate = float(fx_rates[cur])
        else:
            env_val = os.environ.get(f"AI_EARN_FX_{cur}_INR", "").strip()
            if env_val:
                try:
                    rate = float(env_val)
                except ValueError:
                    rate = None
        if rate is None or rate <= 0:
            return amount_minor, f"Missing FX rate for {cur}->INR; recorded minor units unscaled pending FX verification."
        return max(0, min(1_000_000_000_000, int(round(amount_minor * rate)))), None

    def sync_marketplace_sales(
        self,
        token: str,
        *,
        provider: str,
        product_id: str | None = None,
        limit: int = 50,
        fx_rates: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        """Synchronize orders, discounts, taxes, fees, and refunds from a marketplace API into ProductSales & Finance."""
        norm_provider = "lemonsqueezy" if provider == "lemon_squeezy" else provider
        if norm_provider not in _CHANNELS or not _CHANNELS[norm_provider]["supports_sales_sync"]:
            raise MarketplaceEngineError(f"Marketplace provider '{provider}' does not support API sales sync.")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise MarketplaceEngineError("Invalid limit.")
        if product_id is not None:
            self._products.get(token, product_id)
        fetcher = self._resolve_sales_fetcher(norm_provider)
        if fetcher is None:
            raise MarketplaceEngineError(f"Sales sync credentials/fetcher not configured for '{norm_provider}'.")

        orders = fetcher(limit)
        listings = self.list_listings(token, product_id=product_id, limit=100)
        by_ext_id: dict[str, str] = {}
        fallback_pid = product_id or (listings[0]["product_id"] if len(listings) == 1 else "")
        for lst in listings:
            if lst["provider"] == norm_provider and lst["external_listing_id"]:
                by_ext_id[lst["external_listing_id"]] = lst["product_id"]

        synced_orders: list[dict[str, Any]] = []
        warnings: list[str] = []
        seen_order_ids: set[str] = set()
        duplicate_count = 0
        unmatched_count = 0
        total_gross = 0
        total_discount = 0
        total_tax = 0
        total_fee = 0
        total_gateway_fee = 0
        total_refund = 0

        for order in orders:
            ext_order_id = re.sub(r"[^A-Za-z0-9_.-]", "_", str(order.get("external_order_id") or "").strip())[:80]
            if not ext_order_id:
                continue
            if ext_order_id in seen_order_ids:
                duplicate_count += 1
                continue
            seen_order_ids.add(ext_order_id)

            ext_listing_id = str(order.get("external_listing_id") or "").strip()
            target_pid = by_ext_id.get(ext_listing_id) or fallback_pid
            if not target_pid:
                unmatched_count += 1
                continue
            qty = max(1, min(10_000, int(order.get("quantity") or 1)))
            cur = str(order.get("currency") or "INR").upper()
            gross_raw = max(0, min(1_000_000_000_000, int(order.get("gross_paise") or 0)))
            disc_raw = max(0, min(gross_raw, int(order.get("discount_paise") or 0)))
            tax_raw = max(0, min(gross_raw, int(order.get("tax_paise") or 0)))
            fee_raw = max(0, min(gross_raw, int(order.get("fee_paise") or 0)))
            gw_fee_raw = max(0, min(gross_raw, int(order.get("gateway_fee_paise") or 0)))
            refund_raw = max(0, min(gross_raw, int(order.get("refund_paise") or 0)))

            gross, fx_warn = self._convert_minor_to_paise(gross_raw, cur, fx_rates)
            if fx_warn and fx_warn not in warnings:
                warnings.append(fx_warn)
            discount, _ = self._convert_minor_to_paise(disc_raw, cur, fx_rates)
            tax, _ = self._convert_minor_to_paise(tax_raw, cur, fx_rates)
            fee, _ = self._convert_minor_to_paise(fee_raw, cur, fx_rates)
            gw_fee, _ = self._convert_minor_to_paise(gw_fee_raw, cur, fx_rates)
            refund, _ = self._convert_minor_to_paise(refund_raw, cur, fx_rates)

            sale_at = max(0, min(4102444800, int(order.get("sale_at") or int(time.time()))))
            ev_url = str(order.get("evidence_url") or "").strip()[:2048]
            order_status = str(order.get("status") or "pending").lower()
            sale_verif = "verified" if (order_status == "settled" and ev_url.startswith("https://")) else "unverified"

            if order_status == "settled" and fee == 0 and gw_fee == 0 and norm_provider in {"shopify", "etsy"}:
                msg = f"{norm_provider} order {ext_order_id} returned 0 fee; reconcile payout/gateway fees from statement."
                if len(warnings) < 20:
                    warnings.append(msg)

            sale_id = self._sales.record(
                token,
                target_pid,
                qty,
                gross,
                sale_at,
                operation_key=f"sync_sale_{norm_provider}_{ext_order_id}",
                evidence_url=ev_url if ev_url.startswith("https://") else "",
                verification=sale_verif,
                currency="INR",
            )
            pay_id = self._payments.create(
                token,
                gross,
                provider="manual",
                provider_ref=f"{norm_provider}:{ext_order_id}"[:128],
                verified=0,
                operation_key=f"sync_pay_{norm_provider}_{ext_order_id}",
            )
            if order_status in {"settled", "refunded"}:
                self._payments.mark_received(
                    token,
                    pay_id,
                    verified=0,
                    operation_key=f"sync_pay_recv_{norm_provider}_{ext_order_id}",
                )
            if order_status == "settled":
                self._payments.mark_settled(
                    token,
                    pay_id,
                    verified=0,
                    operation_key=f"sync_pay_settle_{norm_provider}_{ext_order_id}",
                )
            elif order_status == "refunded":
                self._payments.mark_refunded(
                    token,
                    pay_id,
                    operation_key=f"sync_pay_refund_{norm_provider}_{ext_order_id}",
                )
            fee_id = ""
            if fee > 0:
                fee_id = self._fees.create(
                    token,
                    fee,
                    "platform",
                    payment_id=pay_id,
                    verified=0,
                    operation_key=f"sync_fee_{norm_provider}_{ext_order_id}",
                )
            gw_fee_id = ""
            if gw_fee > 0:
                gw_fee_id = self._fees.create(
                    token,
                    gw_fee,
                    "gateway",
                    payment_id=pay_id,
                    verified=0,
                    operation_key=f"sync_gwfee_{norm_provider}_{ext_order_id}",
                )
            tax_id = ""
            if tax > 0:
                tax_id = self._fees.create(
                    token,
                    tax,
                    "other",
                    payment_id=pay_id,
                    verified=0,
                    operation_key=f"sync_tax_{norm_provider}_{ext_order_id}",
                )
            refund_id = ""
            if refund > 0:
                refund_id = self._refunds.create(
                    token,
                    pay_id,
                    refund,
                    reason=f"Marketplace refund ({norm_provider})",
                    verified=0,
                    operation_key=f"sync_ref_{norm_provider}_{ext_order_id}",
                )

            total_gross += gross
            total_discount += discount
            total_tax += tax
            total_fee += fee
            total_gateway_fee += gw_fee
            total_refund += refund
            synced_orders.append({
                "external_order_id": ext_order_id,
                "product_id": target_pid,
                "sale_id": sale_id,
                "payment_id": pay_id,
                "fee_id": fee_id,
                "gateway_fee_id": gw_fee_id,
                "tax_id": tax_id,
                "refund_id": refund_id,
                "currency": cur,
                "gross_paise": gross,
                "discount_paise": discount,
                "tax_paise": tax,
                "fee_paise": fee,
                "gateway_fee_paise": gw_fee,
                "refund_paise": refund,
                "net_estimated_paise": max(0, gross - fee - gw_fee - tax - refund),
                "status": order_status,
                "sale_verification": sale_verif,
                "payment_verified": 0,
            })

        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            self._audit(conn, now, owner, f"marketplace_sales_synced:{norm_provider}", "marketplace_sync", f"{norm_provider}:{len(synced_orders)}")

        return {
            "provider": norm_provider,
            "synced_at": int(time.time()),
            "fetched_count": len(orders),
            "synced_count": len(synced_orders),
            "duplicate_skipped_count": duplicate_count,
            "unmatched_count": unmatched_count,
            "total_gross_paise": total_gross,
            "total_discount_paise": total_discount,
            "total_tax_paise": total_tax,
            "total_fee_paise": total_fee,
            "total_gateway_fee_paise": total_gateway_fee,
            "total_refund_paise": total_refund,
            "net_proceeds_estimated_paise": max(0, total_gross - total_fee - total_gateway_fee - total_tax - total_refund),
            "warnings": warnings,
            "synced_orders": synced_orders,
            "note": "Payment records remain verified=0 until operator confirms bank settlement.",
        }

    # ---- Phase G: Marketing Studio ----

    def generate_marketing_pack(
        self,
        token: str,
        *,
        product_id: str,
        audience: str = "Independent builders and freelancers",
        tone: str = "clear, practical, zero-hype",
    ) -> dict[str, Any]:
        """Generate editable SEO, launch plan, promo posts, and FAQ drafts for a product."""
        product = self._products.get(token, product_id)
        title = product["title"]
        desc = product["description"]
        price_inr = product["price_paise"] / 100.0
        slug_tag = title.lower().split()[0] if title.split() else "toolkit"
        tags = [slug_tag, "digital-product", "workflow", "template", "checklist", "productivity", "automation", "starter-kit"]

        assets_spec = [
            (
                "seo_title",
                f"SEO Titles & Listing Copy — {title}",
                (
                    f"Primary Title: {title} — Ready-to-Use Toolkit\n"
                    f"Alt Title: Practical {title} for {audience}\n\n"
                    f"Hook: Save hours with a QA-checked {title} built for {audience}.\n"
                    f"Suggested Price Display: INR {price_inr:,.2f}\n"
                    f"Tone: {tone}\n\nDescription:\n{desc}"
                ),
            ),
            (
                "launch_plan",
                f"7-Day Launch Checklist — {title}",
                (
                    "Day 1: Verify QA report & download ZIP test on clean folder.\n"
                    "Day 2: Publish listing draft with preview visual & FAQ.\n"
                    "Day 3: Share problem-first walkthrough post to warm contacts.\n"
                    "Day 5: Follow up with early testers & collect honest feedback.\n"
                    "Day 7: Review conversion metrics and refine title/FAQ."
                ),
            ),
            (
                "promo_post",
                f"Social & Email Drafts — {title}",
                (
                    f"[LinkedIn/X Draft]\nBuilt '{title}' to solve a concrete bottleneck for {audience}: {desc[:180]}.\n"
                    "Includes complete files, setup guide, and sample data. Review & edit before posting.\n\n"
                    f"[Email Launch Draft]\nSubject: Practical toolkit: {title}\n"
                    f"Hi there,\nIf you handle {desc[:120]}, I packaged a clean starter kit ({title}) you can inspect right away."
                ),
            ),
            (
                "faq",
                f"Buyer FAQ — {title}",
                (
                    "Q: What is included in the download?\n"
                    "A: The main deliverable file(s), preview visual, README, USAGE guide, VERSION, LICENSE, and CHANGELOG.\n\n"
                    "Q: Are sample values marked?\n"
                    "A: Yes, all placeholder/example values are clearly labeled [SAMPLE] so you can replace them safely."
                ),
            ),
        ]

        created: list[dict[str, Any]] = []
        tags_json = json.dumps(tags, ensure_ascii=True)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            if schema_version(conn) < 31:
                raise StateStorageError("State schema version 31 is required.")
            for asset_type, asset_title, content in assets_spec:
                aid = secrets.token_hex(16)
                conn.execute(
                    "INSERT INTO marketing_assets(id, owner_id, product_id, asset_type, title, content, tags_json, status, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,'draft',?,?)",
                    (aid, owner, product_id, asset_type, asset_title[:200], content[:16000], tags_json, now, now),
                )
                created.append({
                    "id": aid,
                    "product_id": product_id,
                    "asset_type": asset_type,
                    "title": asset_title[:200],
                    "content": content,
                    "tags": tags,
                    "status": "draft",
                    "created_at": now,
                    "updated_at": now,
                })
        return {"product_id": product_id, "assets": created}

    def list_marketing_assets(self, token: str, *, product_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise MarketplaceEngineError("Invalid limit.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            if product_id:
                rows = conn.execute(
                    "SELECT * FROM marketing_assets WHERE owner_id=? AND product_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
                    (owner, product_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM marketing_assets WHERE owner_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
                    (owner, limit),
                ).fetchall()
            return [
                {**dict(r), "tags": json.loads(r["tags_json"])}
                for r in rows
            ]

    def update_marketing_asset(self, token: str, asset_id: str, *, title: str | None = None, content: str | None = None, status: str | None = None) -> dict[str, Any]:
        if status is not None and status not in {"draft", "approved", "archived"}:
            raise MarketplaceEngineError("Invalid marketing asset status.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute("SELECT * FROM marketing_assets WHERE id=? AND owner_id=?", (asset_id, owner)).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            new_title = row["title"] if title is None else title.strip()[:200]
            new_content = row["content"] if content is None else content[:16000]
            new_status = row["status"] if status is None else status
            conn.execute(
                "UPDATE marketing_assets SET title=?, content=?, status=?, updated_at=? WHERE id=? AND owner_id=?",
                (new_title, new_content, new_status, now, asset_id, owner),
            )
            updated = conn.execute("SELECT * FROM marketing_assets WHERE id=? AND owner_id=?", (asset_id, owner)).fetchone()
            return {**dict(updated), "tags": json.loads(updated["tags_json"])}

    @staticmethod
    def _listing_to_dict(row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "product_id": row["product_id"],
            "provider": row["provider"],
            "channel": row["provider"],
            "title": row["title"],
            "description": row["description"],
            "tags": json.loads(row["tags_json"]),
            "price_paise": row["price_paise"],
            "status": row["status"],
            "external_listing_id": row["external_listing_id"],
            "external_url": row["external_url"],
            "manual_export_path": row["manual_export_path"],
            "verification": row["verification"],
            "evidence": json.loads(row["evidence_json"]),
            "approval_id": row["approval_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
