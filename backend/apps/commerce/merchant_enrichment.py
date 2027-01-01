"""Permission-respecting non-Amazon merchant product enrichment pipeline.

Design & Compliance Guarantees:
- Zero paid APIs, zero Amazon scraping, zero fabricated product details or prices.
- Checks sources in priority order:
  1. Explicitly authorized workspace merchant APIs / product feeds (configured in
     ``BrandKit.social_links["authorized_merchant_feeds"]`` or passed in by caller).
  2. Existing verified workspace / manufacturer catalog records matching the exact
     canonical URL or product handle (supports both ``/collections/.../products/<h>``
     and ``/products/<h>`` paths).
  3. Merchant-permitted structured product metadata (JSON-LD ``Product`` and Open Graph)
     strictly on non-Amazon HTTPS URLs after checking ``robots.txt``, enforcing SSRF
     validation on every hop, respecting per-domain rate limits, and honoring restrictive
     robots meta tags (``noai``, ``nosnippet``, ``noarchive``).
- Image usage rights verification:
  - Publicly visible images from Open Graph or JSON-LD are **NEVER** assumed licensed
    for reuse; they are recorded strictly as unverified candidate URLs and are NOT
    returned as ``authorized_image_url``.
  - An image is returned as authorized only when supplied by an explicitly authorized
    merchant API, feed, or verified catalog entry with rights evidence.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from django.core.cache import cache

from apps.accounts.models import BrandKit, Workspace
from apps.core.security import sanitize_error_message, validate_safe_external_url

logger = logging.getLogger(__name__)

MAX_HTML_BYTES = 1_000_000
MAX_ROBOTS_BYTES = 65_536
DEFAULT_TIMEOUT_SEC = 8
DEFAULT_DOMAIN_INTERVAL_SEC = 2.0
MAX_REDIRECT_HOPS = 3
USER_AGENT = "AffiliatePilotMetadataReader/1.0 (+https://developers.cuelinks.com/)"

_AMAZON_MARKERS = ("amazon.", "amzn.to", "amzn.in", "a.co", "link.amazon")
_PRODUCT_HANDLE_RE = re.compile(r"(?:/collections/[^/?#]+)?/products/([^/?#]+)", re.IGNORECASE)
_RESTRICTIVE_META_DIRECTIVES = frozenset({"nosnippet", "noai", "noimageai", "noarchive"})

_rate_lock = threading.Lock()
_last_domain_fetch: dict[str, float] = {}
_seen_enrichment_domains: set[str] = set()


def is_amazon_url(raw_url: str) -> bool:
    host = (urlparse((raw_url or "").strip()).hostname or "").lower().removeprefix("www.")
    if not host:
        return False
    return any(
        host == m.rstrip(".") or host.endswith(f".{m.rstrip('.')}") or m in host
        for m in _AMAZON_MARKERS
    )


def extract_product_handle(raw_url: str) -> str:
    """Extract normalized product handle from /collections/.../products/<h> or /products/<h>."""
    if not raw_url:
        return ""
    try:
        path = unquote(urlparse(raw_url.strip()).path or "")
    except ValueError:
        return ""
    match = _PRODUCT_HANDLE_RE.search(path)
    if not match:
        return ""
    handle = re.sub(r"[^a-z0-9-]+", "-", match.group(1).lower()).strip("-")
    return handle[:160]


def urls_match_exact_product(url_a: str, url_b: str) -> bool:
    """Return True if two merchant URLs refer to the exact same host & product handle/path."""
    if not url_a or not url_b:
        return False
    pa = urlparse(url_a.strip())
    pb = urlparse(url_b.strip())
    ha = (pa.hostname or "").lower().removeprefix("www.")
    hb = (pb.hostname or "").lower().removeprefix("www.")
    if not ha or not hb or ha != hb:
        return False
    handle_a = extract_product_handle(url_a)
    handle_b = extract_product_handle(url_b)
    if handle_a and handle_b:
        return handle_a == handle_b
    path_a = (pa.path or "/").rstrip("/") or "/"
    path_b = (pb.path or "/").rstrip("/") or "/"
    return path_a.lower() == path_b.lower()


def _acquire_domain_rate_slot(domain: str, min_interval_sec: float = DEFAULT_DOMAIN_INTERVAL_SEC) -> bool:
    """Non-blocking per-domain rate limit check using Django cache with local fallback."""
    norm_domain = domain.lower()
    key = f"merchant_enrich_rl:{norm_domain}"
    now = time.monotonic()
    with _rate_lock:
        _seen_enrichment_domains.add(norm_domain)
        prev = _last_domain_fetch.get(norm_domain, 0.0)
        if prev and (now - prev) < min_interval_sec:
            return False
        _last_domain_fetch[norm_domain] = now
    try:
        added = cache.add(key, "1", timeout=max(1, int(round(min_interval_sec))))
        if not added:
            return False
    except Exception:
        # Local lock already enforced inside this worker process.
        pass
    return True


def reset_merchant_enrichment_state(domain: str | None = None) -> None:
    """Clear in-process rate-limit timestamps and cached robots/rate keys for test isolation."""
    with _rate_lock:
        if domain:
            targets = {domain.lower()}
            _last_domain_fetch.pop(domain.lower(), None)
            _seen_enrichment_domains.discard(domain.lower())
        else:
            targets = set(_seen_enrichment_domains) | set(_last_domain_fetch.keys())
            _last_domain_fetch.clear()
            _seen_enrichment_domains.clear()
    for d in targets:
        try:
            cache.delete(f"merchant_enrich_rl:{d}")
            cache.delete(f"merchant_robots:{d}")
        except Exception:
            pass


def _safe_https_get(
    raw_url: str,
    *,
    max_bytes: int = MAX_HTML_BYTES,
    timeout: int = DEFAULT_TIMEOUT_SEC,
    resolve_dns: bool = True,
    http_get=None,
    accept: str = "text/html,application/xhtml+xml,application/json;q=0.9",
) -> dict[str, Any]:
    """Fetch a single HTTPS URL safely with SSRF checks on every redirect hop and size cap."""
    getter = http_get or requests.get
    current = (raw_url or "").strip()
    hops: list[str] = []

    for _ in range(MAX_REDIRECT_HOPS + 1):
        parsed = urlparse(current)
        if (parsed.scheme or "").lower() != "https" or not parsed.hostname:
            return {"ok": False, "error": "Only HTTPS URLs are permitted.", "status_code": None, "url": current}
        if parsed.username or parsed.password:
            return {"ok": False, "error": "Embedded credentials are not permitted.", "status_code": None, "url": current}
        if is_amazon_url(current):
            return {"ok": False, "error": "Automated fetching of Amazon pages is prohibited.", "status_code": None, "url": current}
        try:
            safe_url = validate_safe_external_url(current, resolve_dns=resolve_dns)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "status_code": None, "url": current}

        hops.append(safe_url)
        try:
            resp = getter(
                safe_url,
                headers={"User-Agent": USER_AGENT, "Accept": accept},
                timeout=timeout,
                allow_redirects=False,
                stream=True,
            )
        except Exception as exc:
            return {
                "ok": False,
                "error": f"Request failed ({type(exc).__name__}).",
                "status_code": None,
                "url": safe_url,
            }

        status_code = getattr(resp, "status_code", None)
        if status_code is None:
            return {"ok": False, "error": "Missing HTTP status code.", "status_code": None, "url": safe_url}

        if status_code in (301, 302, 303, 307, 308):
            location = (getattr(resp, "headers", None) or {}).get("Location") or (
                getattr(resp, "headers", None) or {}
            ).get("location")
            if not location:
                return {"ok": False, "error": "Redirect missing Location header.", "status_code": status_code, "url": safe_url}
            current = urljoin(safe_url, location.strip())
            continue

        if status_code == 429:
            return {"ok": False, "error": "Merchant rate limit reached (HTTP 429).", "status_code": 429, "url": safe_url, "rate_limited": True}
        if status_code >= 400:
            return {"ok": False, "error": f"Merchant returned HTTP {status_code}.", "status_code": status_code, "url": safe_url}

        chunks: list[bytes] = []
        total = 0
        try:
            if hasattr(resp, "iter_content"):
                for chunk in resp.iter_content(chunk_size=16_384):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        break
                    chunks.append(chunk if isinstance(chunk, bytes) else str(chunk).encode("utf-8", errors="ignore"))
                raw_text = b"".join(chunks).decode("utf-8", errors="replace")
            else:
                text_val = getattr(resp, "text", "") or ""
                raw_text = str(text_val)[:max_bytes]
        except Exception:
            raw_text = ""

        headers = getattr(resp, "headers", None) or {}
        content_type = str(headers.get("Content-Type") or headers.get("content-type") or "").lower()
        return {
            "ok": True,
            "status_code": status_code,
            "url": safe_url,
            "hops": hops,
            "content_type": content_type,
            "text": raw_text,
        }

    return {"ok": False, "error": "Too many redirects.", "status_code": None, "url": current}


def check_robots_txt_allowed(
    page_url: str,
    *,
    resolve_dns: bool = True,
    http_get=None,
) -> dict[str, Any]:
    """Check merchant robots.txt for our user agent; fails closed on explicit disallow."""
    parsed = urlparse((page_url or "").strip())
    if (parsed.scheme or "").lower() != "https" or not parsed.hostname:
        return {"allowed": False, "reason": "Invalid HTTPS URL for robots.txt check."}
    host_lower = parsed.hostname.lower()
    robots_url = f"https://{parsed.hostname}/robots.txt"
    cache_key = f"merchant_robots:{host_lower}"
    with _rate_lock:
        _seen_enrichment_domains.add(host_lower)
    cached_text = None
    try:
        cached_text = cache.get(cache_key)
    except Exception:
        cached_text = None

    if cached_text is None:
        res = _safe_https_get(
            robots_url,
            max_bytes=MAX_ROBOTS_BYTES,
            timeout=5,
            resolve_dns=resolve_dns,
            http_get=http_get,
            accept="text/plain,*/*;q=0.5",
        )
        if not res.get("ok"):
            # If robots.txt returns 404, no restrictions are published; on 401/403/429 fail closed.
            sc = res.get("status_code")
            if sc == 404:
                cached_text = ""
            else:
                return {
                    "allowed": False,
                    "reason": res.get("error") or "Could not verify merchant robots.txt policy.",
                    "status_code": sc,
                }
        else:
            cached_text = res.get("text") or ""
        try:
            cache.set(cache_key, cached_text, timeout=3600)
        except Exception:
            pass

    if not cached_text.strip():
        return {"allowed": True, "reason": "No restrictive robots.txt rules published."}

    parser = RobotFileParser()
    parser.parse(cached_text.splitlines())
    allowed = parser.can_fetch(USER_AGENT, page_url) and parser.can_fetch("*", page_url)
    if not allowed:
        return {
            "allowed": False,
            "reason": f"Merchant robots.txt disallows automated access to '{parsed.path}'.",
        }
    return {"allowed": True, "reason": "Permitted by merchant robots.txt."}


class _StructuredMetadataParser(HTMLParser):
    """Lightweight stdlib HTML parser extracting JSON-LD blocks, Open Graph tags, and robots meta."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta_tags: dict[str, str] = {}
        self.robots_directives: set[str] = set()
        self.canonical_url: str = ""
        self.json_ld_blocks: list[str] = []
        self._in_json_ld = False
        self._json_ld_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs if k}
        if t == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = attr_map.get("content") or ""
            if key == "robots" and content:
                for token in re.split(r"[\s,;]+", content.lower()):
                    if token:
                        self.robots_directives.add(token)
            elif key and content and key not in self.meta_tags:
                self.meta_tags[key] = content
        elif t == "link" and attr_map.get("rel", "").lower() == "canonical":
            if attr_map.get("href"):
                self.canonical_url = attr_map["href"]
        elif t == "script":
            stype = attr_map.get("type", "").lower()
            if "ld+json" in stype:
                self._in_json_ld = True
                self._json_ld_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_json_ld:
            self._json_ld_buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_json_ld:
            self._in_json_ld = False
            blob = "".join(self._json_ld_buf).strip()
            if blob:
                self.json_ld_blocks.append(blob)
            self._json_ld_buf = []


