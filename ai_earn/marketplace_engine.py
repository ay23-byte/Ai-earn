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

import json
import os
import re
import secrets
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .auth import AccessDenied, AuthService
from .products import Products
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError

_HTTP_TIMEOUT_SECONDS = 12
_MAX_API_RESPONSE_BYTES = 262_144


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
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirectHandler(),
    ).open(request, timeout=timeout)


class ShopifyAdminPublisher:
    """Official Shopify Admin REST API product draft/publish adapter."""

    def __init__(
        self,
        *,
        shop: str,
        access_token: str,
        opener: Callable[..., Any] | None = None,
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

    def __call__(self, listing: dict[str, Any]) -> dict[str, Any]:
        url = f"https://{self._shop}.myshopify.com/admin/api/2024-10/products.json"
        price_str = f"{(int(listing.get('price_paise') or 0) / 100):.2f}"
        body_payload = {
            "product": {
                "title": str(listing.get("title") or "")[:200],
                "body_html": str(listing.get("description") or "")[:5000],
                "tags": ", ".join(listing.get("tags") or []),
                "status": "draft",
                "variants": [{"price": price_str}],
            }
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body_payload, ensure_ascii=True).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "X-Shopify-Access-Token": self._token,
            },
            method="POST",
        )
        resp = self._opener(req, timeout=_HTTP_TIMEOUT_SECONDS)
        try:
            status = resp.getcode()
            if type(status) is int and not 200 <= status < 300:
                raise MarketplaceEngineError(f"Shopify API returned HTTP {status}.")
            raw = resp.read(_MAX_API_RESPONSE_BYTES + 1)
        finally:
            resp.close()
        if not isinstance(raw, bytes) or len(raw) > _MAX_API_RESPONSE_BYTES:
            raise MarketplaceEngineError("Shopify response exceeded 256 KB safety limit.")
        data = json.loads(raw.decode("utf-8"))
        prod = data.get("product") if isinstance(data, dict) else None
        if not isinstance(prod, dict) or not prod.get("id"):
            raise MarketplaceEngineError("Shopify response missing created product id.")
        pid = str(prod["id"])
        handle = str(prod.get("handle") or pid).strip("/")
        ext_url = f"https://{self._shop}.myshopify.com/admin/products/{urllib.parse.quote(pid)}"
        if handle and prod.get("status") == "active":
            ext_url = f"https://{self._shop}.myshopify.com/products/{urllib.parse.quote(handle)}"
        return {"external_id": pid, "external_url": ext_url}


class EtsyOpenAPIPublisher:
    """Official Etsy Open API v3 draft listing adapter."""

    def __init__(
        self,
        *,
        shop_id: str,
        api_key: str,
        oauth_token: str,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        clean_shop_id = shop_id.strip()
        if not re.fullmatch(r"[0-9]{1,20}", clean_shop_id):
            raise MarketplaceEngineError("Invalid Etsy shop_id.")
        if not api_key.strip() or not oauth_token.strip():
            raise MarketplaceEngineError("Etsy API key and OAuth token are required.")
        self._shop_id = clean_shop_id
        self._api_key = api_key.strip()
        self._oauth_token = oauth_token.strip()
        self._opener: Callable[..., Any] = opener if opener is not None else _default_marketplace_opener

    def __call__(self, listing: dict[str, Any]) -> dict[str, Any]:
        url = f"https://openapi.etsy.com/v3/application/shops/{self._shop_id}/listings"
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
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=True).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "x-api-key": self._api_key,
                "Authorization": f"Bearer {self._oauth_token}",
            },
            method="POST",
        )
        resp = self._opener(req, timeout=_HTTP_TIMEOUT_SECONDS)
        try:
            status = resp.getcode()
            if type(status) is int and not 200 <= status < 300:
                raise MarketplaceEngineError(f"Etsy API returned HTTP {status}.")
            raw = resp.read(_MAX_API_RESPONSE_BYTES + 1)
        finally:
            resp.close()
        if not isinstance(raw, bytes) or len(raw) > _MAX_API_RESPONSE_BYTES:
            raise MarketplaceEngineError("Etsy response exceeded 256 KB safety limit.")
        data = json.loads(raw.decode("utf-8"))
        lid = str(data.get("listing_id") or "").strip() if isinstance(data, dict) else ""
        if not lid:
            raise MarketplaceEngineError("Etsy response missing listing_id.")
        ext_url = str(data.get("url") or f"https://www.etsy.com/listing/{urllib.parse.quote(lid)}").strip()
        if not ext_url.startswith("https://"):
            ext_url = f"https://www.etsy.com/listing/{urllib.parse.quote(lid)}"
        return {"external_id": lid, "external_url": ext_url}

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
    custom = os.environ.get("AI_EARN_ARTIFACTS_DIR", "").strip()
    root = (Path(custom).expanduser().resolve() / "marketplace_exports") if custom else (Path.home() / ".ai_earn" / "artifacts" / "marketplace_exports").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


