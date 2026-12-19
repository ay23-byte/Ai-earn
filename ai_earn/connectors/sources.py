"""Unified permitted opportunity source adapters (Phase B).

Provides a common SourceAdapter interface for real permitted feeds/APIs
(GitHub public issue/bounty search API, permitted RSS/Atom feeds, and manual URL
imports) with strict SSRF guards, bounded reads, canonical URL deduplication,
per-source rate limits, isolated error handling, and explicit verification labels.

Never scrapes protected pages, never bypasses CAPTCHA/robots/ToS, and never
generates fake Upwork/Fiverr listings.
"""

from __future__ import annotations

import abc
import datetime
import email.utils
import hashlib
import ipaddress
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable

from .base import ConnectorError, _connector_id, _owner_id
from .errors import normalize_error
from .safe_http import open_request
from .throttle import Throttle

_MAX_RESPONSE_BYTES = 262_144  # 256 KB strict cap
_HTTP_TIMEOUT_SECONDS = 10
_TRACKING_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "ref", "fbclid", "gclid", "mc_cid", "mc_eid",
})
_SUPPORTED_CATEGORIES = frozenset({
    "freelance",
    "software_contract",
    "research_internship",
    "paid_competition",
    "hackathon",
    "grant_fellowship",
    "bug_bounty",
    "public_tender",
    "remote_contract",
    "digital_services",
})
_VERIFICATION_STATES = frozenset({
    "discovered",
    "source_checked",
    "independently_verified",
    "suspicious",
    "expired",
    "pursuing",
    "rejected",
    "archived",
})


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


def _default_public_opener(request: urllib.request.Request, *, timeout: int = _HTTP_TIMEOUT_SECONDS) -> Any:
    """Fetch without proxies/redirects and pin the validated DNS result to the socket."""
    return open_request(request, timeout=timeout)


def _strip_control(text: str, *, allow_newlines: bool = False) -> str:
    if not isinstance(text, str):
        return ""
    out_chars: list[str] = []
    for ch in text:
        code = ord(ch)
        if code == 127:
            continue
        if code < 32 and not (allow_newlines and ch in "\n\t"):
            out_chars.append(" ")
        else:
            out_chars.append(ch)
    return "".join(out_chars).strip()


def _strip_html(text: str) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return _strip_control(cleaned)


def canonicalize_url(raw_url: str) -> str:
    """Validate and canonicalize an HTTP(S) URL for safe deduplication."""
    if not isinstance(raw_url, str):
        raise ConnectorError("URL must be a string.")
    url = raw_url.strip()
    if not 1 <= len(url) <= 2048 or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        raise ConnectorError("Invalid source URL.")
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ConnectorError("Source URL must use http or https.")
    host = (parsed.hostname or "").lower()
    if not host or parsed.username is not None or parsed.password is not None:
        raise ConnectorError("Invalid source URL host.")
    port = f":{parsed.port}" if parsed.port else ""
    path = parsed.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    query_pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
    ]
    query_pairs.sort()
    query = urllib.parse.urlencode(query_pairs)
    return urllib.parse.urlunsplit((scheme, f"{host}{port}", path, query, ""))


def validate_public_fetch_url(raw_url: str) -> str:
    """Reject SSRF targets (loopback, private, link-local, multicast, metadata)."""
    canon = canonicalize_url(raw_url)
    parsed = urllib.parse.urlsplit(canon)
    host = (parsed.hostname or "").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise ConnectorError("Private or loopback hosts are not allowed for feed fetching.")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise ConnectorError("Private or reserved IP addresses are not allowed.")
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            for info in infos:
                addr = info[4][0]
                if not isinstance(addr, str):
                    continue
                ip_obj = ipaddress.ip_address(addr.split("%")[0])
                if (
                    ip_obj.is_private
                    or ip_obj.is_loopback
                    or ip_obj.is_link_local
                    or ip_obj.is_multicast
                    or ip_obj.is_reserved
                    or ip_obj.is_unspecified
                ):
                    raise ConnectorError("Feed host resolved to a non-public IP address.")
        except ConnectorError:
            raise
        except OSError:
            # Offline environments may not resolve DNS; opener/transport will fail safely if invoked.
            pass
    return canon


