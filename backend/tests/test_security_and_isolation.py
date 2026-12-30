import pytest
from rest_framework.test import APIClient

from apps.commerce.models import Product
from apps.core.security import (
    csv_safe_cell,
    decrypt_secret,
    encrypt_secret,
    sanitize_error_message,
    validate_safe_external_url,
)


@pytest.mark.django_db
def test_workspace_isolation_blocks_cross_tenant_products(user_a, user_b, workspace_a, workspace_b, amazon_network):
    Product.objects.create(
        workspace=workspace_a,
        network=amazon_network,
        title="Alpha Private Product",
        merchant="Merchant A",
        current_price="1999.00",
        source_url="https://example.com/a",
        affiliate_url="https://example.com/a?tag=alpha",
    )
    client = APIClient()
    client.force_authenticate(user=user_b)
    resp = client.get("/api/v1/commerce/products/")
    assert resp.status_code == 200
    titles = [item["title"] for item in resp.data.get("results", resp.data)]
    assert "Alpha Private Product" not in titles


def test_secret_encryption_roundtrip():
    token = "sample_oauth_token_value"
    encrypted = encrypt_secret(token)
    assert encrypted != token
    assert decrypt_secret(encrypted) == token


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1/admin",
        "http://localhost:8000/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "file:///etc/passwd",
        "javascript:alert(1)",
    ],
)
def test_ssrf_guard_blocks_unsafe_urls(bad_url):
    with pytest.raises(ValueError):
        validate_safe_external_url(bad_url, resolve_dns=False)


def test_csv_formula_escaping():
    assert csv_safe_cell("=CMD|' /C calc'!A0").startswith("'")
    assert csv_safe_cell("+SUM(A1:A2)").startswith("'")
    assert csv_safe_cell("-1+1").startswith("'")
    assert csv_safe_cell("@IMPORTXML()").startswith("'")
    assert csv_safe_cell("normal_tx_123") == "normal_tx_123"


def test_log_sanitization_redacts_tokens():
    cleaned = sanitize_error_message("Failed call with Authorization: Bearer secret12345")
    assert "secret12345" not in cleaned
    assert "[REDACTED]" in cleaned
