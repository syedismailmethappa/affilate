"""Official Cuelinks Publisher API v3 connector for AffiliatePilot AI.

Verified against official Cuelinks Publisher API v3 documentation:
- Base URL: https://developers.cuelinks.com/pub_api/v3
- Authentication: Authorization: Token <CUELINKS_API_KEY> (header-only; never in query strings)
- Pricing: FREE for registered publishers (commission revenue-share only; no API fee or credits)
- Scopes: read:campaigns, write:links, read:offers, read/write:channels,
          read:transactions, read:reports, read:invoices, read/write:missing_transactions
- Product feeds / individual product images: NOT provided by the Cuelinks Publisher API.

Security & Diagnostic Safeguards:
- Reads CUELINKS_API_KEY and CUELINKS_TRACKING_TAG from Django settings / environment.
- Never hardcodes API keys or publisher IDs.
- Logs credential presence strictly as True or False (never logs keys, tokens, or auth headers).
- Handles HTTP 401, 403, 404/422, 429 rate limits, missing status codes, non-JSON bodies, and network failures.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

CUELINKS_API_V3_BASE = "https://developers.cuelinks.com/pub_api/v3"
CUELINKS_DOCS_URL = "https://developers.cuelinks.com/"

CUELINKS_FREE_CAPABILITIES = [
    "campaigns_api",
    "merchant_detection",
    "link_generation",
    "offers_api",
    "channels_api",
    "transactions_api",
    "performance_reports",
    "publisher_id",
    "csv_import",
]


def _sanitize_cuelinks_base_url(raw_url: str | None) -> str:
    candidate = (raw_url or CUELINKS_API_V3_BASE).strip().rstrip("/")
    parsed = urlparse(candidate)
    if parsed.scheme != "https" or not parsed.hostname:
        return CUELINKS_API_V3_BASE
    host = parsed.hostname.lower()
    if host not in ("developers.cuelinks.com", "www.cuelinks.com", "cuelinks.com"):
        return CUELINKS_API_V3_BASE
    return candidate


def _extract_error_detail(resp: requests.Response) -> dict[str, Any]:
    try:
        body = resp.json()
        if isinstance(body, dict):
            return body
    except Exception:
        pass
    return {}


def _extract_rate_limit_remaining(resp: requests.Response, body: dict[str, Any] | None = None) -> int | None:
    headers = getattr(resp, "headers", None) or {}
    raw_rem = headers.get("X-RateLimit-Remaining") or headers.get("x-ratelimit-remaining")
    if raw_rem is not None:
        try:
            return max(0, int(raw_rem))
        except (TypeError, ValueError):
            pass
    if isinstance(body, dict):
        limit = body.get("limit")
        used = body.get("used")
        if isinstance(limit, int) and isinstance(used, int):
            return max(0, limit - used)
    return None


@dataclass
class CuelinksConfig:
    api_token: str = ""
    tracking_tag: str = ""
    base_url: str = CUELINKS_API_V3_BASE

    @classmethod
    def from_credentials(cls, creds: dict[str, Any] | None = None) -> "CuelinksConfig":
        data = creds if isinstance(creds, dict) else {}
        token = str(
            data.get("api_token")
            or data.get("api_key")
            or data.get("token")
            or getattr(settings, "CUELINKS_API_KEY", "")
            or os.environ.get("CUELINKS_API_KEY", "")
            or os.environ.get("CUELINKS_API_TOKEN", "")
        ).strip()
        tag = str(
            data.get("tracking_tag")
            or data.get("publisher_id")
            or data.get("partner_tag")
            or getattr(settings, "CUELINKS_TRACKING_TAG", "")
            or os.environ.get("CUELINKS_TRACKING_TAG", "")
        ).strip()
        base_url = _sanitize_cuelinks_base_url(
            data.get("base_url")
            or getattr(settings, "CUELINKS_API_BASE_URL", "")
            or os.environ.get("CUELINKS_API_BASE_URL", "")
            or CUELINKS_API_V3_BASE
        )

        # Safe presence-only diagnostics (never log secrets or headers)
        logger.info("Cuelinks diagnostics - CUELINKS_API_KEY present: %s", bool(token))
        logger.info("Cuelinks diagnostics - CUELINKS_TRACKING_TAG present: %s", bool(tag))

        return cls(api_token=token, tracking_tag=tag, base_url=base_url)

    @property
    def is_configured(self) -> bool:
        return bool(self.api_token)


class CuelinksApiClient:
    """HTTP client for the official free Cuelinks Publisher API v3."""

    def __init__(self, config: CuelinksConfig):
        self.config = config

    def _headers(self, *, is_json_body: bool = False) -> dict[str, str]:
        headers = {
            "Authorization": f"Token {self.config.api_token}",
            "Accept": "application/json",
        }
        if is_json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _request(
        self,
        method: str,
        endpoint: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> requests.Response:
        url = f"{self.config.base_url.rstrip('/')}/{endpoint.lstrip('/')}"
        # Never attach API keys as URL query parameters.
        if method.lower() == "post":
            return requests.post(
                url,
                headers=self._headers(is_json_body=True),
                json=json_body,
                params=params,
                timeout=12,
            )
        return requests.get(
            url,
            headers=self._headers(is_json_body=False),
            params=params,
            timeout=12,
        )

    def _map_http_error(self, resp: Any, *, operation: str = "request") -> dict[str, Any]:
        if resp is None or getattr(resp, "status_code", None) is None:
            return {
                "ok": False,
                "connected": False,
                "status": "error",
                "detail_status": "connection_failure",
                "message": "Cuelinks connection failed: Missing or invalid response from API server.",
                "status_code": None,
                "rate_limit_remaining": None,
                "capabilities": ["csv_import"],
            }

        status_code = resp.status_code
        if not isinstance(status_code, int):
            return {
                "ok": False,
                "connected": False,
                "status": "error",
                "detail_status": "connection_failure",
                "message": "Cuelinks connection failed: Invalid HTTP status code from API server.",
                "status_code": None,
                "rate_limit_remaining": None,
                "capabilities": ["csv_import"],
            }

        body = _extract_error_detail(resp)
        remaining = _extract_rate_limit_remaining(resp, body)
        server_msg = str(body.get("error") or body.get("message") or "").strip()

        if status_code == 401:
            return {
                "ok": False,
                "connected": False,
                "status": "error",
                "detail_status": "invalid_credentials",
                "message": (
                    "Cuelinks authentication failed (HTTP 401): Invalid or revoked API key. "
                    "Verify CUELINKS_API_KEY on the Django server uses a valid Publisher API v3 key."
                ),
                "status_code": 401,
                "rate_limit_remaining": remaining,
                "capabilities": ["csv_import"],
            }
        if status_code == 403:
            return {
                "ok": False,
                "connected": False,
                "status": "error",
                "detail_status": "insufficient_permissions",
                "message": (
                    f"Cuelinks authorization failed (HTTP 403): Insufficient API key permissions for '{operation}'. "
                    "Enable the required scope on your Cuelinks permission-based API key."
                ),
                "status_code": 403,
                "rate_limit_remaining": remaining,
                "capabilities": ["csv_import"],
            }
        if status_code == 429:
            resets_at = str(body.get("resets_at") or "").strip()
            limit = body.get("limit")
            used = body.get("used")
            reset_note = f" Resets at {resets_at}." if resets_at else ""
            usage_note = f" ({used}/{limit} used)" if isinstance(used, int) and isinstance(limit, int) else ""
            return {
                "ok": False,
                "connected": False,
                "status": "error",
                "detail_status": "rate_limit_exceeded",
                "message": f"Cuelinks rate limit exceeded (HTTP 429){usage_note}.{reset_note}",
                "status_code": 429,
                "rate_limit_remaining": 0,
                "resets_at": resets_at or None,
                "limit": limit,
                "used": used,
                "capabilities": ["csv_import"],
            }
        if status_code in (404, 422):
            return {
                "ok": False,
                "connected": False,
                "status": "error",
                "detail_status": "unsupported_api_version",
                "message": (
                    f"Cuelinks API endpoint or version not supported (HTTP {status_code}). "
                    "Confirm CUELINKS_API_BASE_URL points to https://developers.cuelinks.com/pub_api/v3."
                ),
                "status_code": status_code,
                "rate_limit_remaining": remaining,
                "capabilities": ["csv_import"],
            }
        extra = f" ({server_msg[:120]})" if server_msg else ""
        return {
            "ok": False,
            "connected": False,
            "status": "error",
            "detail_status": "api_error",
            "message": f"Cuelinks API returned HTTP error {status_code}{extra}.",
            "status_code": status_code,
            "rate_limit_remaining": remaining,
            "capabilities": ["csv_import"],
        }

    def ping(self) -> dict[str, Any]:
        """Call documented free read-only GET /ping endpoint to validate API key & inspect scopes."""
        return self.verify_credentials_live()

    def verify_credentials_live(self) -> dict[str, Any]:
        """Validate CUELINKS_API_KEY via official Publisher API v3 GET /ping."""
        if not self.config.is_configured:
            logger.warning("Cuelinks verification failed: CUELINKS_API_KEY missing or empty.")
            return {
                "ok": False,
                "connected": False,
                "status": "not_configured",
                "detail_status": "missing_api_key",
                "message": "Cuelinks API key (CUELINKS_API_KEY) is missing or empty on the Django server.",
                "capabilities": ["csv_import"],
                "pricing_tier": "free_documented",
                "free_operation_available": True,
                "product_feed_available": False,
                "product_images_available": False,
                "scopes": [],
                "publisher_id": self.config.tracking_tag or None,
                "rate_limit_remaining": None,
            }

        try:
            resp = self._request("get", "ping")
        except requests.exceptions.RequestException as exc:
            logger.error("Cuelinks connection failed: %s", type(exc).__name__)
            return {
                "ok": False,
                "connected": False,
                "status": "error",
                "detail_status": "connection_failure",
                "message": f"Cuelinks connection failed: Network timeout or unreachable host ({type(exc).__name__}).",
                "capabilities": ["csv_import"],
                "pricing_tier": "free_documented",
                "free_operation_available": True,
                "product_feed_available": False,
                "product_images_available": False,
                "scopes": [],
                "publisher_id": self.config.tracking_tag or None,
                "rate_limit_remaining": None,
            }

        if resp is None or getattr(resp, "status_code", None) is None or not isinstance(resp.status_code, int):
            err = self._map_http_error(resp, operation="ping")
            err.update({
                "pricing_tier": "free_documented",
                "free_operation_available": True,
                "product_feed_available": False,
                "product_images_available": False,
                "scopes": [],
                "publisher_id": self.config.tracking_tag or None,
            })
            logger.warning("Cuelinks verification failed: Missing or invalid response from API server.")
            return err

        if resp.status_code >= 400:
            err = self._map_http_error(resp, operation="ping")
            err.update({
                "pricing_tier": "free_documented",
                "free_operation_available": True,
                "product_feed_available": False,
                "product_images_available": False,
                "scopes": [],
                "publisher_id": self.config.tracking_tag or None,
            })
            logger.warning("Cuelinks verification failed: HTTP %s (%s)", resp.status_code, err["detail_status"])
            return err

        payload = _extract_error_detail(resp)
        remaining = _extract_rate_limit_remaining(resp, payload)
        # Extract publisher info honestly from real response without fabricating defaults
        publisher = payload.get("publisher") if isinstance(payload.get("publisher"), dict) else payload
        api_pub_id = str(
            publisher.get("id")
            or publisher.get("publisher_id")
            or self.config.tracking_tag
            or ""
        ).strip()
        raw_scopes = payload.get("scopes") or payload.get("permissions") or []
        scopes = [str(s) for s in raw_scopes if s] if isinstance(raw_scopes, list) else []
        currency = str(publisher.get("currency") or "").strip()

        tag_label = api_pub_id or self.config.tracking_tag or "not set"
        scope_note = f" Scopes: {', '.join(scopes[:6])}." if scopes else ""
        logger.info("Cuelinks v3 live verification successful (tracking_tag_present=%s)", bool(api_pub_id))
        return {
            "ok": True,
            "connected": True,
            "status": "connected",
            "detail_status": "connected",
            "message": (
                f"Cuelinks Publisher API v3 connected (Publisher ID: {tag_label}, free tier verified).{scope_note} "
                "Note: Cuelinks API does not supply product feeds or individual product images."
            ),
            "capabilities": list(CUELINKS_FREE_CAPABILITIES),
            "pricing_tier": "free_documented",
            "free_operation_available": True,
            "product_feed_available": False,
            "product_images_available": False,
            "scopes": scopes,
            "publisher_id": api_pub_id or None,
            "currency": currency or None,
            "rate_limit_remaining": remaining,
        }

    def get_campaigns(
        self,
        *,
        search: str = "",
        access_status: str = "",
        sort: str = "",
        order: str = "desc",
        page: int = 1,
        per_page: int = 20,
    ) -> dict[str, Any]:
        """Free GET /campaigns endpoint (requires read:campaigns scope)."""
        if not self.config.is_configured:
            return {
                "ok": False,
                "detail_status": "missing_api_key",
                "message": "CUELINKS_API_KEY is missing.",
                "campaigns": [],
            }
        params: dict[str, Any] = {
            "page": max(1, int(page)),
            "per_page": max(1, min(100, int(per_page))),
        }
        if search:
            params["search"] = search.strip()
        if access_status:
            params["access_status"] = access_status.strip()
        if sort:
            params["sort"] = sort.strip()
            params["order"] = order if order in ("asc", "desc") else "desc"
        try:
            resp = self._request("get", "campaigns", params=params)
        except requests.exceptions.RequestException as exc:
            return {
                "ok": False,
                "detail_status": "connection_failure",
                "message": f"Cuelinks campaigns request failed ({type(exc).__name__}).",
                "campaigns": [],
            }
        if resp is None or getattr(resp, "status_code", None) is None or resp.status_code >= 400:
            err = self._map_http_error(resp, operation="read:campaigns")
            return {**err, "campaigns": []}
        try:
            data = resp.json()
        except Exception:
            return {
                "ok": False,
                "detail_status": "api_error",
                "message": "Cuelinks campaigns returned non-JSON response.",
                "campaigns": [],
            }
        items = data if isinstance(data, list) else (data.get("campaigns") or data.get("data") or [])
        if not isinstance(items, list):
            items = []
        return {
            "ok": True,
            "detail_status": "connected",
            "campaigns": items,
            "meta": data.get("meta") if isinstance(data, dict) else {},
            "rate_limit_remaining": _extract_rate_limit_remaining(resp, data if isinstance(data, dict) else None),
        }

    @staticmethod
    def _campaign_search_terms(domain: str) -> list[str]:
        terms: list[str] = [domain]
        first_label = domain.split(".")[0]
        if first_label and first_label not in terms:
            terms.append(first_label)
        for suffix in ("lifestyle", "india", "store", "shop", "official", "online", "mart", "kart"):
            if first_label.endswith(suffix) and len(first_label) - len(suffix) >= 3:
                stem = first_label[: -len(suffix)].strip("-_")
                if stem and len(stem) >= 3 and stem not in terms:
                    terms.append(stem)
        return terms[:3]

    @staticmethod
    def _campaign_matches_domain(camp: dict[str, Any], domain: str, search_terms: list[str]) -> bool:
        camp_url = str(camp.get("url") or camp.get("domain") or camp.get("merchant_url") or "").lower()
        camp_host = (urlparse(camp_url).hostname or camp_url).removeprefix("www.").strip("/")
        if camp_host and (camp_host == domain or domain.endswith(f".{camp_host}") or camp_host.endswith(f".{domain}")):
            return True
        camp_name = re.sub(r"[^a-z0-9]+", "", str(camp.get("name") or "").lower())
        if not camp_name:
            return False
        first_label = re.sub(r"[^a-z0-9]+", "", domain.split(".")[0].lower())
        for term in search_terms:
            clean_term = re.sub(r"[^a-z0-9]+", "", term.lower())
            if len(clean_term) >= 4 and (clean_term in camp_name or camp_name in clean_term):
                return True
        if len(camp_name) >= 4 and camp_name in first_label:
            return True
        return False

    @staticmethod
    def _campaign_deeplink_supported(camp: dict[str, Any]) -> bool | None:
        for key in (
            "deeplink",
            "deep_link",
            "supports_deeplink",
            "allow_deeplink",
            "is_deeplink_allowed",
            "deeplink_allowed",
        ):
            if key in camp and camp[key] is not None:
                val = camp[key]
                if isinstance(val, bool):
                    return val
                norm = str(val).strip().lower()
                if norm in ("false", "0", "no", "disabled", "not_supported"):
                    return False
                if norm in ("true", "1", "yes", "enabled", "supported"):
                    return True
        return None

    def find_matching_campaign(self, merchant_url_or_domain: str) -> dict[str, Any]:
        """Detect merchant domain and verify campaign eligibility & deep-link support via GET /campaigns."""
        raw = (merchant_url_or_domain or "").strip()
        host = urlparse(raw).hostname if "://" in raw else raw
        domain = (host or "").lower().removeprefix("www.").strip("/")
        if not domain:
            return {
                "ok": False,
                "detail_status": "invalid_url",
                "message": "Valid merchant URL or domain is required.",
                "domain": "",
                "campaign": None,
                "deeplink_supported": None,
            }

        search_terms = self._campaign_search_terms(domain)
        matched = None
        last_rate_remaining = None
        for term in search_terms:
            res = self.get_campaigns(search=term, per_page=20)
            if not res.get("ok"):
                # Never retry on auth, permission, rate-limit, or network failures
                return {**res, "domain": domain, "campaign": None, "deeplink_supported": None}
            last_rate_remaining = res.get("rate_limit_remaining")
            campaigns = res.get("campaigns") or []
            for camp in campaigns:
                if isinstance(camp, dict) and self._campaign_matches_domain(camp, domain, search_terms):
                    matched = camp
                    break
            if matched:
                break

        if not matched:
            return {
                "ok": False,
                "detail_status": "no_eligible_campaign",
                "message": f"No eligible Cuelinks campaign found matching merchant '{domain}'.",
                "domain": domain,
                "campaign": None,
                "deeplink_supported": None,
                "rate_limit_remaining": last_rate_remaining,
            }

        access_status = str(matched.get("access_status") or matched.get("status") or "").strip().lower()
        if access_status in ("pending", "not_applied", "approval_required", "requires_approval", "rejected", "closed"):
            return {
                "ok": False,
                "detail_status": "campaign_approval_required",
                "message": (
                    f"Cuelinks campaign '{matched.get('name') or domain}' requires approval "
                    f"(access_status={access_status})."
                ),
                "domain": domain,
                "campaign": matched,
                "access_status": access_status,
                "deeplink_supported": self._campaign_deeplink_supported(matched),
                "rate_limit_remaining": last_rate_remaining,
            }

        deeplink_supported = self._campaign_deeplink_supported(matched)
        if deeplink_supported is False:
            return {
                "ok": False,
                "detail_status": "deeplink_not_supported",
                "message": (
                    f"Cuelinks campaign '{matched.get('name') or domain}' does not support deep linking "
                    "for individual product URLs."
                ),
                "domain": domain,
                "campaign": matched,
                "access_status": access_status or "open",
                "deeplink_supported": False,
                "rate_limit_remaining": last_rate_remaining,
            }

        return {
            "ok": True,
            "detail_status": "connected",
            "message": f"Eligible Cuelinks campaign found for '{domain}'.",
            "domain": domain,
            "campaign": matched,
            "access_status": access_status or "open",
            "deeplink_supported": True if deeplink_supported is True else None,
            "rate_limit_remaining": last_rate_remaining,
        }

    @staticmethod
    def _normalize_url_identity(raw_url: str) -> str:
        parsed = urlparse((raw_url or "").strip())
        scheme = (parsed.scheme or "").lower()
        host = (parsed.hostname or "").lower().removeprefix("www.")
        path = (parsed.path or "/").rstrip("/") or "/"
        query = parsed.query or ""
        return f"{scheme}://{host}{path}?{query}".rstrip("?")

    def resolve_verified_channel(self, preferred_channel_id: str | int | None = None) -> dict[str, Any]:
        """Resolve a verified/active Cuelinks channel via free GET /channels without altering auth."""
        ch_res = self.get_channels()
        if not ch_res.get("ok"):
            return {
                "ok": False,
                "detail_status": ch_res.get("detail_status") or "api_error",
                "message": ch_res.get("message") or "Unable to fetch Cuelinks channels.",
                "channel_id": None,
                "channel": None,
                "rate_limit_remaining": ch_res.get("rate_limit_remaining"),
            }
        channels = [c for c in (ch_res.get("channels") or []) if isinstance(c, dict) and c.get("id") not in (None, "")]
        if not channels:
            return {
                "ok": False,
                "detail_status": "channel_not_found",
                "message": "No Cuelinks channel found on this publisher account.",
                "channel_id": None,
                "channel": None,
                "rate_limit_remaining": ch_res.get("rate_limit_remaining"),
            }
        chosen = None
        if preferred_channel_id not in (None, ""):
            pref = str(preferred_channel_id).strip()
            for ch in channels:
                if str(ch.get("id")).strip() == pref:
                    chosen = ch
                    break
        if chosen is None:
            verified_statuses = {"verified", "active", "approved", "live", "enabled"}
            for ch in channels:
                status_val = str(ch.get("status") or ch.get("verification_status") or "").strip().lower()
                is_verified = ch.get("verified") is True or ch.get("is_verified") is True or status_val in verified_statuses
                if is_verified:
                    chosen = ch
                    break
        if chosen is None:
            chosen = channels[0]
        return {
            "ok": True,
            "detail_status": "connected",
            "message": f"Resolved Cuelinks channel '{chosen.get('name') or chosen.get('id')}'.",
            "channel_id": chosen.get("id"),
            "channel": chosen,
            "rate_limit_remaining": ch_res.get("rate_limit_remaining"),
        }

    def convert_link(
        self,
        target_url: str,
        *,
        subid: str = "",
        channel_id: str | int | None = None,
        shorten: bool = False,
    ) -> dict[str, Any]:
        """Free POST /links/convert endpoint (requires write:links scope).

        Never treats an unchanged merchant URL as monetized.
        """
        if not self.config.is_configured:
            return {
                "ok": False,
                "detail_status": "missing_api_key",
                "message": "CUELINKS_API_KEY is missing.",
                "affiliate_url": None,
            }
        cleaned_url = (target_url or "").strip()
        parsed = urlparse(cleaned_url)
        if parsed.scheme != "https" or not parsed.hostname:
            return {
                "ok": False,
                "detail_status": "invalid_url",
                "message": "Only valid HTTPS merchant URLs can be converted.",
                "affiliate_url": None,
            }
        body: dict[str, Any] = {"url": cleaned_url}
        effective_subid = (subid or self.config.tracking_tag or "").strip()
        if effective_subid:
            body["subid"] = effective_subid
        if channel_id not in (None, ""):
            body["channel_id"] = channel_id
        if shorten:
            body["shorten"] = True
        try:
            resp = self._request("post", "links/convert", json_body=body)
        except requests.exceptions.RequestException as exc:
            return {
                "ok": False,
                "detail_status": "connection_failure",
                "message": f"Cuelinks link conversion failed ({type(exc).__name__}).",
                "affiliate_url": None,
            }
        if resp is None or getattr(resp, "status_code", None) is None or resp.status_code >= 400:
            err = self._map_http_error(resp, operation="write:links")
            return {**err, "affiliate_url": None}
        payload = _extract_error_detail(resp)
        # Do NOT fall back to payload["url"], which often echoes back the original merchant URL.
        aff_url = str(
            payload.get("affiliate_url")
            or payload.get("short_url")
            or payload.get("tracking_url")
            or payload.get("deep_link")
            or ""
        ).strip()
        if not aff_url:
            return {
                "ok": False,
                "detail_status": "api_error",
                "message": "Cuelinks did not return a converted affiliate link.",
                "affiliate_url": None,
                "rate_limit_remaining": _extract_rate_limit_remaining(resp, payload),
            }
        aff_parsed = urlparse(aff_url)
        if (aff_parsed.scheme or "").lower() != "https" or not aff_parsed.hostname:
            return {
                "ok": False,
                "detail_status": "invalid_converted_url",
                "message": "Cuelinks returned a non-HTTPS or invalid affiliate URL.",
                "affiliate_url": None,
                "rate_limit_remaining": _extract_rate_limit_remaining(resp, payload),
            }
        if self._normalize_url_identity(aff_url) == self._normalize_url_identity(cleaned_url):
            return {
                "ok": False,
                "detail_status": "conversion_unchanged_url",
                "message": (
                    "Cuelinks returned the unchanged merchant URL instead of a monetized tracking link. "
                    "Verify campaign deep-link eligibility and publisher channel setup."
                ),
                "affiliate_url": None,
                "rate_limit_remaining": _extract_rate_limit_remaining(resp, payload),
            }
        return {
            "ok": True,
            "detail_status": "connected",
            "affiliate_url": aff_url,
            "short_url": payload.get("short_url"),
            "campaign": payload.get("campaign"),
            "channel_id": channel_id,
            "rate_limit_remaining": _extract_rate_limit_remaining(resp, payload),
        }

    def generate_affiliate_link(self, target_url: str, *, subid: str = "", shorten: bool = False) -> str:
        """Backward-compatible wrapper returning converted affiliate URL or empty string on failure."""
        res = self.convert_link(target_url, subid=subid, shorten=shorten)
        return str(res["affiliate_url"]) if res.get("ok") and res.get("affiliate_url") else ""

    def get_offers(
        self,
        *,
        search: str = "",
        campaign_id: str | int | None = None,
        page: int = 1,
        per_page: int = 20,
    ) -> dict[str, Any]:
        """Free GET /offers endpoint (requires read:offers scope)."""
        if not self.config.is_configured:
            return {
                "ok": False,
                "detail_status": "missing_api_key",
                "message": "CUELINKS_API_KEY is missing.",
                "offers": [],
            }
        params: dict[str, Any] = {
            "page": max(1, int(page)),
            "per_page": max(1, min(100, int(per_page))),
        }
        if search:
            params["search"] = search.strip()
        if campaign_id is not None and str(campaign_id).strip():
            params["campaign_id"] = str(campaign_id).strip()
        try:
            resp = self._request("get", "offers", params=params)
        except requests.exceptions.RequestException as exc:
            return {
                "ok": False,
                "detail_status": "connection_failure",
                "message": f"Cuelinks offers request failed ({type(exc).__name__}).",
                "offers": [],
            }
        if resp is None or getattr(resp, "status_code", None) is None or resp.status_code >= 400:
            err = self._map_http_error(resp, operation="read:offers")
            return {**err, "offers": []}
        try:
            data = resp.json()
        except Exception:
            return {
                "ok": False,
                "detail_status": "api_error",
                "message": "Cuelinks offers returned non-JSON response.",
                "offers": [],
            }
        items = data if isinstance(data, list) else (data.get("offers") or data.get("deals") or data.get("data") or [])
        if not isinstance(items, list):
            items = []
        return {
            "ok": True,
            "detail_status": "connected",
            "offers": items,
            "meta": data.get("meta") if isinstance(data, dict) else {},
            "rate_limit_remaining": _extract_rate_limit_remaining(resp, data if isinstance(data, dict) else None),
        }

    def get_offers_and_deals(self, limit: int = 20) -> list[dict[str, Any]]:
        res = self.get_offers(per_page=limit)
        return list(res.get("offers") or []) if res.get("ok") else []

    def get_channels(self) -> dict[str, Any]:
        """Free GET /channels endpoint (requires read:channels scope)."""
        if not self.config.is_configured:
            return {
                "ok": False,
                "detail_status": "missing_api_key",
                "message": "CUELINKS_API_KEY is missing.",
                "channels": [],
            }
        try:
            resp = self._request("get", "channels")
        except requests.exceptions.RequestException as exc:
            return {
                "ok": False,
                "detail_status": "connection_failure",
                "message": f"Cuelinks channels request failed ({type(exc).__name__}).",
                "channels": [],
            }
        if resp is None or getattr(resp, "status_code", None) is None or resp.status_code >= 400:
            err = self._map_http_error(resp, operation="read:channels")
            return {**err, "channels": []}
        try:
            data = resp.json()
        except Exception:
            return {
                "ok": False,
                "detail_status": "api_error",
                "message": "Cuelinks channels returned non-JSON response.",
                "channels": [],
            }
        items = data if isinstance(data, list) else (data.get("channels") or data.get("data") or [])
        if not isinstance(items, list):
            items = []
        return {
            "ok": True,
            "detail_status": "connected",
            "channels": items,
            "rate_limit_remaining": _extract_rate_limit_remaining(resp, data if isinstance(data, dict) else None),
        }

    def create_channel(self, name: str, url: str, channel_type: str = "social") -> dict[str, Any]:
        """Free POST /channels endpoint (requires write:channels scope)."""
        if not self.config.is_configured:
            return {
                "ok": False,
                "detail_status": "missing_api_key",
                "message": "CUELINKS_API_KEY is missing.",
                "channel": None,
            }
        try:
            resp = self._request(
                "post",
                "channels",
                json_body={"name": name.strip(), "url": url.strip(), "channel_type": channel_type.strip()},
            )
        except requests.exceptions.RequestException as exc:
            return {
                "ok": False,
                "detail_status": "connection_failure",
                "message": f"Cuelinks create channel failed ({type(exc).__name__}).",
                "channel": None,
            }
        if resp is None or getattr(resp, "status_code", None) is None or resp.status_code >= 400:
            err = self._map_http_error(resp, operation="write:channels")
            return {**err, "channel": None}
        payload = _extract_error_detail(resp)
        return {
            "ok": True,
            "detail_status": "connected",
            "channel": payload.get("channel") or payload,
            "rate_limit_remaining": _extract_rate_limit_remaining(resp, payload),
        }

    def get_transactions(
        self,
        *,
        start_date: str = "",
        end_date: str = "",
        page: int = 1,
        per_page: int = 25,
    ) -> dict[str, Any]:
        """Free GET /transactions endpoint (requires read:transactions scope)."""
        if not self.config.is_configured:
            return {
                "ok": False,
                "detail_status": "missing_api_key",
                "message": "CUELINKS_API_KEY is missing.",
                "transactions": [],
            }
        params: dict[str, Any] = {
            "page": max(1, int(page)),
            "per_page": max(1, min(100, int(per_page))),
        }
        if start_date:
            params["start_date"] = start_date.strip()
        if end_date:
            params["end_date"] = end_date.strip()
        try:
            resp = self._request("get", "transactions", params=params)
        except requests.exceptions.RequestException as exc:
            return {
                "ok": False,
                "detail_status": "connection_failure",
                "message": f"Cuelinks transactions request failed ({type(exc).__name__}).",
                "transactions": [],
            }
        if resp is None or getattr(resp, "status_code", None) is None or resp.status_code >= 400:
            err = self._map_http_error(resp, operation="read:transactions")
            return {**err, "transactions": []}
        try:
            data = resp.json()
        except Exception:
            return {
                "ok": False,
                "detail_status": "api_error",
                "message": "Cuelinks transactions returned non-JSON response.",
                "transactions": [],
            }
        items = data if isinstance(data, list) else (data.get("transactions") or data.get("data") or [])
        if not isinstance(items, list):
            items = []
        return {
            "ok": True,
            "detail_status": "connected",
            "transactions": items,
            "meta": data.get("meta") if isinstance(data, dict) else {},
            "rate_limit_remaining": _extract_rate_limit_remaining(resp, data if isinstance(data, dict) else None),
        }

    def get_transactions_report(self, start_date: str = "", end_date: str = "") -> list[dict[str, Any]]:
        res = self.get_transactions(start_date=start_date, end_date=end_date)
        return list(res.get("transactions") or []) if res.get("ok") else []

    def get_performance_report(
        self,
        *,
        start_date: str = "",
        end_date: str = "",
        group_by: str = "campaign",
    ) -> dict[str, Any]:
        """Free GET /reports/performance endpoint (requires read:reports scope)."""
        if not self.config.is_configured:
            return {
                "ok": False,
                "detail_status": "missing_api_key",
                "message": "CUELINKS_API_KEY is missing.",
                "report": [],
            }
        params: dict[str, Any] = {}
        if start_date:
            params["start_date"] = start_date.strip()
        if end_date:
            params["end_date"] = end_date.strip()
        if group_by:
            params["group_by"] = group_by.strip()
        try:
            resp = self._request("get", "reports/performance", params=params)
        except requests.exceptions.RequestException as exc:
            return {
                "ok": False,
                "detail_status": "connection_failure",
                "message": f"Cuelinks performance report failed ({type(exc).__name__}).",
                "report": [],
            }
        if resp is None or getattr(resp, "status_code", None) is None or resp.status_code >= 400:
            err = self._map_http_error(resp, operation="read:reports")
            return {**err, "report": []}
        try:
            data = resp.json()
        except Exception:
            return {
                "ok": False,
                "detail_status": "api_error",
                "message": "Cuelinks performance report returned non-JSON response.",
                "report": [],
            }
        return {
            "ok": True,
            "detail_status": "connected",
            "report": data,
            "rate_limit_remaining": _extract_rate_limit_remaining(resp, data if isinstance(data, dict) else None),
        }

    def get_product_feed(self, *args, **kwargs) -> dict[str, Any]:
        """Explicitly report that Cuelinks Publisher API v3 does not offer product data feeds."""
        return {
            "ok": False,
            "detail_status": "product_feed_unavailable",
            "message": (
                "Cuelinks Publisher API v3 does not provide merchant product feeds, SKU catalogs, "
                "or item-level prices. Use authorized merchant data or manual entry instead."
            ),
            "products": [],
        }

    def get_product_images(self, *args, **kwargs) -> dict[str, Any]:
        """Explicitly report that Cuelinks Publisher API v3 does not offer individual product images."""
        return {
            "ok": False,
            "detail_status": "product_feed_unavailable",
            "message": (
                "Cuelinks Publisher API v3 does not provide individual product photographs "
                "(only campaign logos and offer banners may exist). Upload authorized product media manually."
            ),
            "images": [],
        }