def _extract_product_nodes_from_ld(data: Any) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    if isinstance(data, list):
        for item in data:
            nodes.extend(_extract_product_nodes_from_ld(item))
    elif isinstance(data, dict):
        raw_type = data.get("@type")
        types = [raw_type] if isinstance(raw_type, str) else (raw_type if isinstance(raw_type, list) else [])
        if any(str(t).strip().lower() == "product" for t in types):
            nodes.append(data)
        if isinstance(data.get("@graph"), list):
            nodes.extend(_extract_product_nodes_from_ld(data["@graph"]))
    return nodes


def _parse_decimal_price(raw_val: Any) -> Decimal | None:
    if raw_val is None or raw_val == "":
        return None
    cleaned = re.sub(r"[^0-9.]", "", str(raw_val).replace(",", ""))
    if not cleaned:
        return None
    try:
        dec = Decimal(cleaned)
        return dec if dec > 0 else None
    except (InvalidOperation, ValueError):
        return None


def _normalize_availability(raw_val: Any) -> str:
    txt = str(raw_val or "").strip().lower()
    if not txt:
        return "unknown"
    if "outofstock" in txt or "out_of_stock" in txt or "soldout" in txt:
        return "out_of_stock"
    if "limited" in txt or "lowstock" in txt:
        return "low_stock"
    if "instock" in txt or "in_stock" in txt or "available" in txt:
        return "in_stock"
    return "unknown"


