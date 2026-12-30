import io
from datetime import timedelta
from decimal import Decimal
import pytest
from django.utils import timezone

from apps.commerce.connectors.registry import get_connector
from apps.commerce.models import Product, ProductMedia
from apps.commerce.services import import_products_from_csv, select_eligible_candidate


def test_connector_never_claims_connected_without_verification():
    amazon = get_connector("amazon-india")
    res = amazon.verify_credentials({"access_key": "k"})
    assert res.connected is False

    earnkaro = get_connector("earnkaro")
    res2 = earnkaro.verify_credentials({})
    assert res2.connected is False
    assert res2.status == "manual_only"


@pytest.mark.django_db
def test_csv_product_import_and_offer_expiration(workspace_a, amazon_network):
    csv_data = (
        "title,merchant,current_price,original_price,original_price_verified,source_url,affiliate_url,image_rights\n"
        "Wireless Earbuds,AudioCorp,2499,3499,true,https://example.com/p1,https://example.com/p1?tag=ap,authorized\n"
    )
    summary = import_products_from_csv(workspace_a, io.StringIO(csv_data), amazon_network)
    assert summary["created"] == 1
    assert summary["errors"] == []

    product = Product.objects.get(workspace=workspace_a)
    assert product.current_price == Decimal("2499")
    assert product.original_price_verified is True

    # Draft & unverified product must not be eligible
    eligible, _ = product.is_eligible_for_promotion()
    assert eligible is False

    # Approved, verified, non-expired becomes eligible
    product.status = Product.Status.APPROVED
    product.verified_at = timezone.now()
    product.offer_expires_at = timezone.now() + timedelta(days=2)
    product.save()
    eligible, _ = product.is_eligible_for_promotion()
    assert eligible is True

    selected, _ = select_eligible_candidate(workspace_a)
    assert selected.id == product.id

    # Expired offer must be excluded
    product.offer_expires_at = timezone.now() - timedelta(minutes=1)
    product.save()
    eligible, reason = product.is_eligible_for_promotion()
    assert eligible is False
    assert "expired" in reason.lower()


@pytest.mark.django_db
def test_media_rights_enforcement(workspace_a, amazon_network):
    p = Product.objects.create(
        workspace=workspace_a,
        network=amazon_network,
        title="Test",
        merchant="M",
        current_price="500.00",
        source_url="https://example.com/t",
        affiliate_url="https://example.com/t?tag=x",
    )
    m_restricted = ProductMedia.objects.create(
        product=p, image_url="https://example.com/i1.jpg", rights_status=ProductMedia.RightsStatus.RESTRICTED
    )
    m_auth = ProductMedia.objects.create(
        product=p, image_url="https://example.com/i2.jpg", rights_status=ProductMedia.RightsStatus.AUTHORIZED
    )
    assert m_restricted.can_use_in_render is False
    assert m_auth.can_use_in_render is True
