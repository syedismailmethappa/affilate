"""Regression tests for product discovery, affiliate link tracking, click recording,
and Publishing Queue workspace isolation / RBAC / reconciliation safeguards.
"""
from __future__ import annotations

import io
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, User, WorkspaceMember
from apps.analytics.models import ClickEvent
from apps.automation.models import AutomationJob
from apps.commerce.discovery import (
    ensure_trackable_affiliate_link,
    find_duplicate_match,
    get_workspace_scoring_config,
    normalize_url_for_dedup,
    record_outbound_click,
    save_workspace_scoring_config,
    score_product_eligibility,
    select_daily_content_plan,
    validate_and_apply_tracking,
)
from apps.commerce.models import AffiliateAccount, AffiliateLink, Product, ProductMedia
from apps.commerce.services import import_products_from_csv
from apps.content.models import ContentDraft


def _make_product(
    workspace,
    network,
    *,
    title: str,
    category: str = Product.Category.ELECTRONICS,
    merchant: str = "DemoMart",
    sku: str = "",
    source_url: str = "https://example.com/item-1",
    affiliate_url: str = "https://example.com/item-1?ref=orig",
    status: str = Product.Status.APPROVED,
    availability: str = Product.Availability.IN_STOCK,
    price: str = "1999.00",
    description: str = "Verified technical specification details for accurate catalog scoring.",
    verified_at=None,
    offer_expires_at=None,
    merchant_restricted: bool = False,
) -> Product:
    return Product.objects.create(
        workspace=workspace,
        network=network,
        external_sku=sku,
        title=title,
        merchant=merchant,
        category=category,
        description=description,
        current_price=Decimal(price),
        currency="INR",
        availability=availability,
        source_url=source_url,
        affiliate_url=affiliate_url,
        status=status,
        verified_at=verified_at if verified_at is not None else timezone.now(),
        offer_expires_at=offer_expires_at,
        merchant_restricted=merchant_restricted,
    )


@pytest.mark.django_db
def test_duplicate_detection_sku_url_and_title(workspace_a, amazon_network):
    p = _make_product(
        workspace_a,
        amazon_network,
        title="Sony WH-1000XM5 Wireless Headphones",
        merchant="Flipkart",
        sku="SKU-XM5-01",
        source_url="https://www.flipkart.com/sony-xm5?utm_source=ig&ref=abc&pid=123",
        affiliate_url="https://www.flipkart.com/sony-xm5?pid=123",
    )

    assert normalize_url_for_dedup(p.source_url) == "https://flipkart.com/sony-xm5?pid=123"

    # Match by SKU
    sku_match = find_duplicate_match(
        workspace_a,
        title="Different Label",
        merchant="Flipkart",
        source_url="https://flipkart.com/other",
        external_sku="sku-xm5-01",
    )
    assert sku_match is not None and sku_match["reason"] == "matching_sku"

    # Match by canonical URL with different tracking params
    url_match = find_duplicate_match(
        workspace_a,
        title="Totally Different Name",
        merchant="OtherShop",
        source_url="https://flipkart.com/sony-xm5/?pid=123&utm_campaign=spring&tag=foo-21",
    )
    assert url_match is not None and url_match["reason"] == "matching_url"

    # Match by exact title
    title_match = find_duplicate_match(
        workspace_a,
        title="sony wh-1000xm5 wireless headphones!",
        merchant="Different Merchant",
        source_url="https://example.org/new-listing",
    )
    assert title_match is not None and title_match["reason"] == "exact_title"

    # Match by similar title under same merchant
    sim_match = find_duplicate_match(
        workspace_a,
        title="Sony WH-1000XM5 Wireless Headphone",
        merchant="Flipkart",
        source_url="https://example.org/another-listing",
    )
    assert sim_match is not None and sim_match["reason"] == "similar_title"