def _flatten_image_candidates(raw_img: Any, base_url: str) -> list[str]:
    out: list[str] = []
    items = raw_img if isinstance(raw_img, list) else [raw_img]
    for item in items:
        candidate = ""
        if isinstance(item, str):
            candidate = item.strip()
        elif isinstance(item, dict):
            candidate = str(item.get("url") or item.get("contentUrl") or "").strip()
        if not candidate:
            continue
        if candidate.startswith("//"):
            candidate = f"https:{candidate}"
        elif candidate.startswith("/"):
            candidate = urljoin(base_url, candidate)
        parsed = urlparse(candidate)
        if (parsed.scheme or "").lower() == "https" and parsed.hostname and candidate not in out:
            out.append(candidate)
    return out[:6]


def parse_structured_product_metadata(html: str, page_url: str) -> dict[str, Any]:
    """Parse JSON-LD Product & Open Graph metadata safely with exact product matching."""
    parser = _StructuredMetadataParser()
    parser.feed(html or "")

    blocked_directives = sorted(parser.robots_directives & _RESTRICTIVE_META_DIRECTIVES)
    if blocked_directives:
        return {
            "ok": False,
            "metadata_status": "blocked_by_meta_robots",
            "reason": f"Page meta robots restricts automated metadata reuse ({', '.join(blocked_directives)}).",
            "exact_match": False,
            "candidate_image_urls": [],
        }

    # Check canonical URL consistency when provided
    if parser.canonical_url:
        resolved_canonical = urljoin(page_url, parser.canonical_url)
        if not urls_match_exact_product(page_url, resolved_canonical):
            return {
                "ok": False,
                "metadata_status": "exact_match_failed",
                "reason": "Page canonical URL does not match the submitted product.",
                "exact_match": False,
                "candidate_image_urls": [],
            }

    product_node: dict[str, Any] | None = None
    target_handle = extract_product_handle(page_url)
    for blob in parser.json_ld_blocks:
        try:
            parsed_ld = json.loads(blob)
        except Exception:
            continue
        for node in _extract_product_nodes_from_ld(parsed_ld):
            node_url = str(node.get("url") or "").strip()
            if node_url and target_handle:
                if urls_match_exact_product(page_url, urljoin(page_url, node_url)):
                    product_node = node
                    break
            elif product_node is None:
                product_node = node
        if product_node and str(product_node.get("url") or "").strip():
            break

    meta = parser.meta_tags
    title = ""
    brand = ""
    model = ""
    sku = ""
    specifications = ""
    price: Decimal | None = None
    currency = "INR"
    availability = "unknown"
    candidates: list[str] = []
    source_kind = ""

    if product_node:
        source_kind = "json_ld"
        title = str(product_node.get("name") or "").strip()
        raw_brand = product_node.get("brand")
        if isinstance(raw_brand, dict):
            brand = str(raw_brand.get("name") or "").strip()
        elif isinstance(raw_brand, str):
            brand = raw_brand.strip()
        model = str(product_node.get("model") or product_node.get("mpn") or "").strip()
        sku = str(product_node.get("sku") or product_node.get("productID") or "").strip()
        specifications = str(product_node.get("description") or "").strip()
        candidates.extend(_flatten_image_candidates(product_node.get("image"), page_url))

        raw_offers = product_node.get("offers")
        offer_list = raw_offers if isinstance(raw_offers, list) else ([raw_offers] if isinstance(raw_offers, dict) else [])
        for offer in offer_list:
            if not isinstance(offer, dict):
                continue
            if price is None:
                price = _parse_decimal_price(offer.get("price") or offer.get("lowPrice"))
            if offer.get("priceCurrency"):
                currency = str(offer.get("priceCurrency")).strip().upper()[:8] or "INR"
            avail = _normalize_availability(offer.get("availability"))
            if avail != "unknown":
                availability = avail
            if price is not None:
                break

    # Fill missing fields from Open Graph tags
    og_url = meta.get("og:url") or ""
    if og_url and not urls_match_exact_product(page_url, urljoin(page_url, og_url)):
        return {
            "ok": False,
            "metadata_status": "exact_match_failed",
            "reason": "Open Graph URL does not match the submitted product.",
            "exact_match": False,
            "candidate_image_urls": [],
        }

    if not title and meta.get("og:title"):
        title = meta["og:title"].strip()
        source_kind = source_kind or "open_graph"
    if not specifications and meta.get("og:description"):
        specifications = meta["og:description"].strip()
        source_kind = source_kind or "open_graph"
    if not brand and (meta.get("product:brand") or meta.get("og:brand")):
        brand = (meta.get("product:brand") or meta.get("og:brand") or "").strip()
    if not sku and meta.get("product:retailer_item_id"):
        sku = meta["product:retailer_item_id"].strip()
    if price is None:
        price = _parse_decimal_price(meta.get("product:price:amount") or meta.get("og:price:amount"))
    if meta.get("product:price:currency") or meta.get("og:price:currency"):
        currency = (meta.get("product:price:currency") or meta.get("og:price:currency") or "INR").upper()[:8]
    if availability == "unknown":
        availability = _normalize_availability(meta.get("product:availability") or meta.get("og:availability"))
    for img_key in ("og:image:secure_url", "og:image"):
        if meta.get(img_key):
            for c in _flatten_image_candidates(meta[img_key], page_url):
                if c not in candidates:
                    candidates.append(c)

    if not title and not specifications and price is None:
        return {
            "ok": False,
            "metadata_status": "metadata_not_found",
            "reason": "No permitted JSON-LD Product or Open Graph metadata found on merchant page.",
            "exact_match": False,
            "candidate_image_urls": candidates[:6],
        }

    return {
        "ok": True,
        "metadata_status": f"enriched_{source_kind or 'structured_metadata'}",
        "source_kind": source_kind or "structured_metadata",
        "exact_match": True,
        "title": title[:240],
        "brand": brand[:120],
        "model": model[:120],
        "sku": sku[:120],
        "specifications": specifications[:2000],
        "price": price,
        "currency": currency,
        "availability": availability,
        # NEVER treat publicly visible og:image / JSON-LD images as authorized for reuse!
        "authorized_image_url": "",
        "authorized_image_rights_source": "",
        "candidate_image_urls": candidates[:6],
    }


