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
        q: str = "",
        search: str = "",
        access_status: str = "",
        sort: str = "",
        order: str = "desc",
        page: int = 1,
        per_page: int = 50,
    ) -> dict[str, Any]:
        """Free GET /pub_api/v3/campaigns endpoint (requires read:campaigns scope).

        Uses the documented v3 query parameter ``q`` (not ``search``) and validates
        the ``{"data": [...], "meta": {...}}`` envelope strictly.
        """
        if not self.config.is_configured:
            return {
                "ok": False,
                "detail_status": "missing_api_key",
                "message": "CUELINKS_API_KEY is missing.",
                "campaigns": [],
                "http_status": None,
                "campaign_count": 0,
            }
        query_term = (q or search or "").strip()
        params: dict[str, Any] = {
            "page": max(1, int(page)),
            "per_page": max(1, min(500, int(per_page))),
        }
        if query_term:
            params["q"] = query_term
        if access_status:
            params["access_status"] = access_status.strip()
        if sort:
            params["sort"] = sort.strip()
            params["order"] = order if order in ("asc", "desc") else "desc"
        try:
            resp = self._request("get", "campaigns", params=params)
        except requests.exceptions.RequestException as exc:
            logger.warning(
                "Cuelinks campaigns request failed (error=%s, page=%s, query_present=%s)",
                type(exc).__name__,
                params["page"],
                bool(query_term),
            )
            return {
                "ok": False,
                "detail_status": "connection_failure",
                "message": f"Cuelinks campaigns request failed ({type(exc).__name__}).",
                "campaigns": [],
                "http_status": None,
                "campaign_count": 0,
            }
        status_code = getattr(resp, "status_code", None)
        if resp is None or not isinstance(status_code, int) or status_code >= 400:
            err = self._map_http_error(resp, operation="read:campaigns")
            logger.warning(
                "Cuelinks campaigns HTTP error (status=%s, detail_status=%s, page=%s, query=%s)",
                status_code,
                err.get("detail_status"),
                params["page"],
                query_term[:60],
            )
            return {**err, "campaigns": [], "http_status": status_code, "campaign_count": 0}
        try:
            data = resp.json()
        except Exception:
            logger.warning(
                "Cuelinks campaigns returned non-JSON body (status=%s, page=%s)",
                status_code,
                params["page"],
            )
            return {
                "ok": False,
                "detail_status": "malformed_response",
                "message": "Cuelinks campaigns returned non-JSON response.",
                "campaigns": [],
                "http_status": status_code,
                "campaign_count": 0,
            }

        if isinstance(data, list):
            items = data
            meta: dict[str, Any] = {}
        elif isinstance(data, dict):
            raw_items = data.get("data") if "data" in data else data.get("campaigns")
            if not isinstance(raw_items, list):
                logger.warning(
                    "Cuelinks campaigns malformed envelope (status=%s, keys=%s)",
                    status_code,
                    sorted(str(k) for k in data.keys())[:10],
                )
                return {
                    "ok": False,
                    "detail_status": "malformed_response",
                    "message": "Cuelinks campaigns returned a malformed response (missing data/campaigns list).",
                    "campaigns": [],
                    "http_status": status_code,
                    "campaign_count": 0,
                }
            items = raw_items
            meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        else:
            return {
                "ok": False,
                "detail_status": "malformed_response",
                "message": "Cuelinks campaigns returned an unexpected response type.",
                "campaigns": [],
                "http_status": status_code,
                "campaign_count": 0,
            }

        remaining = _extract_rate_limit_remaining(resp, data if isinstance(data, dict) else None)
        logger.info(
            "Cuelinks campaigns fetched (status=%s, query=%s, page=%s, count=%d, total=%s, remaining=%s)",
            status_code,
            query_term[:60],
            params["page"],
            len(items),
            meta.get("total"),
            remaining,
        )
        return {
            "ok": True,
            "detail_status": "connected",
            "campaigns": items,
            "meta": meta,
            "http_status": status_code,
            "campaign_count": len(items),
            "rate_limit_remaining": remaining,
        }

    @staticmethod
    def _normalize_host(raw: str) -> str:
        text = (raw or "").strip().lower()
        if not text:
            return ""
        host = urlparse(text if "://" in text else f"https://{text}").hostname or ""
        return host.lower().strip(".").removeprefix("www.")

    @staticmethod
    def _campaign_search_terms(domain: str) -> list[str]:
        norm_domain = CuelinksApiClient._normalize_host(domain)
        if not norm_domain:
            return []
        first_label = norm_domain.split(".")[0]
        terms: list[str] = []
        stem = ""
        for suffix in ("lifestyle", "india", "store", "shop", "official", "online", "mart", "kart"):
            if first_label.endswith(suffix) and len(first_label) - len(suffix) >= 3:
                candidate = first_label[: -len(suffix)].strip("-_")
                if len(candidate) >= 3:
                    stem = candidate
                    break
        # Order: brand name (Title case, e.g. "Agaro"), uppercase ("AGARO"), lowercase label ("agarolifestyle"), domain.
        for t in (
            stem.title() if stem else "",
            stem.upper() if stem else "",
            first_label,
            norm_domain,
        ):
            if t and t not in terms:
                terms.append(t)
        return terms[:4]

    @staticmethod
    def _campaign_matches_domain(camp: dict[str, Any], domain: str, search_terms: list[str]) -> bool:
        norm_domain = CuelinksApiClient._normalize_host(domain)
        for url_key in ("url", "website", "domain", "merchant_url", "homepage_url", "store_url"):
            raw_val = camp.get(url_key)
            if not raw_val:
                continue
            camp_host = CuelinksApiClient._normalize_host(str(raw_val))
            if camp_host and norm_domain and (
                camp_host == norm_domain
                or norm_domain.endswith(f".{camp_host}")
                or camp_host.endswith(f".{norm_domain}")
            ):
                return True
        camp_name = re.sub(r"[^a-z0-9]+", "", str(camp.get("name") or "").lower())
        if not camp_name:
            return False
        first_label = re.sub(r"[^a-z0-9]+", "", norm_domain.split(".")[0].lower())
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
            "deep_link_allowed",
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

    def find_matching_campaign(self, merchant_url_or_domain: str, *, max_pages: int = 5) -> dict[str, Any]:
        """Detect merchant domain and verify campaign eligibility & deep-link support via GET /campaigns.

        Follows documented v3 pagination (``meta.next_page`` / ``meta.total_pages``),
        respects rate limits, never retries auth/permission/rate-limit/malformed errors,
        and records safe non-secret diagnostics.
        """
        domain = self._normalize_host(merchant_url_or_domain)
        if not domain:
            return {
                "ok": False,
                "detail_status": "invalid_url",
                "message": "Valid merchant URL or domain is required.",
                "domain": "",
                "campaign": None,
                "deeplink_supported": None,
                "diagnostics": {"rejection_reason": "invalid_url"},
            }

        search_terms = self._campaign_search_terms(domain)
        matched = None
        matched_names: list[str] = []
        last_rate_remaining: int | None = None
        last_http_status: int | None = None
        total_campaigns_checked = 0
        pages_checked = 0
        terms_tried: list[str] = []
        page_cap = max(1, min(10, int(max_pages)))

        for term in search_terms:
            terms_tried.append(term)
            page = 1
            while page <= page_cap:
                if last_rate_remaining is not None and last_rate_remaining <= 1:
                    logger.warning("Cuelinks campaign search stopping early to respect rate limit (remaining=%s)", last_rate_remaining)
                    return {
                        "ok": False,
                        "detail_status": "rate_limit_exceeded",
                        "message": "Cuelinks rate limit almost exhausted; retry shortly.",
                        "domain": domain,
                        "campaign": None,
                        "deeplink_supported": None,
                        "rate_limit_remaining": last_rate_remaining,
                        "diagnostics": {
                            "http_status": last_http_status,
                            "campaigns_checked": total_campaigns_checked,
                            "pages_checked": pages_checked,
                            "search_terms_tried": terms_tried,
                            "matching_names": matched_names,
                            "rejection_reason": "rate_limit_guard",
                        },
                    }
                res = self.get_campaigns(q=term, per_page=100, page=page)
                pages_checked += 1
                last_http_status = res.get("http_status")
                if not res.get("ok"):
                    # Never retry on auth, permission, rate-limit, malformed, or network failures
                    reason = res.get("detail_status") or "api_error"
                    return {
                        **res,
                        "domain": domain,
                        "campaign": None,
                        "deeplink_supported": None,
                        "diagnostics": {
                            "http_status": last_http_status,
                            "campaigns_checked": total_campaigns_checked,
                            "pages_checked": pages_checked,
                            "search_terms_tried": terms_tried,
                            "matching_names": matched_names,
                            "rejection_reason": reason,
                        },
                    }
                last_rate_remaining = res.get("rate_limit_remaining")
                campaigns = res.get("campaigns") or []
                total_campaigns_checked += len(campaigns)
                for camp in campaigns:
                    if isinstance(camp, dict) and self._campaign_matches_domain(camp, domain, search_terms):
                        cname = str(camp.get("name") or "").strip()
                        if cname and cname not in matched_names:
                            matched_names.append(cname)
                        matched = camp
                        break
                if matched:
                    break

                # Follow documented v3 pagination metadata
                meta = res.get("meta") if isinstance(res.get("meta"), dict) else {}
                next_page = meta.get("next_page")
                total_pages = meta.get("total_pages")
                if isinstance(next_page, int) and next_page > page:
                    page = next_page
                elif isinstance(total_pages, int) and page < total_pages:
                    page += 1
                else:
                    break
            if matched:
                break

        diagnostics: dict[str, Any] = {
            "http_status": last_http_status,
            "campaigns_checked": total_campaigns_checked,
            "pages_checked": pages_checked,
            "search_terms_tried": terms_tried,
            "matching_names": matched_names,
            "rejection_reason": "",
            "rate_limit_remaining": last_rate_remaining,
        }

        if not matched:
            diagnostics["rejection_reason"] = "no_eligible_campaign"
            logger.info(
                "Cuelinks campaign not found (domain=%s, http_status=%s, checked=%d, pages=%d, terms=%s)",
                domain,
                last_http_status,
                total_campaigns_checked,
                pages_checked,
                terms_tried,
            )
            return {
                "ok": False,
                "detail_status": "no_eligible_campaign",
                "message": (
                    f"No matching Cuelinks campaign returned for '{domain}' "
                    f"(checked {total_campaigns_checked} campaign(s) across {pages_checked} page(s))."
                ),
                "domain": domain,
                "campaign": None,
                "deeplink_supported": None,
                "rate_limit_remaining": last_rate_remaining,
                "diagnostics": diagnostics,
            }

        access_status = str(matched.get("access_status") or matched.get("status") or "").strip().lower()
        if access_status in ("pending", "not_applied", "applied", "approval_required", "requires_approval", "rejected", "blocked", "closed"):
            diagnostics["rejection_reason"] = f"access_status={access_status}"
            logger.info(
                "Cuelinks campaign requires approval/restricted (domain=%s, campaign=%s, access_status=%s)",
                domain,
                matched.get("name"),
                access_status,
            )
            return {
                "ok": False,
                "detail_status": "campaign_approval_required",
                "message": (
                    f"Cuelinks campaign '{matched.get('name') or domain}' requires approval or is restricted "
                    f"(access_status={access_status})."
                ),
                "domain": domain,
                "campaign": matched,
                "access_status": access_status,
                "deeplink_supported": self._campaign_deeplink_supported(matched),
                "rate_limit_remaining": last_rate_remaining,
                "diagnostics": diagnostics,
            }

        deeplink_supported = self._campaign_deeplink_supported(matched)
        if deeplink_supported is False:
            diagnostics["rejection_reason"] = "deeplink_not_supported"
            logger.info(
                "Cuelinks campaign lacks deep-link support (domain=%s, campaign=%s)",
                domain,
                matched.get("name"),
            )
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
                "diagnostics": diagnostics,
            }

        logger.info(
            "Cuelinks eligible campaign matched (domain=%s, campaign=%s, id=%s, access=%s, deeplink=%s)",
            domain,
            matched.get("name"),
            matched.get("id"),
            access_status or "open",
            deeplink_supported,
        )
        return {
            "ok": True,
            "detail_status": "connected",
            "message": f"Eligible Cuelinks campaign found for '{domain}'.",
            "domain": domain,
            "campaign": matched,
            "access_status": access_status or "open",
            "deeplink_supported": True if deeplink_supported is True else None,
            "rate_limit_remaining": last_rate_remaining,
            "diagnostics": diagnostics,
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
        """Resolve a verified/active Cuelinks channel via free GET /channels without altering auth.

        Explicitly distinguishes ``channel_unverified`` when channels exist but none are approved/verified.
        """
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
        verified_statuses = {"verified", "active", "approved", "live", "enabled"}

        def _is_ch_verified(ch: dict[str, Any]) -> bool:
            status_val = str(ch.get("status") or ch.get("verification_status") or "").strip().lower()
            if status_val in ("unverified", "pending", "rejected", "inactive", "disabled"):
                return False
            return bool(ch.get("verified") is True or ch.get("is_verified") is True or status_val in verified_statuses)

        chosen = None
        if preferred_channel_id not in (None, ""):
            pref = str(preferred_channel_id).strip()
            for ch in channels:
                if str(ch.get("id")).strip() == pref:
                    chosen = ch
                    break
            if chosen is not None and not _is_ch_verified(chosen):
                return {
                    "ok": False,
                    "detail_status": "channel_unverified",
                    "message": f"Configured Cuelinks channel '{chosen.get('name') or pref}' is not verified/approved.",
                    "channel_id": None,
                    "channel": chosen,
                    "rate_limit_remaining": ch_res.get("rate_limit_remaining"),
                }

        if chosen is None:
            for ch in channels:
                if _is_ch_verified(ch):
                    chosen = ch
                    break

        if chosen is None:
            return {
                "ok": False,
                "detail_status": "channel_unverified",
                "message": "Cuelinks channels exist on this account, but none are verified/approved yet.",
                "channel_id": None,
                "channel": channels[0],
                "rate_limit_remaining": ch_res.get("rate_limit_remaining"),
            }
        return {
            "ok": True,
            "detail_status": "connected",
            "message": f"Resolved verified Cuelinks channel '{chosen.get('name') or chosen.get('id')}'.",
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
        """Free POST /pub_api/v3/links/convert endpoint (requires write:links scope).

        Unwraps the documented v3 ``{"data": {...}}`` envelope, respects ``affiliated: false``,
        and never treats an unchanged merchant URL as monetized.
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
        status_code = getattr(resp, "status_code", None)
        if resp is None or not isinstance(status_code, int) or status_code >= 400:
            err = self._map_http_error(resp, operation="write:links")
            err_body = _extract_error_detail(resp) if resp is not None else {}
            err_msg = str(err_body.get("message") or err_body.get("error") or err.get("message") or "").strip()
            low_msg = err_msg.lower()
            if status_code == 422:
                if "channel" in low_msg:
                    err["detail_status"] = "channel_unverified"
                elif "approv" in low_msg or "access" in low_msg or "apply" in low_msg:
                    err["detail_status"] = "campaign_approval_required"
                elif "deeplink" in low_msg or "deep link" in low_msg:
                    err["detail_status"] = "deeplink_not_supported"
                elif "not eligible" in low_msg or "no campaign" in low_msg or "not found" in low_msg:
                    err["detail_status"] = "no_eligible_campaign"
                if err_msg:
                    err["message"] = err_msg
            logger.warning(
                "Cuelinks link conversion failed (status=%s, detail_status=%s, domain=%s)",
                status_code,
                err.get("detail_status"),
                self._normalize_host(cleaned_url),
            )
            return {**err, "affiliate_url": None, "http_status": status_code}
        try:
            payload = resp.json()
        except Exception:
            return {
                "ok": False,
                "detail_status": "malformed_response",
                "message": "Cuelinks link conversion returned non-JSON response.",
                "affiliate_url": None,
                "http_status": status_code,
            }
        if not isinstance(payload, dict):
            return {
                "ok": False,
                "detail_status": "malformed_response",
                "message": "Cuelinks link conversion returned an unexpected response structure.",
                "affiliate_url": None,
                "http_status": status_code,
            }
        # Unwrap documented v3 {"data": {...}} envelope while still supporting flat responses.
        node = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        remaining = _extract_rate_limit_remaining(resp, payload)
        if node.get("affiliated") is False:
            return {
                "ok": False,
                "detail_status": "no_eligible_campaign",
                "message": "Cuelinks returned affiliated=false for this merchant URL (campaign ineligible or unapproved).",
                "affiliate_url": None,
                "campaign": node.get("campaign"),
                "http_status": status_code,
                "rate_limit_remaining": remaining,
            }
        # Prefer documented v3 tracking_url / affiliate_url / short_url; NEVER fall back to echoed "url".
        aff_url = str(
            node.get("tracking_url")
            or node.get("affiliate_url")
            or node.get("short_url")
            or node.get("deep_link")
            or ""
        ).strip()
        if not aff_url:
            return {
                "ok": False,
                "detail_status": "malformed_response",
                "message": "Cuelinks did not return a tracking_url or affiliate_url.",
                "affiliate_url": None,
                "http_status": status_code,
                "rate_limit_remaining": remaining,
            }
        aff_parsed = urlparse(aff_url)
        if (aff_parsed.scheme or "").lower() != "https" or not aff_parsed.hostname:
            return {
                "ok": False,
                "detail_status": "invalid_converted_url",
                "message": "Cuelinks returned a non-HTTPS or invalid affiliate URL.",
                "affiliate_url": None,
                "http_status": status_code,
                "rate_limit_remaining": remaining,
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
                "http_status": status_code,
                "rate_limit_remaining": remaining,
            }
        campaign_obj = node.get("campaign") if isinstance(node.get("campaign"), dict) else None
        logger.info(
            "Cuelinks link conversion succeeded (status=%s, domain=%s, campaign=%s, remaining=%s)",
            status_code,
            self._normalize_host(cleaned_url),
            campaign_obj.get("name") if campaign_obj else None,
            remaining,
        )
        return {
            "ok": True,
            "detail_status": "connected",
            "affiliate_url": aff_url,
            "tracking_url": node.get("tracking_url") or aff_url,
            "short_url": node.get("short_url"),
            "campaign": campaign_obj,
            "payout": node.get("payout"),
            "affiliated": node.get("affiliated"),
            "channel_id": channel_id,
            "http_status": status_code,
            "rate_limit_remaining": remaining,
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


def check_cuelinks_channel_status_and_alert(workspace, *, actor=None) -> dict[str, Any]:
    """Verify workspace Cuelinks channel status via GET /channels and alert Telegram on status changes."""
    from apps.accounts.models import AuditLog
    from apps.analytics.models import Notification
    from apps.analytics.services import send_workspace_telegram_message
    from apps.commerce.models import AffiliateAccount

    acc = (
        AffiliateAccount.objects.filter(workspace=workspace, network__slug="cuelinks")
        .order_by("-updated_at")
        .first()
    )
    creds: dict[str, Any] = {}
    if acc:
        if getattr(acc, "encrypted_credentials", ""):
            try:
                import json as _json

                parsed_creds = _json.loads(acc.get_credentials() or "{}")
                if isinstance(parsed_creds, dict):
                    creds.update(parsed_creds)
            except Exception:
                pass
        if acc.partner_tag:
            creds["tracking_tag"] = acc.partner_tag

    cfg = CuelinksConfig.from_credentials(creds)
    if not cfg.is_configured:
        return {
            "ok": False,
            "detail_status": "missing_api_key",
            "message": "CUELINKS_API_KEY is not configured.",
        }

    client = CuelinksApiClient(cfg)
    preferred_id = creds.get("channel_id") if isinstance(creds, dict) else None
    resolved = client.resolve_verified_channel(preferred_channel_id=preferred_id)
    new_status = str(resolved.get("detail_status") or ("connected" if resolved.get("ok") else "error"))

    last_log = (
        AuditLog.objects.filter(workspace=workspace, action="affiliate.cuelinks.channel_status")
        .order_by("-created_at")
        .first()
    )
    prev_status = str((last_log.metadata or {}).get("detail_status") or "") if (last_log and isinstance(last_log.metadata, dict)) else ""

    if new_status != prev_status:
        channel_obj = resolved.get("channel") if isinstance(resolved.get("channel"), dict) else {}
        ch_label = str(channel_obj.get("name") or resolved.get("channel_id") or "default").strip()
        msg = (
            f"Cuelinks Channel Status Update: {new_status.upper()}\n"
            f"Channel: {ch_label}\n"
            f"Detail: {resolved.get('message', '')[:220]}"
        )
        delivered = False
        try:
            delivered = bool(send_workspace_telegram_message(workspace, msg))
        except Exception:
            delivered = False

        Notification.objects.create(
            workspace=workspace,
            event_type="cuelinks.channel_status",
            severity=Notification.Severity.INFO if resolved.get("ok") else Notification.Severity.WARNING,
            title=f"Cuelinks channel {new_status}: {ch_label}",
            message=msg,
            delivered_telegram=delivered,
        )
        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action="affiliate.cuelinks.channel_status",
            resource_type="Workspace",
            resource_id=str(workspace.id),
            summary=f"Cuelinks channel status changed '{prev_status or 'none'}' -> '{new_status}'.",
            metadata={
                "detail_status": new_status,
                "previous_status": prev_status,
                "channel_id": resolved.get("channel_id"),
                "channel_name": ch_label,
                "delivered_telegram": delivered,
            },
        )
    return resolved