@pytest.mark.django_db
def test_affiliate_link_preserves_existing_params_and_applies_workspace_tag(workspace_a, amazon_network):
    AffiliateAccount.objects.create(
        workspace=workspace_a,
        network=amazon_network,
        account_label="Primary Tag",
        partner_tag="ismaaff-21",
        status=AffiliateAccount.Status.MANUAL_ONLY,
    )

    # Applies workspace tag while preserving existing query parameters
    res = validate_and_apply_tracking(
        "https://www.amazon.in/dp/B0TEST123?th=1&psc=1",
        partner_tag="ismaaff-21",
        network_slug="amazon-india",
    )
    assert res["applied_tag"] is True
    assert "th=1" in res["url"]
    assert "psc=1" in res["url"]
    assert "tag=ismaaff-21" in res["url"]

    # Never overwrites an existing tracking tag
    existing = validate_and_apply_tracking(
        "https://www.amazon.in/dp/B0TEST123?tag=custom-21&th=1",
        partner_tag="ismaaff-21",
        network_slug="amazon-india",
    )
    assert existing["applied_tag"] is False
    assert "tag=custom-21" in existing["url"]
    assert "ismaaff-21" not in existing["url"]

    # Never mutates short redirector URLs
    short = validate_and_apply_tracking(
        "https://amzn.to/3abcXYZ",
        partner_tag="ismaaff-21",
        network_slug="amazon-india",
    )
    assert short["applied_tag"] is False
    assert short["is_short_redirector"] is True
    assert short["url"] == "https://amzn.to/3abcXYZ"

    product = _make_product(
        workspace_a,
        amazon_network,
        title="Mechanical Keyboard",
        merchant="Amazon",
        source_url="https://www.amazon.in/dp/B0KEY123",
        affiliate_url="https://www.amazon.in/dp/B0KEY123?th=1",
    )
    link, validation = ensure_trackable_affiliate_link(workspace_a, product)
    assert link.preserves_tracking_params is True
    assert validation["applied_tag"] is True
    assert "tag=ismaaff-21" in link.destination_url
    assert "th=1" in link.destination_url


@pytest.mark.django_db
def test_record_outbound_click_increments_atomically_and_logs_event(workspace_a, amazon_network):
    product = _make_product(
        workspace_a,
        amazon_network,
        title="USB-C Dock",
        source_url="https://example.com/dock",
        affiliate_url="https://example.com/dock?aff_tag=test",
    )
    link, _ = ensure_trackable_affiliate_link(workspace_a, product)
    assert link.click_count_local == 0

    first = record_outbound_click(link.short_code, source_channel="storefront", referrer="https://example.com")
    second = record_outbound_click(link.short_code, source_channel="telegram", referrer="")
    assert first is not None and first["click_count_local"] == 1
    assert second is not None and second["click_count_local"] == 2

    link.refresh_from_db()
    assert link.click_count_local == 2
    assert ClickEvent.objects.filter(workspace=workspace_a, affiliate_link=link, is_outbound_interaction=True).count() == 2

    # HTTP click endpoint records outbound click
    client = APIClient()
    resp = client.post(f"/api/v1/commerce/links/{link.short_code}/click/", {"source_channel": "storefront"}, format="json")
    assert resp.status_code == 200
    assert resp.data["click_count_local"] == 3


@pytest.mark.django_db
def test_discovery_scoring_and_config_persistence(workspace_a, amazon_network):
    saved = save_workspace_scoring_config(
        workspace_a,
        {
            "weights": {"authorized_media": 40, "specs_completeness": 20},
            "min_eligibility_score": 70,
            "dedup_content_window_days": 14,
            "require_authorized_media": True,
        },
    )
    assert saved["weights"]["authorized_media"] == 40
    assert saved["min_eligibility_score"] == 70
    assert saved["dedup_content_window_days"] == 14
    assert saved["require_authorized_media"] is True

    reloaded = get_workspace_scoring_config(workspace_a)
    assert reloaded["require_authorized_media"] is True
    assert reloaded["weights"]["authorized_media"] == 40

    product = _make_product(
        workspace_a,
        amazon_network,
        title="Studio Monitor",
        description="short",
        status=Product.Status.DRAFT,
    )
    res = score_product_eligibility(product, reloaded)
    assert res["eligible"] is False
    assert any("approval" in b.lower() for b in res["blockers"])
    assert any("authorized" in b.lower() for b in res["blockers"])
    assert any("specification" in b.lower() for b in res["blockers"])
    assert len(res["missing_checklist"]) >= 3