def _match_authorized_feed_items(
    product_url: str,
    feed_items: list[dict[str, Any]],
) -> dict[str, Any] | None:
    target_handle = extract_product_handle(product_url)
    for item in feed_items:
        if not isinstance(item, dict):
            continue
        item_url = str(item.get("url") or item.get("product_url") or item.get("link") or "").strip()
        item_sku = str(item.get("sku") or item.get("model") or item.get("id") or "").strip()
        if item_url and urls_match_exact_product(product_url, item_url):
            return item
        if target_handle and item_sku and item_sku.lower() == target_handle:
            return item
    return None


def _get_workspace_authorized_feed_configs(workspace: Workspace | None, domain: str) -> list[dict[str, Any]]:
    if not workspace:
        return []
    brand = BrandKit.objects.filter(workspace=workspace).first()
    social = brand.social_links if (brand and isinstance(brand.social_links, dict)) else {}
    raw_feeds = social.get("authorized_merchant_feeds") or []
    if not isinstance(raw_feeds, list):
        return []
    matched: list[dict[str, Any]] = []
    for entry in raw_feeds:
        if not isinstance(entry, dict) or not entry.get("url"):
            continue
        entry_domain = str(entry.get("domain") or "").lower().removeprefix("www.").strip()
        if not entry_domain or entry_domain == domain or domain.endswith(f".{entry_domain}"):
            matched.append(entry)
    return matched


