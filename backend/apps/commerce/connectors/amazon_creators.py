"""Official Amazon Creators API adapter and safe Amazon product identity helpers.

Design & Policy Safeguards:
- Uses ONLY official Amazon Creators API / PA-API endpoints when authorized workspace
  credentials are configured.
- NEVER scrapes protected Amazon web pages or bypasses anti-bot protections.
- NEVER invents prices, discounts, ratings, or ASINs when API credentials are absent.
- Preserves SSRF checks on all outbound requests and never logs credentials or tokens.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

from apps.core.security import sanitize_error_message, validate_safe_external_url

AMAZON_INDIA_HOSTS = frozenset(
    {
        "amazon.in",
        "www.amazon.in",
        "m.amazon.in",
        "amzn.in",
        "www.amzn.in",
        "amzn.to",
        "www.amzn.to",
        "link.amazon",
        "www.link.amazon",
        "link.amazon.in",
        "www.link.amazon.in",
    }
)

AMAZON_ALLOWED_AFFILIATE_HOSTS = AMAZON_INDIA_HOSTS | frozenset(
    {
        "amazon.com",
        "www.amazon.com",
        "link.amazon.com",
        "www.link.amazon.com",
    }
)

AMAZON_SHORT_HOSTS = frozenset(
    {
        "amzn.to",
        "www.amzn.to",
        "amzn.in",
        "www.amzn.in",
        "amzn.asia",
        "www.amzn.asia",
        "link.amazon",
        "www.link.amazon",
        "link.amazon.in",
        "www.link.amazon.in",
        "link.amazon.com",
        "www.link.amazon.com",
    }
)

DEFAULT_CREATORS_TOKEN_URL = "https://api.amazon.in/auth/o2/token"
DEFAULT_CREATORS_API_BASE = "https://creatorsapi.amazon.in/catalog/v1"

_ASIN_REGEX = re.compile(r"^[A-Z0-9]{10}$")
_ASIN_PATH_REGEX = re.compile(
    r"/(?:dp|gp/product|gp/aw/d|exec/obidos/ASIN|product|o/ASIN)/([A-Z0-9]{10})(?:[/?#]|$)",
    re.IGNORECASE,
)
_AMAZON_RETAIL_HOST_REGEX = re.compile(
    r"^(?:[a-z0-9-]+\.)*amazon\.(?:com|in|co\.uk|de|fr|it|es|ca|co\.jp|com\.au|ae|sg|com\.br|com\.mx|nl|se|pl|sa|eg|tr)$",
    re.IGNORECASE,
)


def is_amazon_shortlink_host(hostname: str | None) -> bool:
    host = (hostname or "").strip().lower().strip(".").removeprefix("www.")
    if not host:
        return False
    return host in AMAZON_SHORT_HOSTS or host.endswith(".link.amazon")


def is_valid_amazon_host(hostname: str | None, *, include_global: bool = True) -> bool:
    host = (hostname or "").strip().lower().strip(".")
    if not host:
        return False
    allowed = AMAZON_ALLOWED_AFFILIATE_HOSTS if include_global else AMAZON_INDIA_HOSTS
    if host in allowed or host.endswith(".link.amazon"):
        return True
    if include_global and _AMAZON_RETAIL_HOST_REGEX.match(host):
        return True
    return any(host.endswith("." + h) for h in ("amazon.in", "amazon.com"))


def extract_asin_from_url(url: str | None) -> str | None:
    """Extract a 10-character Amazon ASIN from a canonical or affiliate Amazon URL if present."""
    if not url or not isinstance(url, str):
        return None
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None

    match = _ASIN_PATH_REGEX.search(parsed.path or "")
    if match:
        candidate = match.group(1).upper()
        if _ASIN_REGEX.fullmatch(candidate):
            return candidate

    qs = parse_qs(parsed.query or "")
    for key in ("asin", "ASIN", "creativeASIN", "pd_rd_i"):
        vals = qs.get(key)
        if vals:
            candidate = str(vals[0]).strip().upper()
            if _ASIN_REGEX.fullmatch(candidate):
                return candidate
    return None


def build_canonical_amazon_india_url(asin: str) -> str:
    """Build a canonical Amazon India DP URL from a validated 10-char ASIN."""
    clean = (asin or "").strip().upper()
    if not _ASIN_REGEX.fullmatch(clean):
        raise ValueError("Invalid ASIN format; expected 10 alphanumeric characters.")
    return f"https://www.amazon.in/dp/{clean}"


def _safe_decimal(raw_val: Any) -> Decimal | None:
    if raw_val is None or raw_val == "":
        return None
    try:
        val = Decimal(str(raw_val).replace(",", "").strip())
        return val if val > 0 else None
    except (InvalidOperation, ValueError):
        return None


def normalize_creators_item(
    raw_item: dict[str, Any],
    *,
    default_category: str = "other",
) -> dict[str, Any] | None:
    """Normalize an official Amazon Creators API / catalog payload without inventing missing fields."""
    if not isinstance(raw_item, dict):
        return None

    asin = str(raw_item.get("asin") or raw_item.get("ASIN") or "").strip().upper()
    item_info = raw_item.get("itemInfo") if isinstance(raw_item.get("itemInfo"), dict) else {}
    title_obj = item_info.get("title") if isinstance(item_info.get("title"), dict) else {}
    title = str(
        raw_item.get("title")
        or title_obj.get("displayValue")
        or ""
    ).strip()

    if not title:
        return None

    detail_url = str(
        raw_item.get("detailPageURL")
        or raw_item.get("detail_page_url")
        or (build_canonical_amazon_india_url(asin) if _ASIN_REGEX.fullmatch(asin) else "")
    ).strip()
    if not detail_url:
        return None

    try:
        detail_url = validate_safe_external_url(detail_url, resolve_dns=False)
    except ValueError:
        return None

    if not asin:
        asin = extract_asin_from_url(detail_url) or ""

    by_line = item_info.get("byLineInfo") if isinstance(item_info.get("byLineInfo"), dict) else {}
    brand_obj = by_line.get("brand") if isinstance(by_line.get("brand"), dict) else {}
    brand = str(raw_item.get("brand") or brand_obj.get("displayValue") or "").strip()

    features_obj = item_info.get("features") if isinstance(item_info.get("features"), dict) else {}
    raw_features = raw_item.get("features") or features_obj.get("displayValues") or []
    features = [str(f).strip() for f in raw_features if str(f).strip()][:6]

    offers = raw_item.get("offersV2") or raw_item.get("offers") or {}
    listings = offers.get("listings") if isinstance(offers, dict) and isinstance(offers.get("listings"), list) else []
    first_listing = listings[0] if listings and isinstance(listings[0], dict) else {}

    price_info = first_listing.get("price") if isinstance(first_listing.get("price"), dict) else {}
    money_obj = price_info.get("money") if isinstance(price_info.get("money"), dict) else price_info
    current_price = _safe_decimal(
        raw_item.get("current_price") or money_obj.get("amount")
    )
    currency = str(
        raw_item.get("currency") or money_obj.get("currency") or "INR"
    ).strip().upper()[:8] or "INR"

    saving_basis = first_listing.get("savingBasis") if isinstance(first_listing.get("savingBasis"), dict) else {}
    sb_money = saving_basis.get("money") if isinstance(saving_basis.get("money"), dict) else saving_basis
    original_price = _safe_decimal(raw_item.get("original_price") or sb_money.get("amount"))
    if current_price and original_price and original_price <= current_price:
        original_price = None

    avail_obj = first_listing.get("availability") if isinstance(first_listing.get("availability"), dict) else {}
    avail_type = str(avail_obj.get("type") or raw_item.get("availability") or "").lower()
    if "out" in avail_type or "unavailable" in avail_type:
        availability = "out_of_stock"
    elif "low" in avail_type:
        availability = "low_stock"
    elif avail_type or current_price is not None:
        availability = "in_stock"
    else:
        availability = "unknown"

    images = raw_item.get("images") if isinstance(raw_item.get("images"), dict) else {}
    primary_img = images.get("primary") if isinstance(images.get("primary"), dict) else {}
    large_img = primary_img.get("large") if isinstance(primary_img.get("large"), dict) else {}
    image_url = str(
        raw_item.get("image_url") or large_img.get("url") or ""
    ).strip()
    if image_url:
        try:
            image_url = validate_safe_external_url(image_url, resolve_dns=False)
        except ValueError:
            image_url = ""

    return {
        "asin": asin,
        "title": title[:240],
        "brand": brand[:120],
        "merchant": "Amazon India",
        "category": default_category,
        "source_url": detail_url,
        "features": features,
        "description": " • ".join(features),
        "current_price": current_price,
        "original_price": original_price,
        "original_price_verified": bool(original_price and current_price and original_price > current_price),
        "currency": currency,
        "availability": availability,
        "image_url": image_url,
        "media_rights_status": "authorized" if image_url else "unverified",
        "media_rights_source": "Amazon Creators API" if image_url else "",
        "price_source": "official_api" if current_price is not None else "creators_catalog",
    }


@dataclass
class AmazonCreatorsConfig:
    credential_id: str = ""
    credential_secret: str = ""
    partner_tag: str = ""
    marketplace: str = "www.amazon.in"
    token_url: str = DEFAULT_CREATORS_TOKEN_URL
    api_base: str = DEFAULT_CREATORS_API_BASE

    @classmethod
    def from_credentials(cls, creds: dict[str, Any] | None, partner_tag: str = "") -> "AmazonCreatorsConfig":
        data = creds if isinstance(creds, dict) else {}
        return cls(
            credential_id=str(data.get("credential_id") or data.get("client_id") or data.get("access_key") or "").strip(),
            credential_secret=str(data.get("credential_secret") or data.get("client_secret") or data.get("secret_key") or "").strip(),
            partner_tag=str(data.get("partner_tag") or partner_tag or "").strip(),
            marketplace=str(data.get("marketplace") or "www.amazon.in").strip() or "www.amazon.in",
            token_url=str(data.get("token_url") or DEFAULT_CREATORS_TOKEN_URL).strip() or DEFAULT_CREATORS_TOKEN_URL,
            api_base=str(data.get("api_base") or DEFAULT_CREATORS_API_BASE).strip() or DEFAULT_CREATORS_API_BASE,
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.credential_id and self.credential_secret and self.partner_tag)


class AmazonCreatorsApiClient:
    """Official Amazon Creators API OAuth 2.0 client (never scrapes Amazon pages)."""

    def __init__(self, config: AmazonCreatorsConfig):
        self.config = config
        self._access_token: str | None = None

    def fetch_access_token(self) -> str:
        if not self.config.is_configured:
            raise ValueError("Amazon Creators API credentials are not configured.")
        safe_token_url = validate_safe_external_url(self.config.token_url, resolve_dns=False)
        resp = requests.post(
            safe_token_url,
            data={
                "grant_type": "client_credentials",
                "client_id": self.config.credential_id,
                "client_secret": self.config.credential_secret,
                "scope": "creatorsapi::default",
            },
            headers={"Accept": "application/json"},
            timeout=15,
        )
        if resp.status_code != 200:
            raise RuntimeError(
                sanitize_error_message(f"Creators API OAuth failed HTTP {resp.status_code}")
            )
        payload = resp.json() if resp.content else {}
        token = str(payload.get("access_token") or "").strip()
        if not token:
            raise RuntimeError("Amazon Creators API OAuth returned no access_token.")
        self._access_token = token
        return token

    def _headers(self) -> dict[str, str]:
        token = self._access_token or self.fetch_access_token()
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def search_items(
        self,
        keyword: str,
        *,
        category: str = "other",
        max_results: int = 5,
    ) -> list[dict[str, Any]]:
        """Query official Amazon Creators API SearchItems endpoint for India marketplace."""
        if not self.config.is_configured or not (keyword or "").strip():
            return []
        url = validate_safe_external_url(
            f"{self.config.api_base.rstrip('/')}/searchItems",
            resolve_dns=False,
        )
        body = {
            "keywords": keyword.strip()[:120],
            "marketplace": self.config.marketplace,
            "partnerTag": self.config.partner_tag,
            "itemCount": max(1, min(int(max_results), 10)),
            "resources": [
                "itemInfo.title",
                "itemInfo.byLineInfo",
                "itemInfo.features",
                "images.primary.large",
                "offersV2.listings.price",
                "offersV2.listings.availability",
            ],
        }
        resp = requests.post(url, json=body, headers=self._headers(), timeout=15)
        if resp.status_code != 200:
            raise RuntimeError(
                sanitize_error_message(f"Creators API searchItems returned HTTP {resp.status_code}")
            )
        data = resp.json() if resp.content else {}
        raw_items = (
            (data.get("searchResult") or {}).get("items")
            or data.get("items")
            or []
        )
        normalized: list[dict[str, Any]] = []
        for raw in raw_items:
            parsed = normalize_creators_item(raw, default_category=category)
            if parsed:
                normalized.append(parsed)
        return normalized

    def get_items_by_asin(
        self,
        asins: list[str],
        *,
        category: str = "other",
    ) -> list[dict[str, Any]]:
        clean_asins = [a.strip().upper() for a in asins if _ASIN_REGEX.fullmatch((a or "").strip().upper())]
        if not self.config.is_configured or not clean_asins:
            return []
        url = validate_safe_external_url(
            f"{self.config.api_base.rstrip('/')}/getItems",
            resolve_dns=False,
        )
        body = {
            "itemIds": clean_asins[:10],
            "itemIdType": "ASIN",
            "marketplace": self.config.marketplace,
            "partnerTag": self.config.partner_tag,
            "resources": [
                "itemInfo.title",
                "itemInfo.byLineInfo",
                "itemInfo.features",
                "images.primary.large",
                "offersV2.listings.price",
                "offersV2.listings.availability",
            ],
        }
        resp = requests.post(url, json=body, headers=self._headers(), timeout=15)
        if resp.status_code != 200:
            raise RuntimeError(
                sanitize_error_message(f"Creators API getItems returned HTTP {resp.status_code}")
            )
        data = resp.json() if resp.content else {}
        raw_items = (
            (data.get("itemsResult") or {}).get("items")
            or data.get("items")
            or []
        )
        normalized: list[dict[str, Any]] = []
        for raw in raw_items:
            parsed = normalize_creators_item(raw, default_category=category)
            if parsed:
                normalized.append(parsed)
        return normalized
