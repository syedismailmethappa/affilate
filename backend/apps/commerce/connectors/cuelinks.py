"""Official Cuelinks Publisher API connector for AffiliatePilot AI with safe production diagnostics.

Design & Policy Safeguards:
- Reads CUELINKS_API_KEY securely from environment / Django settings.
- Logs credential presence as True or False only (never logs API keys, tokens, or auth headers).
- Supports header-based Cuelinks API key authentication (Token token=..., apikey).
- Returns specific diagnostics for missing credentials, invalid auth (401), insufficient permissions (403), unsupported endpoints, and network errors.
- Avoids requests.Response() fallback with None status_code.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any
import requests
from django.conf import settings

logger = logging.getLogger(__name__)

CUELINKS_API_BASE = "https://www.cuelinks.com/api/v2"


@dataclass
class CuelinksConfig:
    api_token: str = ""
    tracking_tag: str = "293452"

    @classmethod
    def from_credentials(cls, creds: dict[str, Any] | None) -> "CuelinksConfig":
        data = creds if isinstance(creds, dict) else {}
        token = str(
            data.get("api_token")
            or data.get("api_key")
            or data.get("token")
            or getattr(settings, "CUELINKS_API_KEY", "")
            or os.environ.get("CUELINKS_API_KEY", "")
        ).strip()
        tag = str(
            data.get("tracking_tag")
            or data.get("publisher_id")
            or getattr(settings, "CUELINKS_TRACKING_TAG", "293452")
            or os.environ.get("CUELINKS_TRACKING_TAG", "293452")
        ).strip() or "293452"

        logger.info("Cuelinks diagnostics - CUELINKS_API_KEY present: %s", bool(token))
        logger.info("Cuelinks diagnostics - CUELINKS_TRACKING_TAG present: %s", bool(tag))

        return cls(api_token=token, tracking_tag=tag)

    @property
    def is_configured(self) -> bool:
        return bool(self.api_token)


class CuelinksApiClient:
    def __init__(self, config: CuelinksConfig):
        self.config = config

    def _request(self, method: str, endpoint: str, params: dict[str, Any] | None = None, json_body: dict[str, Any] | None = None) -> requests.Response:
        url = f"{CUELINKS_API_BASE.rstrip('/')}/{endpoint.lstrip('/')}"
        token = self.config.api_token
        
        headers = {"Authorization": f"Token token={token}", "Accept": "application/json"}
        try:
            if method.lower() == "post":
                resp = requests.post(url, headers=headers, json=json_body, params=params, timeout=12)
            else:
                resp = requests.get(url, headers=headers, params=params, timeout=12)
            if resp.status_code == 401:
                alt_headers = {"apikey": token, "Accept": "application/json"}
                if method.lower() == "post":
                    return requests.post(url, headers=alt_headers, json=json_body, params=params, timeout=12)
                else:
                    return requests.get(url, headers=alt_headers, params=params, timeout=12)
            return resp
        except requests.exceptions.RequestException as exc:
            raise exc

    def verify_credentials_live(self) -> dict[str, Any]:
        """Validate credentials using documented read-only /campaigns.json?limit=1 endpoint."""
        if not self.config.is_configured:
            logger.warning("Cuelinks verification failed: CUELINKS_API_KEY missing or empty.")
            return {
                "connected": False,
                "status": "not_configured",
                "message": "Cuelinks API key (CUELINKS_API_KEY) is missing or empty on the Django server.",
                "capabilities": ["csv_import"],
            }

        try:
            resp = self._request("get", "campaigns.json", params={"limit": 1})
        except requests.exceptions.RequestException as exc:
            logger.error("Cuelinks connection failed: %s", type(exc).__name__)
            return {
                "connected": False,
                "status": "error",
                "message": f"Cuelinks connection failed: Network timeout or unreachable host ({type(exc).__name__}).",
                "capabilities": ["csv_import"],
            }

        if resp is None or getattr(resp, "status_code", None) is None:
            logger.warning("Cuelinks verification failed: Missing or invalid response from API server.")
            return {
                "connected": False,
                "status": "error",
                "message": "Cuelinks connection failed: Missing or invalid response from API server.",
                "capabilities": ["csv_import"],
            }

        status_code = resp.status_code
        if status_code == 401:
            logger.warning("Cuelinks authentication failed: HTTP 401 Invalid API key or token.")
            return {
                "connected": False,
                "status": "error",
                "message": "Cuelinks authentication failed (HTTP 401): Invalid API key or token.",
                "capabilities": ["csv_import"],
            }
        if status_code == 403:
            logger.warning("Cuelinks authorization failed: HTTP 403 Insufficient permissions.")
            return {
                "connected": False,
                "status": "error",
                "message": "Cuelinks authorization failed (HTTP 403): Insufficient permissions for requested publisher scope.",
                "capabilities": ["csv_import"],
            }
        if status_code in (404, 422):
            logger.warning("Cuelinks API endpoint or version not supported: HTTP %s", status_code)
            return {
                "connected": False,
                "status": "error",
                "message": f"Cuelinks API endpoint or version not supported by current API key permissions (HTTP {status_code}).",
                "capabilities": ["csv_import"],
            }
        if status_code >= 400:
            logger.warning("Cuelinks API returned HTTP error %s", status_code)
            return {
                "connected": False,
                "status": "error",
                "message": f"Cuelinks API returned HTTP error {status_code}.",
                "capabilities": ["csv_import"],
            }

        logger.info("Cuelinks live verification successful for tracking tag: %s", self.config.tracking_tag)
        return {
            "connected": True,
            "status": "connected",
            "message": f"Cuelinks live verification successful (Tracking Tag: {self.config.tracking_tag}).",
            "capabilities": [
                "campaigns_api",
                "link_generation",
                "offers_api",
                "transactions_api",
                "publisher_id",
                "csv_import",
            ],
        }

    def get_campaigns(self, limit: int = 20) -> list[dict[str, Any]]:
        try:
            resp = self._request("get", "campaigns.json", params={"limit": limit})
            if resp is None or resp.status_code != 200:
                return []
            data = resp.json()
            if isinstance(data, list):
                return data
            if isinstance(data, dict):
                return data.get("campaigns") or data.get("result") or []
        except Exception:
            pass
        return []

    def generate_affiliate_link(self, target_url: str) -> str:
        try:
            resp = self._request("post", "links.json", json_body={"url": target_url, "sub_id": self.config.tracking_tag})
            if resp is not None and resp.status_code == 200:
                payload = resp.json()
                if isinstance(payload, dict):
                    return str(payload.get("url") or payload.get("short_url") or payload.get("affiliate_url") or target_url)
        except Exception:
            pass
        return target_url

    def get_offers_and_deals(self, limit: int = 20) -> list[dict[str, Any]]:
        try:
            resp = self._request("get", "offers.json", params={"limit": limit})
            if resp is None or resp.status_code != 200:
                return []
            data = resp.json()
            if isinstance(data, list):
                return data
            if isinstance(data, dict):
                return data.get("offers") or data.get("deals") or data.get("result") or []
        except Exception:
            pass
        return []

    def get_transactions_report(self, start_date: str = "", end_date: str = "") -> list[dict[str, Any]]:
        try:
            params: dict[str, Any] = {}
            if start_date:
                params["start_date"] = start_date
            if end_date:
                params["end_date"] = end_date
            resp = self._request("get", "reports/transactions.json", params=params)
            if resp is None or resp.status_code != 200:
                return []
            data = resp.json()
            if isinstance(data, list):
                return data
            if isinstance(data, dict):
                return data.get("transactions") or data.get("reports") or data.get("result") or []
        except Exception:
            pass
        return []