def _parse_timestamp(value: Any) -> int:
    if isinstance(value, int) and 0 <= value <= 4_102_444_800:
        return value
    if not isinstance(value, str) or not value.strip():
        return 0
    txt = value.strip()
    try:
        iso = txt.replace("Z", "+00:00")
        dt = datetime.datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        ts = int(dt.timestamp())
        return max(0, min(ts, 4_102_444_800))
    except Exception:
        pass
    try:
        dt2 = email.utils.parsedate_to_datetime(txt)
        if dt2.tzinfo is None:
            dt2 = dt2.replace(tzinfo=datetime.timezone.utc)
        ts = int(dt2.timestamp())
        return max(0, min(ts, 4_102_444_800))
    except Exception:
        return 0


class SourceAdapter(abc.ABC):
    """Standard opportunity source adapter interface (Phase B 5.2)."""

    def __init__(self, *, throttle: Throttle | None = None) -> None:
        self._throttle = throttle or Throttle(limit=10, window_seconds=60)
        self._last_successful_sync: int = 0
        self._error_status: str = ""
        self._revoked: bool = False

    @property
    @abc.abstractmethod
    def source_id(self) -> str: ...

    @property
    @abc.abstractmethod
    def source_name(self) -> str: ...

    @property
    @abc.abstractmethod
    def supported_categories(self) -> tuple[str, ...]: ...

    @property
    def last_successful_sync(self) -> int:
        return self._last_successful_sync

    @property
    def error_status(self) -> str:
        return self._error_status

    def connection_status(self) -> dict[str, Any]:
        if self._revoked:
            return {
                "source_id": self.source_id,
                "source_name": self.source_name,
                "status": "revoked",
                "connected": False,
                "last_successful_sync": self._last_successful_sync,
                "error_status": self._error_status or "revoked",
            }
        if self._error_status:
            return {
                "source_id": self.source_id,
                "source_name": self.source_name,
                "status": "error",
                "connected": False,
                "last_successful_sync": self._last_successful_sync,
                "error_status": self._error_status,
            }
        return {
            "source_id": self.source_id,
            "source_name": self.source_name,
            "status": "connected",
            "connected": True,
            "last_successful_sync": self._last_successful_sync,
            "error_status": "",
        }

    def rate_limit(self, owner_id: str) -> None:
        _owner_id(owner_id)
        _connector_id(self.source_id)
        self._throttle.check(owner_id, self.source_id)

    def revoke(self) -> None:
        self._revoked = True
        self._error_status = "revoked"

    @abc.abstractmethod
    def fetch_raw(self, *, limit: int = 20) -> list[dict[str, Any]]: ...

    @abc.abstractmethod
    def normalize(self, raw_item: dict[str, Any], *, checked_at: int | None = None) -> dict[str, Any]: ...

    def deduplicate(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen_urls: set[str] = set()
        seen_titles: set[str] = set()
        out: list[dict[str, Any]] = []
        for item in items:
            raw_canon = item.get("canonical_url")
            canon = str(raw_canon) if raw_canon else canonicalize_url(str(item.get("source_url", "")))
            norm_title = re.sub(r"[^a-z0-9]+", " ", str(item.get("title", "")).lower()).strip()
            if canon in seen_urls or (norm_title and norm_title in seen_titles):
                continue
            seen_urls.add(canon)
            if norm_title:
                seen_titles.add(norm_title)
            out.append(item)
        return out

    def fetch_opportunities(self, *, owner_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        if self._revoked:
            raise ConnectorError(f"Source '{self.source_id}' is revoked.")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ConnectorError("Invalid fetch limit (1..100).")
        if owner_id is not None:
            self.rate_limit(owner_id)
        try:
            raw_items = self.fetch_raw(limit=limit)
            now = int(time.time())
            normalized = [self.normalize(item, checked_at=now) for item in raw_items[:limit]]
            deduped = self.deduplicate(normalized)
            self._last_successful_sync = now
            self._error_status = ""
            return deduped
        except Exception as exc:
            err = normalize_error(exc)
            self._error_status = str(err)[:300]
            raise err


class GitHubPublicBountySource(SourceAdapter):
    """Official GitHub REST Search Issues adapter for public bounties & contract issues."""

    def __init__(
        self,
        *,
        query: str = 'is:issue is:open (bounty OR "help wanted" OR paid) sort:updated-desc',
        token: str | None = None,
        throttle: Throttle | None = None,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(throttle=throttle)
        clean_q = _strip_control(query)
        if not 1 <= len(clean_q) <= 256:
            raise ConnectorError("Invalid GitHub search query.")
        self._query = clean_q
        self._token = token.strip() if isinstance(token, str) and token.strip() else os.environ.get("AI_EARN_GITHUB_TOKEN", "").strip()
        self._opener: Callable[..., Any] = opener if opener is not None else _default_public_opener

    @property
    def source_id(self) -> str:
        return "github-public"

    @property
    def source_name(self) -> str:
        return "GitHub Public Issues & Bounties (api.github.com)"

    @property
    def supported_categories(self) -> tuple[str, ...]:
        return ("software_contract", "bug_bounty", "freelance", "paid_competition")

    def fetch_raw(self, *, limit: int = 20) -> list[dict[str, Any]]:
        params = {"q": self._query, "per_page": min(50, limit), "page": 1}
        url = "https://api.github.com/search/issues?" + urllib.parse.urlencode(params)
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "Ai-earn-local-workspace/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            resp = self._opener(req, timeout=_HTTP_TIMEOUT_SECONDS)
            try:
                status = resp.getcode()
                if type(status) is int and status == 403:
                    raise ConnectorError("GitHub public API rate limit reached; retry later.")
                if type(status) is int and not 200 <= status < 300:
                    raise ConnectorError(f"GitHub API returned HTTP {status}.")
                payload_bytes = resp.read(_MAX_RESPONSE_BYTES + 1)
            finally:
                resp.close()
        except ConnectorError:
            raise
        except Exception:
            raise ConnectorError("Unable to reach api.github.com.") from None
        if not isinstance(payload_bytes, bytes) or len(payload_bytes) > _MAX_RESPONSE_BYTES:
            raise ConnectorError("GitHub response exceeded 256 KB safety cap.")
        try:
            data = json.loads(payload_bytes.decode("utf-8"))
        except Exception as exc:
            raise ConnectorError("Invalid JSON from GitHub API.") from exc
        items = data.get("items", []) if isinstance(data, dict) else []
        if not isinstance(items, list):
            raise ConnectorError("Invalid GitHub items payload.")
        out: list[dict[str, Any]] = []
        for entry in items[:limit]:
            if isinstance(entry, dict):
                out.append({str(k): v for k, v in entry.items()})
        return out

    def normalize(self, raw_item: dict[str, Any], *, checked_at: int | None = None) -> dict[str, Any]:
        now = checked_at or int(time.time())
        title = _strip_control(str(raw_item.get("title") or "Untitled GitHub issue"))[:200]
        url = canonicalize_url(str(raw_item.get("html_url") or ""))
        body = _strip_control(str(raw_item.get("body") or ""), allow_newlines=True)[:2000]
        labels = [
            _strip_control(str(lbl.get("name", "")))
            for lbl in (raw_item.get("labels") or [])
            if isinstance(lbl, dict) and lbl.get("name")
        ]
        tags = ",".join(dict.fromkeys([t.lower().replace(" ", "-") for t in labels if t]))[:500]
        # Extract explicit INR/USD bounty hint if present in title/body without fabricating
        budget_paise = 0
        m_inr = re.search(r"(?:₹|INR)\s*([0-9][0-9,]{1,9})", f"{title} {body}", re.IGNORECASE)
        if m_inr:
            budget_paise = min(int(m_inr.group(1).replace(",", "")) * 100, 1_000_000_000_000)
        pub_ts = _parse_timestamp(raw_item.get("created_at"))
        category = "bug_bounty" if "bounty" in f"{title} {tags}".lower() else "software_contract"
        return {
            "opportunity_id": hashlib.sha256(url.encode("utf-8")).hexdigest()[:32],
            "title": title,
            "description": body or "Public GitHub issue retrieved from api.github.com.",
            "source": self.source_id,
            "source_url": url,
            "canonical_url": url,
            "category": category,
            "required_skills": tags or "python,git",
            "budget_paise": budget_paise,
            "currency": "INR",
            "deadline_at": 0,
            "location": "Global",
            "eligibility": "Public GitHub contributor",
            "remote_status": "remote",
            "payment_method": "unspecified_by_issue",
            "published_at": pub_ts,
            "last_checked_at": now,
            "evidence": f"Retrieved from api.github.com ({raw_item.get('repository_url', 'public repo')})",
            "risk_level": "medium" if budget_paise == 0 else "low",
            "verification_status": "source_checked",
        }


class RSSJobFeedSource(SourceAdapter):
    """Permitted RSS 2.0 / Atom opportunity feed adapter (no scraping, SSRF-checked)."""

    def __init__(
        self,
        *,
        feed_url: str,
        source_id: str = "rss-feed",
        source_name: str = "Permitted RSS Opportunity Feed",
        category: str = "remote_contract",
        throttle: Throttle | None = None,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(throttle=throttle)
        _connector_id(source_id)
        self._source_id = source_id
        self._source_name = _strip_control(source_name)[:120] or "RSS Feed"
        self._feed_url = validate_public_fetch_url(feed_url)
        self._category = category if category in _SUPPORTED_CATEGORIES else "remote_contract"
        self._opener: Callable[..., Any] = opener if opener is not None else _default_public_opener

    @property
    def source_id(self) -> str:
        return self._source_id

    @property
    def source_name(self) -> str:
        return self._source_name

    @property
    def supported_categories(self) -> tuple[str, ...]:
        return (self._category,)

    def fetch_raw(self, *, limit: int = 20) -> list[dict[str, Any]]:
        url = validate_public_fetch_url(self._feed_url)
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
                "User-Agent": "Ai-earn-local-workspace/1.0",
            },
            method="GET",
        )
        try:
            resp = self._opener(req, timeout=_HTTP_TIMEOUT_SECONDS)
            try:
                status = resp.getcode()
                if type(status) is int and not 200 <= status < 300:
                    raise ConnectorError(f"RSS feed returned HTTP {status}.")
                raw_bytes = resp.read(_MAX_RESPONSE_BYTES + 1)
            finally:
                resp.close()
        except ConnectorError:
            raise
        except Exception:
            raise ConnectorError("Unable to fetch permitted RSS feed.") from None
        if not isinstance(raw_bytes, bytes) or len(raw_bytes) > _MAX_RESPONSE_BYTES:
            raise ConnectorError("RSS feed exceeded 256 KB safety limit.")
        try:
            root = ET.fromstring(raw_bytes.decode("utf-8", errors="replace"))
        except ET.ParseError as exc:
            raise ConnectorError("Feed did not return valid RSS/Atom XML.") from exc

        entries: list[dict[str, Any]] = []
        # RSS 2.0 <channel><item>
        for item in root.findall(".//item")[:limit]:
            entries.append({
                "title": (item.findtext("title") or "").strip(),
                "link": (item.findtext("link") or "").strip(),
                "description": (item.findtext("description") or "").strip(),
                "pubDate": (item.findtext("pubDate") or "").strip(),
                "category": ",".join(c.text.strip() for c in item.findall("category") if c.text),
            })
        if not entries:
            # Atom <entry>
            for elem in root.iter():
                if elem.tag.endswith("}entry") or elem.tag == "entry":
                    link_val = ""
                    title_val = ""
                    summary_val = ""
                    updated_val = ""
                    for child in elem:
                        tag = child.tag.split("}")[-1]
                        if tag == "title" and child.text:
                            title_val = child.text.strip()
                        elif tag == "link":
                            href = child.attrib.get("href", "").strip()
                            if href:
                                link_val = href
                            elif child.text:
                                link_val = child.text.strip()
                        elif tag in {"summary", "content"} and child.text:
                            summary_val = child.text.strip()
                        elif tag in {"updated", "published"} and child.text:
                            updated_val = child.text.strip()
                    if title_val and link_val:
                        entries.append({
                            "title": title_val,
                            "link": link_val,
                            "description": summary_val,
                            "pubDate": updated_val,
                            "category": "",
                        })
                    if len(entries) >= limit:
                        break
        return entries[:limit]

    def normalize(self, raw_item: dict[str, Any], *, checked_at: int | None = None) -> dict[str, Any]:
        now = checked_at or int(time.time())
        title = _strip_control(str(raw_item.get("title") or "Untitled listing"))[:200]
        url = canonicalize_url(str(raw_item.get("link") or ""))
        desc = _strip_html(str(raw_item.get("description") or ""))[:2000]
        tags = _strip_control(str(raw_item.get("category") or ""))[:500]
        pub_ts = _parse_timestamp(raw_item.get("pubDate"))
        return {
            "opportunity_id": hashlib.sha256(url.encode("utf-8")).hexdigest()[:32],
            "title": title,
            "description": desc or "Opportunity retrieved from permitted RSS/Atom feed.",
            "source": self.source_id,
            "source_url": url,
            "canonical_url": url,
            "category": self._category,
            "required_skills": tags,
            "budget_paise": 0,
            "currency": "INR",
            "deadline_at": 0,
            "location": "Unspecified",
            "eligibility": "See original listing",
            "remote_status": "remote" if "remote" in f"{title} {desc}".lower() else "unspecified",
            "payment_method": "unspecified",
            "published_at": pub_ts,
            "last_checked_at": now,
            "evidence": f"Retrieved from permitted feed {self._feed_url}",
            "risk_level": "medium",
            "verification_status": "source_checked",
        }


class ManualURLSource(SourceAdapter):
    """Manual URL / opportunity import adapter for sources without permitted APIs."""

    def __init__(self, entries: list[dict[str, Any]] | None = None, *, throttle: Throttle | None = None) -> None:
        super().__init__(throttle=throttle)
        self._entries = list(entries or [])

    @property
    def source_id(self) -> str:
        return "manual-url"

    @property
    def source_name(self) -> str:
        return "Manual URL Import (User-Submitted)"

    @property
    def supported_categories(self) -> tuple[str, ...]:
        return tuple(sorted(_SUPPORTED_CATEGORIES))

    def fetch_raw(self, *, limit: int = 20) -> list[dict[str, Any]]:
        return self._entries[:limit]

    def normalize(self, raw_item: dict[str, Any], *, checked_at: int | None = None) -> dict[str, Any]:
        now = checked_at or int(time.time())
        title = _strip_control(str(raw_item.get("title") or ""))[:200]
        if not title:
            raise ConnectorError("Manual opportunity requires a title.")
        url = canonicalize_url(str(raw_item.get("source_url") or raw_item.get("url") or ""))
        cat = str(raw_item.get("category") or "freelance")
        if cat not in _SUPPORTED_CATEGORIES:
            cat = "freelance"
        budget = raw_item.get("budget_paise", 0)
        if type(budget) is not int or not 0 <= budget <= 1_000_000_000_000:
            raise ConnectorError("Invalid budget_paise.")
        return {
            "opportunity_id": hashlib.sha256(url.encode("utf-8")).hexdigest()[:32],
            "title": title,
            "description": _strip_control(str(raw_item.get("description") or ""), allow_newlines=True)[:2000],
            "source": self.source_id,
            "source_url": url,
            "canonical_url": url,
            "category": cat,
            "required_skills": _strip_control(str(raw_item.get("skill_tags") or raw_item.get("required_skills") or ""))[:500],
            "budget_paise": budget,
            "currency": "INR",
            "deadline_at": int(raw_item.get("deadline_at") or 0),
            "location": _strip_control(str(raw_item.get("location") or "Unspecified"))[:120],
            "eligibility": _strip_control(str(raw_item.get("eligibility") or "User-verified eligibility"))[:200],
            "remote_status": _strip_control(str(raw_item.get("remote_status") or "unspecified"))[:40],
            "payment_method": _strip_control(str(raw_item.get("payment_method") or "unspecified"))[:60],
            "published_at": _parse_timestamp(raw_item.get("published_at")),
            "last_checked_at": now,
            "evidence": "Manual URL import by owner (unverified until checked)",
            "risk_level": str(raw_item.get("risk_level") or "unknown") if raw_item.get("risk_level") in {"low", "medium", "high", "unknown"} else "unknown",
            "verification_status": "discovered",
        }