@pytest.mark.django_db
def test_daily_content_plan_six_images_two_music_only_reels(workspace_a, amazon_network):
    categories = [
        Product.Category.ELECTRONICS,
        Product.Category.SMARTPHONES,
        Product.Category.COMPUTERS,
        Product.Category.HOME_KITCHEN,
        Product.Category.ACCESSORIES,
        Product.Category.FASHION,
        Product.Category.BOOKS,
        Product.Category.BEAUTY,
    ]
    created_products = []
    for idx, cat in enumerate(categories):
        p = _make_product(
            workspace_a,
            amazon_network,
            title=f"Verified Item {idx + 1}",
            category=cat,
            source_url=f"https://example.com/item-{idx + 1}",
            affiliate_url=f"https://example.com/item-{idx + 1}?ref=ok",
        )
        ProductMedia.objects.create(
            product=p,
            image_url=f"https://res.cloudinary.com/demo/image/upload/item_{idx + 1}.jpg",
            rights_status=ProductMedia.RightsStatus.AUTHORIZED,
            rights_source="merchant_feed",
            is_primary=True,
        )
        created_products.append(p)

    # Disqualified products: unapproved, expired, restricted media, and recently drafted
    _make_product(
        workspace_a,
        amazon_network,
        title="Draft Item",
        status=Product.Status.DRAFT,
        source_url="https://example.com/draft",
    )
    _make_product(
        workspace_a,
        amazon_network,
        title="Expired Item",
        offer_expires_at=timezone.now() - timedelta(hours=2),
        source_url="https://example.com/expired",
    )
    restricted = _make_product(
        workspace_a,
        amazon_network,
        title="Restricted Media Item",
        source_url="https://example.com/restricted",
    )
    ProductMedia.objects.create(
        product=restricted,
        image_url="https://example.com/restricted.jpg",
        rights_status=ProductMedia.RightsStatus.RESTRICTED,
        is_primary=True,
    )
    recent_dup = _make_product(
        workspace_a,
        amazon_network,
        title="Recently Drafted Item",
        source_url="https://example.com/recent-dup",
    )
    ContentDraft.objects.create(
        workspace=workspace_a,
        product=recent_dup,
        language="en",
        short_caption="Already created recently",
    )

    plan = select_daily_content_plan(workspace_a, image_quota=6, reel_quota=2)
    assert len(plan["selected_reels"]) == 2
    assert len(plan["selected_images"]) == 6
    assert plan["safeguards"]["music_only_default"] is True
    assert plan["safeguards"]["allow_live_publishing"] is False
    assert all(r["music_only"] is True and r["tts_called"] is False and r["auto_publish"] is False for r in plan["selected_reels"])

    picked_ids = {r["id"] for r in plan["selected_reels"]} | {r["id"] for r in plan["selected_images"]}
    assert len(picked_ids) == 8  # No repeated products within the daily plan
    assert str(restricted.id) not in picked_ids
    assert str(recent_dup.id) not in picked_ids
    assert len(plan["categories_covered"]) == 8


@pytest.mark.django_db
def test_csv_import_skips_duplicates_and_logs_audit_history(workspace_a, amazon_network, user_a):
    AffiliateAccount.objects.create(
        workspace=workspace_a,
        network=amazon_network,
        account_label="CSV Tag",
        partner_tag="csvtag-21",
        status=AffiliateAccount.Status.MANUAL_ONLY,
    )
    csv_body = (
        "title,merchant,current_price,source_url,affiliate_url,external_sku,category\n"
        "Wireless Mouse Pro,Flipkart,1299,https://flipkart.com/mouse?utm_source=ad,https://flipkart.com/mouse?pid=m1,MOU-1,computers\n"
        "Wireless Mouse Pro Duplicate,Flipkart,1299,https://flipkart.com/mouse?utm_source=email,https://flipkart.com/mouse?pid=m1,MOU-1,computers\n"
    )
    buf = io.BytesIO(csv_body.encode("utf-8"))
    buf.name = "catalog_batch.csv"

    summary = import_products_from_csv(workspace_a, buf, amazon_network, actor=user_a)
    assert summary["created"] == 1
    assert summary["duplicates_skipped"] == 1
    assert summary["errors"] == []

    link = AffiliateLink.objects.filter(workspace=workspace_a).first()
    assert link is not None and "pid=m1" in link.destination_url
    assert AuditLog.objects.filter(workspace=workspace_a, action="product.csv_imported").count() == 1