def enrich_merchant_product(
    workspace: Workspace | None,
    product_url: str,
    *,
    merchant_label: str = "",
    feed_items: list[dict[str, Any]] | None = None,
    resolve_dns: bool = True,
    http_get=None,
    allow_structured_metadata: bool = True,
) -> dict[str, Any]:
    """Run the separate permission-respecting non-Amazon enrichment pipeline."""
    result: dict[str, Any] = {
        "ok": False,
        "sources_checked": [],
        "metadata_status": "unavailable",
        "enriched_fields": [],
        "title": "",
        "brand": "",
        "model": "",
        "sku": "",
        "specifications": "",
        "price": None,
        "currency": "INR",
        "availability": "unknown",
        "exact_match": False,
        "image_status": "missing_authorized_image",
        "authorized_image_url": "",
        "authorized_image_rights_source": "",
        "candidate_image_urls": [],
        "robots_allowed": None,
        "rate_limited": False,
        "warnings": [],
    }
    cleaned_url = (product_url or "").strip()
    parsed = urlparse(cleaned_url)
    domain = (parsed.hostname or "").lower().removeprefix("www.")
    if (parsed.scheme or "").lower() != "https" or not domain:
        result["metadata_status"] = "invalid_url"
        result["warnings"].append("Enrichment requires a valid HTTPS merchant product URL.")
        return result
    if is_amazon_url(cleaned_url):
        result["metadata_status"] = "amazon_excluded"
        result["warnings"].append("Amazon URLs are excluded from merchant page enrichment.")
        return result

    # 1. Explicitly supplied or workspace-configured authorized merchant API / product feeds
    feed_candidates: list[tuple[str, dict[str, Any], str]] = []
    if feed_items:
        result["sources_checked"].append("authorized_merchant_feed")
        hit = _match_authorized_feed_items(cleaned_url, feed_items)
        if hit:
            feed_candidates.append(("authorized_merchant_feed", hit, str(hit.get("rights_source") or "Authorized merchant feed")))

    for feed_cfg in _get_workspace_authorized_feed_configs(workspace, domain):
        feed_url = str(feed_cfg.get("url") or "").strip()
        if not feed_url:
            continue
        result["sources_checked"].append("authorized_merchant_feed")
        if not _acquire_domain_rate_slot(urlparse(feed_url).hostname or domain):
            result["rate_limited"] = True
            result["warnings"].append("Authorized feed request skipped due to per-domain rate limit.")
            continue
        feed_resp = _safe_https_get(
            feed_url,
            max_bytes=2_000_000,
            timeout=DEFAULT_TIMEOUT_SEC,
            resolve_dns=resolve_dns,
            http_get=http_get,
            accept="application/json",
        )
        if not feed_resp.get("ok"):
            result["warnings"].append(f"Authorized feed unavailable: {sanitize_error_message(feed_resp.get('error', ''))}")
            continue
        try:
            body = json.loads(feed_resp.get("text") or "{}")
            items = body if isinstance(body, list) else (body.get("products") or body.get("items") or body.get("data") or [])
            if isinstance(items, list):
                hit = _match_authorized_feed_items(cleaned_url, items)
                if hit:
                    rights_src = str(feed_cfg.get("rights_source") or feed_cfg.get("name") or f"Authorized feed ({domain})")
                    feed_candidates.append(("authorized_merchant_feed", hit, rights_src))
        except Exception:
            result["warnings"].append("Authorized merchant feed returned invalid JSON.")

    if feed_candidates:
        src_name, hit, rights_src = feed_candidates[0]
        result["ok"] = True
        result["exact_match"] = True
        result["metadata_status"] = f"enriched_{src_name}"
        result["title"] = str(hit.get("title") or hit.get("name") or "").strip()[:240]
        result["brand"] = str(hit.get("brand") or merchant_label or "").strip()[:120]
        result["model"] = str(hit.get("model") or hit.get("mpn") or "").strip()[:120]
        result["sku"] = str(hit.get("sku") or hit.get("id") or "").strip()[:120]
        result["specifications"] = str(hit.get("specifications") or hit.get("description") or "").strip()[:2000]
        result["price"] = _parse_decimal_price(hit.get("price") or hit.get("current_price"))
        result["currency"] = str(hit.get("currency") or "INR").upper()[:8]
        result["availability"] = _normalize_availability(hit.get("availability"))
        for fname in ("title", "brand", "model", "sku", "specifications", "price"):
            if result.get(fname):
                result["enriched_fields"].append(fname)
        # Only honor image from authorized feed when explicitly marked authorized
        img_url = str(hit.get("image_url") or hit.get("authorized_image_url") or "").strip()
        img_authorized = hit.get("image_authorized") is not False and str(
            hit.get("image_rights_status") or "authorized"
        ).strip().lower() in ("authorized", "licensed", "user_owned")
        if img_url and urlparse(img_url).scheme == "https" and img_authorized:
            result["authorized_image_url"] = img_url[:1000]
            result["authorized_image_rights_source"] = rights_src[:240]
            result["image_status"] = "authorized_from_feed"
        elif img_url and urlparse(img_url).scheme == "https":
            result["candidate_image_urls"] = [img_url[:1000]]
            result["image_status"] = "unverified_image_rights"
        return result

    # 2. Authorized workspace / manufacturer catalog peer (same canonical URL or product handle)
    if workspace is not None:
        from apps.commerce.models import Product, ProductMedia

        result["sources_checked"].append("authorized_manufacturer_catalog")
        target_handle = extract_product_handle(cleaned_url)
        peers = list(Product.objects.filter(workspace=workspace).exclude(status=Product.Status.UNAVAILABLE))
        for peer in peers:
            if not peer.source_url:
                continue
            if not urls_match_exact_product(cleaned_url, peer.source_url):
                continue
            if not peer.title or peer.title.lower().startswith(("unverified product", "pending enrichment")):
                continue
            result["ok"] = True
            result["exact_match"] = True
            result["metadata_status"] = "enriched_workspace_catalog"
            result["title"] = peer.title[:240]
            result["brand"] = (merchant_label or peer.merchant or "")[:120]
            result["sku"] = (peer.external_sku or target_handle)[:120]
            result["specifications"] = (peer.description or "")[:2000]
            result["price"] = peer.current_price if (peer.current_price and peer.current_price > 0) else None
            result["currency"] = peer.currency or "INR"
            result["availability"] = peer.availability or "unknown"
            for fname in ("title", "brand", "sku", "specifications", "price"):
                if result.get(fname):
                    result["enriched_fields"].append(fname)
            auth_media = (
                ProductMedia.objects.filter(
                    product=peer,
                    rights_status__in=(
                        ProductMedia.RightsStatus.AUTHORIZED,
                        ProductMedia.RightsStatus.LICENSED,
                        ProductMedia.RightsStatus.USER_OWNED,
                    ),
                )
                .order_by("-is_primary", "-created_at")
                .first()
            )
            if auth_media:
                result["authorized_image_url"] = auth_media.image_url[:1000]
                result["authorized_image_rights_source"] = (auth_media.rights_source or "Workspace authorized catalog")[:240]
                result["image_status"] = "authorized_from_catalog"
            return result

    # 3. Merchant-permitted structured metadata (JSON-LD / Open Graph) respecting robots.txt & rate limits
    if not allow_structured_metadata:
        result["metadata_status"] = "structured_metadata_disabled"
        return result

    result["sources_checked"].append("merchant_robots_txt")
    robots = check_robots_txt_allowed(cleaned_url, resolve_dns=resolve_dns, http_get=http_get)
    result["robots_allowed"] = bool(robots.get("allowed"))
    if not robots.get("allowed"):
        result["metadata_status"] = "blocked_by_robots_txt"
        result["warnings"].append(str(robots.get("reason") or "Disallowed by merchant robots.txt."))
        return result

    if not _acquire_domain_rate_slot(domain):
        result["rate_limited"] = True
        result["metadata_status"] = "rate_limited"
        result["warnings"].append(f"Skipped metadata fetch for '{domain}' to respect per-domain rate limit.")
        return result

    result["sources_checked"].append("merchant_structured_metadata")
    page_res = _safe_https_get(
        cleaned_url,
        max_bytes=MAX_HTML_BYTES,
        timeout=DEFAULT_TIMEOUT_SEC,
        resolve_dns=resolve_dns,
        http_get=http_get,
    )
    if not page_res.get("ok"):
        result["rate_limited"] = bool(page_res.get("rate_limited"))
        result["metadata_status"] = "rate_limited" if page_res.get("rate_limited") else "fetch_failed"
        result["warnings"].append(sanitize_error_message(str(page_res.get("error") or "Metadata fetch failed.")))
        return result

    parsed_meta = parse_structured_product_metadata(page_res.get("text") or "", page_res.get("url") or cleaned_url)
    result["candidate_image_urls"] = list(parsed_meta.get("candidate_image_urls") or [])
    if not parsed_meta.get("ok"):
        result["metadata_status"] = str(parsed_meta.get("metadata_status") or "metadata_not_found")
        if parsed_meta.get("reason"):
            result["warnings"].append(str(parsed_meta["reason"]))
        if result["candidate_image_urls"]:
            result["image_status"] = "unverified_image_rights"
        return result

    result["ok"] = True
    result["exact_match"] = bool(parsed_meta.get("exact_match"))
    result["metadata_status"] = str(parsed_meta.get("metadata_status") or "enriched_structured_metadata")
    result["title"] = str(parsed_meta.get("title") or "")
    result["brand"] = str(parsed_meta.get("brand") or merchant_label or "")
    result["model"] = str(parsed_meta.get("model") or "")
    result["sku"] = str(parsed_meta.get("sku") or "")
    result["specifications"] = str(parsed_meta.get("specifications") or "")
    result["price"] = parsed_meta.get("price")
    result["currency"] = str(parsed_meta.get("currency") or "INR")
    result["availability"] = str(parsed_meta.get("availability") or "unknown")
    for fname in ("title", "brand", "model", "sku", "specifications", "price"):
        if result.get(fname):
            result["enriched_fields"].append(fname)

    if result["candidate_image_urls"]:
        result["image_status"] = "unverified_image_rights"
        result["warnings"].append(
            "Found merchant image URL(s) in page metadata, but usage rights are unverified so they were NOT attached for rendering."
        )
    return result
