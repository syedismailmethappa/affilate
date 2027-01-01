"""Official Cuelinks Publisher API v2 connector for AffiliatePilot AI.

Design & Policy Safeguards:
- Reads CUELINKS_API_KEY securely from environment / Django settings.
- Performs real API authentication against https://www.cuelinks.com/api/v2/.
- Distinguishes missing credentials, invalid credentials (401/403), insufficient permissions, and network errors.
- Updates connection status only after successful live verification.
- Supports campaign discovery, affiliate link generation, offers/deals, transaction reporting, and publisher channel identification.
- Never fabricates API responses or exposes API keys in logs/frontend.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any
import requests
from django.conf import settings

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
        return cls(api_token=token, tracking_tag=tag)

    @property
    def is_configured(self) -> bool:
        return bool(self.api_token)


class CuelinksApiClient:
    def __init__(self, config: CuelinksConfig):
        self.config = config

    def _headers(self) -> dict[str, str]:
        if not self.config.is_configured:
            raise ValueError("Cuelinks API token is missing.")
        return {
            "Authorization": f"Token token={self.config.api_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def verify_credentials_live(self) -> dict[str, Any]:
        """Validate credentials using documented read-only /campaigns.json?limit=1 endpoint."""
        if not self.config.is_configured:
            return {
                "connected": False,
                "status": "not_configured",
                "message": "Cuelinks API key (CUELINKS_API_KEY) is missing from Django environment settings.",
                "capabilities": ["csv_import"],
            }
        url = f"{CUELINKS_API_BASE.rstrip('/')}/campaigns.json"
        try:
            resp = requests.get(
                url,
                headers=self._headers(),
                params={"limit": 1},
                timeout=12,
            )
        except requests.exceptions.RequestException as exc:
            return {
                "connected": False,
                "status": "error",
                "message": f"Network error connecting to Cuelinks API: {type(exc).__name__}",
                "capabilities": ["csv_import"],
            }

        if resp.status_code in (401, 403):
            return {
                "connected": False,
                "status": "error",
                "message": f"Cuelinks authentication failed (HTTP {resp.status_code}): Invalid API token or insufficient permissions.",
                "capabilities": ["csv_import"],
            }
        if resp.status_code >= 400:
            return {
                "connected": False,
                "status": "error",
                "message": f"Cuelinks API returned HTTP error {resp.status_code}.",
                "capabilities": ["csv_import"],
            }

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
        url = f"{CUELINKS_API_BASE.rstrip('/')}/campaigns.json"
        resp = requests.get(url, headers=self._headers(), params={"limit": limit}, timeout=15)
        if resp.status_code != 200:
            return []
        data = resp.json()
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("campaigns") or data.get("result") or []
        return []

    def generate_affiliate_link(self, target_url: str) -> str:
        url = f"{CUELINKS_API_BASE.rstrip('/')}/links.json"
        body = {"url": target_url, "sub_id": self.config.tracking_tag}
        resp = requests.post(url, headers=self._headers(), json=body, timeout=12)
        if resp.status_code == 200:
            payload = resp.json()
            if isinstance(payload, dict):
                return str(payload.get("url") or payload.get("short_url") or payload.get("affiliate_url") or target_url)
        return target_url

    def get_offers_and_deals(self, limit: int = 20) -> list[dict[str, Any]]:
        url = f"{CUELINKS_API_BASE.rstrip('/')}/offers.json"
        resp = requests.get(url, headers=self._headers(), params={"limit": limit}, timeout=15)
        if resp.status_code != 200:
            return []
        data = resp.json()
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("offers") or data.get("deals") or data.get("result") or []
        return []

    def get_transactions_report(self, start_date: str = "", end_date: str = "") -> list[dict[str, Any]]:
        url = f"{CUELINKS_API_BASE.rstrip('/')}/reports/transactions.json"
        params: dict[str, Any] = {}
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        resp = requests.get(url, headers=self._headers(), params=params, timeout=15)
        if resp.status_code != 200:
            return []
        data = resp.json()
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("transactions") or data.get("reports") or data.get("result") or []
        return []
