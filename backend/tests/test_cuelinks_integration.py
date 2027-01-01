"""Comprehensive regression tests for official Cuelinks Publisher API integration."""
from __future__ import annotations

from unittest.mock import patch
import requests
import pytest
from apps.commerce.connectors.cuelinks import CuelinksApiClient, CuelinksConfig

pytestmark = pytest.mark.django_db


def test_cuelinks_config_missing_token():
    cfg = CuelinksConfig.from_credentials({})
    assert cfg.is_configured is False
    client = CuelinksApiClient(cfg)
    res = client.verify_credentials_live()
    assert res["connected"] is False
    assert res["status"] == "not_configured"
    assert "missing" in res["message"].lower() or "empty" in res["message"].lower()


@patch("requests.get")
def test_cuelinks_live_verification_success(mock_get):
    class MockResp:
        status_code = 200
        def json(self):
            return [{"id": 1, "name": "Amazon India"}]

    mock_get.return_value = MockResp()
    cfg = CuelinksConfig(api_token="test-token-293452", tracking_tag="293452")
    client = CuelinksApiClient(cfg)
    res = client.verify_credentials_live()
    assert res["connected"] is True
    assert res["status"] == "connected"
    assert "293452" in res["message"]


@patch("requests.get")
def test_cuelinks_live_verification_unauthorized(mock_get):
    class MockResp:
        status_code = 401
        def json(self):
            return {"error": "unauthorized"}

    mock_get.return_value = MockResp()
    cfg = CuelinksConfig(api_token="invalid-token", tracking_tag="293452")
    client = CuelinksApiClient(cfg)
    res = client.verify_credentials_live()
    assert res["connected"] is False
    assert res["status"] == "error"
    assert "authentication failed" in res["message"].lower()


@patch("requests.get")
def test_cuelinks_live_verification_forbidden(mock_get):
    class MockResp:
        status_code = 403
        def json(self):
            return {"error": "forbidden"}

    mock_get.return_value = MockResp()
    cfg = CuelinksConfig(api_token="restricted-token", tracking_tag="293452")
    client = CuelinksApiClient(cfg)
    res = client.verify_credentials_live()
    assert res["connected"] is False
    assert res["status"] == "error"
    assert "authorization failed" in res["message"].lower()


@patch("requests.get")
def test_cuelinks_live_verification_missing_status_code(mock_get):
    class MockResp:
        status_code = None
        def json(self):
            return {}

    mock_get.return_value = MockResp()
    cfg = CuelinksConfig(api_token="token", tracking_tag="293452")
    client = CuelinksApiClient(cfg)
    res = client.verify_credentials_live()
    assert res["connected"] is False
    assert res["status"] == "error"
    assert "missing or invalid response" in res["message"].lower()


@patch("requests.get")
def test_cuelinks_live_verification_network_failure(mock_get):
    mock_get.side_effect = requests.exceptions.Timeout("Connection timeout")
    cfg = CuelinksConfig(api_token="token", tracking_tag="293452")
    client = CuelinksApiClient(cfg)
    res = client.verify_credentials_live()
    assert res["connected"] is False
    assert res["status"] == "error"
    assert "network failure" in res["message"].lower() or "connection failed" in res["message"].lower()


@patch("requests.post")
def test_cuelinks_link_generation(mock_post):
    class MockResp:
        status_code = 200
        def json(self):
            return {"url": "https://links.cuelinks.com/click?s=293452&url=https%3A%2F%2Fwww.amazon.in"}

    mock_post.return_value = MockResp()
    cfg = CuelinksConfig(api_token="test-token", tracking_tag="293452")
    client = CuelinksApiClient(cfg)
    link = client.generate_affiliate_link("https://www.amazon.in")
    assert "cuelinks.com" in link
    assert "293452" in link
