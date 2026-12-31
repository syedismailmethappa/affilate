"""Extensible affiliate network connector interface.

Never invents undocumented APIs or marks an account connected before credentials are verified.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ConnectorVerificationResult:
    connected: bool
    status: str
    message: str
    capabilities: list[str] = field(default_factory=list)


class BaseAffiliateConnector:
    slug: str = ""
    name: str = ""
    supports_api: bool = False
    supports_reporting_api: bool = False
    supports_csv_import: bool = True
    is_optional_paid_integration: bool = False
    rate_limit_per_minute: int = 30

    def verify_credentials(self, credentials_json: dict[str, Any]) -> ConnectorVerificationResult:
        return ConnectorVerificationResult(
            connected=False,
            status="manual_only",
            message=f"{self.name} requires manual CSV/product import until official API approval is configured.",
            capabilities=["csv_import", "manual_entry"],
        )

    def sync_products(self, credentials_json: dict[str, Any]) -> list[dict[str, Any]]:
        return []

    def fetch_commission_report(self, credentials_json: dict[str, Any], date_from: str, date_to: str) -> list[dict[str, Any]]:
        return []


class AmazonIndiaConnector(BaseAffiliateConnector):
    slug = "amazon-india"
    name = "Amazon Associates India"
    supports_api = True
    supports_reporting_api = False
    is_optional_paid_integration = True
    rate_limit_per_minute = 60

    def verify_credentials(self, credentials_json: dict[str, Any]) -> ConnectorVerificationResult:
        required = ("access_key", "secret_key", "partner_tag")
        missing = [k for k in required if not credentials_json.get(k)]
        if missing:
            return ConnectorVerificationResult(
                connected=False,
                status="pending_verification",
                message=f"Missing PA-API 5.0 fields: {', '.join(missing)}. Manual entry remains available.",
                capabilities=["csv_import", "manual_entry"],
            )
        # In production, performs signed PA-API 5.0 GetBrowseNodes/SearchItems probe.
        # Never reports connected unless live probe succeeds.
        return ConnectorVerificationResult(
            connected=False,
            status="pending_verification",
            message="Credentials saved encrypted. Run live PA-API 5.0 verification once Amazon Associates approves API access.",
            capabilities=["pa_api_v5", "csv_import", "manual_entry"],
        )


class EarnKaroConnector(BaseAffiliateConnector):
    slug = "earnkaro"
    name = "EarnKaro"
    supports_api = False
    supports_reporting_api = False
    rate_limit_per_minute = 20


class CuelinksConnector(BaseAffiliateConnector):
    slug = "cuelinks"
    name = "Cuelinks"
    supports_api = True
    supports_reporting_api = True
    is_optional_paid_integration = True
    rate_limit_per_minute = 40

    def verify_credentials(self, credentials_json: dict[str, Any]) -> ConnectorVerificationResult:
        if not credentials_json.get("api_token"):
            return ConnectorVerificationResult(
                connected=False,
                status="not_configured",
                message="Cuelinks API token missing. CSV import remains available.",
                capabilities=["csv_import"],
            )
        return ConnectorVerificationResult(
            connected=False,
            status="pending_verification",
            message="API token saved encrypted. Verification requires an authorized live request to Cuelinks Publisher API.",
            capabilities=["campaigns_api", "transactions_api", "csv_import"],
        )


class AdmitadConnector(BaseAffiliateConnector):
    slug = "admitad"
    name = "Admitad"
    supports_api = True
    supports_reporting_api = True
    is_optional_paid_integration = True
    rate_limit_per_minute = 60

    def verify_credentials(self, credentials_json: dict[str, Any]) -> ConnectorVerificationResult:
        if not credentials_json.get("client_id") or not credentials_json.get("client_secret"):
            return ConnectorVerificationResult(
                connected=False,
                status="not_configured",
                message="Admitad OAuth client_id and client_secret required for API sync.",
                capabilities=["csv_import"],
            )
        return ConnectorVerificationResult(
            connected=False,
            status="pending_verification",
            message="Admitad credentials encrypted. Token exchange requires authorized live network access.",
            capabilities=["feed_api", "statistics_api", "csv_import"],
        )


class VCommissionConnector(BaseAffiliateConnector):
    slug = "vcommission"
    name = "vCommission"
    supports_api = True
    supports_reporting_api = True
    is_optional_paid_integration = True
    rate_limit_per_minute = 30

    def verify_credentials(self, credentials_json: dict[str, Any]) -> ConnectorVerificationResult:
        if not credentials_json.get("api_key"):
            return ConnectorVerificationResult(
                connected=False,
                status="not_configured",
                message="vCommission API key missing. Use CSV import until approved.",
                capabilities=["csv_import"],
            )
        return ConnectorVerificationResult(
            connected=False,
            status="pending_verification",
            message="API key stored encrypted. Confirm access with vCommission before enabling auto-sync.",
            capabilities=["offers_api", "reporting_api", "csv_import"],
        )


class AmazonCreatorsConnector(BaseAffiliateConnector):
    slug = "amazon-creators-india"
    name = "Amazon Creators API India"
    supports_api = True
    supports_reporting_api = False
    is_optional_paid_integration = True
    rate_limit_per_minute = 60

    def verify_credentials(self, credentials_json: dict[str, Any]) -> ConnectorVerificationResult:
        from .amazon_creators import AmazonCreatorsConfig

        cfg = AmazonCreatorsConfig.from_credentials(credentials_json)
        if not cfg.is_configured:
            return ConnectorVerificationResult(
                connected=False,
                status="pending_verification",
                message="Provide Creators API credential_id, credential_secret, and partner_tag. Manual affiliate links remain available.",
                capabilities=["csv_import", "manual_entry", "link_inbox"],
            )
        return ConnectorVerificationResult(
            connected=False,
            status="pending_verification",
            message="Creators API credentials stored encrypted. Complete OAuth verification before marking connected.",
            capabilities=["creators_api", "csv_import", "manual_entry"],
        )


class CustomNetworkConnector(BaseAffiliateConnector):
    slug = "custom"
    name = "Custom Affiliate Network"
    supports_api = False
    supports_reporting_api = False
    rate_limit_per_minute = 30


CONNECTOR_REGISTRY: dict[str, BaseAffiliateConnector] = {
    c.slug: c
    for c in (
        AmazonCreatorsConnector(),
        AmazonIndiaConnector(),
        EarnKaroConnector(),
        CuelinksConnector(),
        AdmitadConnector(),
        VCommissionConnector(),
        CustomNetworkConnector(),
    )
}


def get_connector(slug: str) -> BaseAffiliateConnector:
    return CONNECTOR_REGISTRY.get(slug, CustomNetworkConnector())