class MarketplaceEngine:
    """Marketplace listing lifecycle & AI Marketing Studio."""

    def __init__(
        self,
        auth: AuthService,
        state: StateStorage,
        *,
        publishers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] | None = None,
    ) -> None:
        self._auth = auth
        self._state = state
        self._products = Products(auth, state)
        self._publishers = dict(publishers or {})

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

    def list_supported_channels(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for k, v in _CHANNELS.items():
            configured = k == "manual_export" or self._resolve_publisher(k) is not None
            out.append({"provider": k, "channel": k, "configured": configured, **v})
        return out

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
            if conn.execute("PRAGMA user_version").fetchone()[0] < 31:
                raise StateStorageError("State schema version 31 is required.")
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
                    json.dumps(evidence, ensure_ascii=True),
                    now,
                    now,
                ),
            )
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

    def approve_and_publish(self, token: str, listing_id: str, *, confirm_publish: bool = False) -> dict[str, Any]:
        """Approve a listing; execute API publish ONLY if confirm_publish=True and an authorized publisher exists, otherwise write manual export pack."""
        listing = self.get_listing(token, listing_id)
        provider = listing["provider"]
        publisher = self._resolve_publisher(provider)

        if not confirm_publish:
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                conn.execute(
                    "UPDATE marketplace_listings SET status='approved', updated_at=? WHERE id=? AND owner_id=?",
                    (now, listing_id, owner),
                )
            return self.get_listing(token, listing_id)

        if publisher is not None and _CHANNELS[provider]["supports_api_publish"]:
            try:
                res = publisher(listing)
                ext_id = str(res.get("external_id") or res.get("external_listing_id") or "").strip()
                ext_url = str(res.get("external_url") or "").strip()
                if not ext_id or not ext_url.startswith("https://"):
                    raise MarketplaceEngineError("Marketplace adapter did not return a verified external_id and https external_url.")
                with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                    conn.execute(
                        "UPDATE marketplace_listings SET status='published', verification='externally_confirmed', external_listing_id=?, external_url=?, updated_at=? WHERE id=? AND owner_id=?",
                        (ext_id[:200], ext_url[:2048], now, listing_id, owner),
                    )
                return self.get_listing(token, listing_id)
            except Exception as exc:
                ev = dict(listing["evidence"])
                ev["last_error"] = str(exc)[:500]
                with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                    conn.execute(
                        "UPDATE marketplace_listings SET status='publish_failed', evidence_json=?, updated_at=? WHERE id=? AND owner_id=?",
                        (json.dumps(ev, ensure_ascii=True), now, listing_id, owner),
                    )
                raise MarketplaceEngineError(str(exc)) from exc

        # Honest fallback: write local manual export JSON pack (never mark externally published without confirmation)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            owner_dir = _exports_root() / owner
            owner_dir.mkdir(parents=True, exist_ok=True)
            export_path = (owner_dir / f"{listing_id}.json").resolve()
            export_path.write_text(
                json.dumps(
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
                ),
                encoding="utf-8",
            )
            conn.execute(
                "UPDATE marketplace_listings SET status='manual_publication_required', verification='manual_export_ready', manual_export_path=?, updated_at=? WHERE id=? AND owner_id=?",
                (str(export_path), now, listing_id, owner),
            )
        return self.get_listing(token, listing_id)

    def record_manual_publication(
        self,
        token: str,
        listing_id: str,
        *,
        external_url: str,
        external_id: str = "",
    ) -> dict[str, Any]:
        """Allow the owner to record an external URL after manually uploading the export pack."""
        url = (external_url or "").strip()
        if not url.startswith("https://") or len(url) > 2048:
            raise MarketplaceEngineError("external_url must be a valid https:// URL.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute("SELECT 1 FROM marketplace_listings WHERE id=? AND owner_id=?", (listing_id, owner)).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            conn.execute(
                "UPDATE marketplace_listings SET status='published', verification='externally_confirmed', external_listing_id=?, external_url=?, updated_at=? WHERE id=? AND owner_id=?",
                ((external_id or "manual")[:200], url, now, listing_id, owner),
            )
        return self.get_listing(token, listing_id)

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
            if conn.execute("PRAGMA user_version").fetchone()[0] < 31:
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