@pytest.mark.django_db
def test_automation_queue_workspace_isolation_rbac_and_reconcile_safeguards(
    workspace_a, workspace_b, user_a, user_b
):
    viewer = User.objects.create_user(email="viewer@alpha.example", password="StrongPassword!123")
    WorkspaceMember.objects.create(workspace=workspace_a, user=viewer, role=WorkspaceMember.Role.VIEWER)

    editor = User.objects.create_user(email="editor@alpha.example", password="StrongPassword!123")
    WorkspaceMember.objects.create(workspace=workspace_a, user=editor, role=WorkspaceMember.Role.EDITOR)

    job_recon = AutomationJob.objects.create(
        workspace=workspace_a,
        job_type=AutomationJob.JobType.PUBLISH_POST,
        idempotency_key="pub-recon-1",
        status=AutomationJob.Status.AWAITING_REVIEW,
        requires_reconciliation=True,
        error_class="TimeoutError",
        failure_reason="Ambiguous publish response",
    )
    job_b = AutomationJob.objects.create(
        workspace=workspace_b,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        idempotency_key="render-b-1",
        status=AutomationJob.Status.COMPLETED,
    )

    # Viewer cannot mutate jobs
    viewer_client = APIClient()
    viewer_client.force_authenticate(user=viewer)
    assert viewer_client.post(f"/api/v1/automation/jobs/{job_recon.id}/retry/").status_code == 403
    assert viewer_client.post(f"/api/v1/automation/jobs/{job_recon.id}/cancel/").status_code == 403
    assert viewer_client.post(f"/api/v1/automation/jobs/{job_recon.id}/reconcile/").status_code == 403

    # Workspace isolation: user_a cannot list or access workspace_b jobs
    owner_client = APIClient()
    owner_client.force_authenticate(user=user_a)
    list_resp = owner_client.get(f"/api/v1/automation/jobs/?workspace={workspace_a.id}")
    assert list_resp.status_code == 200
    rows = list_resp.data["results"] if isinstance(list_resp.data, dict) else list_resp.data
    assert [r["id"] for r in rows] == [str(job_recon.id)]
    assert owner_client.get(f"/api/v1/automation/jobs/{job_b.id}/").status_code == 404

    # Retry is strictly blocked while requires_reconciliation is True
    editor_client = APIClient()
    editor_client.force_authenticate(user=editor)
    blocked = editor_client.post(f"/api/v1/automation/jobs/{job_recon.id}/retry/")
    assert blocked.status_code == 409

    # Manual reconcile clears flag, cancels without retry, and writes AuditLog
    reconciled = editor_client.post(
        f"/api/v1/automation/jobs/{job_recon.id}/reconcile/",
        {"note": "Verified post was not published on Instagram."},
        format="json",
    )
    assert reconciled.status_code == 200
    job_recon.refresh_from_db()
    assert job_recon.requires_reconciliation is False
    assert job_recon.status == AutomationJob.Status.CANCELLED
    assert job_recon.payload.get("reconciled_by") == "editor@alpha.example"
    assert AuditLog.objects.filter(
        workspace=workspace_a,
        action="automation.job.reconciled",
        resource_id=str(job_recon.id),
    ).exists()

    # Discovery overview endpoint is authenticated and workspace-scoped
    overview = owner_client.get(f"/api/v1/commerce/discovery/overview/?workspace={workspace_a.id}")
    assert overview.status_code == 200
    assert "sources" in overview.data
    assert "daily_plan" in overview.data
    assert "scoring_config" in overview.data
    assert "recommended_products" in overview.data
    assert "scored_products" in overview.data


@pytest.mark.django_db
def test_public_storefront_exposes_trackable_affiliate_links(workspace_a, amazon_network):
    from apps.accounts.models import BrandKit

    BrandKit.objects.filter(workspace=workspace_a).update(storefront_enabled=True)
    product = _make_product(
        workspace_a,
        amazon_network,
        title="Portable SSD 1TB",
        source_url="https://example.com/ssd-1tb",
        affiliate_url="https://example.com/ssd-1tb?ref=store",
    )
    link, _ = ensure_trackable_affiliate_link(workspace_a, product)

    client = APIClient()
    resp = client.get(f"/api/v1/commerce/storefront/{workspace_a.slug}/")
    assert resp.status_code == 200
    assert len(resp.data["products"]) == 1
    item = resp.data["products"][0]
    assert item["short_code"] == link.short_code
    assert item["trackable_url"] == f"/api/v1/commerce/r/{link.short_code}/"

