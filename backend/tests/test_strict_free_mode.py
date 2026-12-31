from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, User, WorkspaceMember
from apps.analytics.models import Notification
from apps.automation.campaign import IST, prepare_daily_campaign
from apps.automation.free_tier import (
    check_free_tier_quota_for_generation,
    get_free_tier_usage_summary,
    get_server_free_mode_policy,
    is_paid_ai_video_model,
    validate_ai_model_for_free_mode,
)
from apps.automation.models import AutomationJob
from apps.automation.queue import enqueue_job, get_render_dispatch_candidates
from apps.commerce.models import AffiliateAccount, AffiliateNetwork, Product, ProductMedia
from apps.content.models import ContentDraft, MediaAsset
from apps.content.services.gemini_service import generate_marketing_content


def _make_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _create_verified_product(workspace, network, idx: int = 1) -> Product:
    product = Product.objects.create(
        workspace=workspace,
        network=network,
        title=f"Strict Free Mode Product {idx}",
        merchant="Flipkart",
        category="electronics",
        description=f"Verified specification item {idx} for strict free mode.",
        current_price=Decimal("1999.00"),
        source_url=f"https://example.com/item/{idx}",
        affiliate_url=f"https://example.com/item/{idx}?affid=free",
        status=Product.Status.APPROVED,
        verified_at=timezone.now(),
    )
    ProductMedia.objects.create(
        product=product,
        image_url=f"https://cdn.example.com/media/free-{idx}.jpg",
        rights_status=ProductMedia.RightsStatus.AUTHORIZED,
        rights_source="merchant_portal",
        allow_modification=True,
        is_primary=True,
    )
    return product


def test_default_strict_free_mode_policy_zero_budget_ffmpeg_and_no_billing():
    policy = get_server_free_mode_policy()
    assert policy["strict_free_mode"] is True
    assert policy["monthly_paid_api_budget_inr"] == 0
    assert policy["allow_paid_ai_video"] is False
    assert policy["allow_paid_integrations"] is False
    assert policy["billing_enabled"] is False
    assert policy["paid_subscriptions_enabled"] is False
    assert policy["video_animation_engine"] == "ffmpeg"
    assert policy["gemini_text_model"] == "gemini-helium"


def test_paid_ai_video_and_paid_tier_models_rejected_in_strict_free_mode():
    assert is_paid_ai_video_model("veo-2.0-generate") is True
    assert is_paid_ai_video_model("gemini-omni-1.2-flash") is True
    assert is_paid_ai_video_model("gemini-helium") is False

    assert validate_ai_model_for_free_mode("gemini-helium") == "gemini-helium"

    with pytest.raises(PermissionError):
        validate_ai_model_for_free_mode("veo-3.0")

    with pytest.raises(PermissionError):
        validate_ai_model_for_free_mode("gemini-2.5-pro")


@pytest.mark.django_db
def test_studio_render_reel_rejects_paid_ai_video_and_non_ffmpeg_engine(workspace_a, user_a, amazon_network):
    product = _create_verified_product(workspace_a, amazon_network, 1)
    client = _make_client(user_a)

    resp_paid_flag = client.post(
        "/api/v1/content/studio/render-reel/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "use_paid_ai_video": True,
        },
        format="json",
    )
    assert resp_paid_flag.status_code == 400
    assert "Strict Free Mode" in resp_paid_flag.data["detail"]

    resp_paid_engine = client.post(
        "/api/v1/content/studio/render-reel/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "video_engine": "veo",
        },
        format="json",
    )
    assert resp_paid_engine.status_code == 400
    assert "FFmpeg" in resp_paid_engine.data["detail"]


@pytest.mark.django_db
def test_auto_pause_before_github_actions_and_cloudinary_free_quotas(workspace_a, user_a, amazon_network, settings):
    settings.FREE_GH_ACTIONS_MONTHLY_MINUTES_LIMIT = 60
    settings.FREE_QUOTA_PAUSE_PCT = 80
    settings.FREE_CLOUDINARY_STORAGE_MB_LIMIT = 100
    settings.FREE_CLOUDINARY_MONTHLY_UPLOADS_LIMIT = 20

    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["automation_enabled", "global_pause"])

    product = _create_verified_product(workspace_a, amazon_network, 2)

    # Simulate 12 completed render jobs this month (~54 min / 60 min = 90% >= 80% threshold)
    for i in range(12):
        AutomationJob.objects.create(
            workspace=workspace_a,
            job_type=AutomationJob.JobType.RENDER_VIDEO,
            status=AutomationJob.Status.COMPLETED,
            idempotency_key=f"hist-vid-{i}",
            scheduled_for=timezone.now(),
            payload={"execution_seconds": 198},
        )

    queued_job, _ = enqueue_job(
        workspace_a,
        AutomationJob.JobType.RENDER_IMAGE,
        idempotency_key=f"queued-img-blocked-{workspace_a.id}",
        scheduled_for=timezone.now() - timedelta(minutes=1),
        payload={"manual_render": True, "product_id": str(product.id)},
    )

    with patch("apps.automation.free_tier.send_workspace_telegram_message", return_value=False):
        candidates = get_render_dispatch_candidates(max_dispatches=5)
        assert all(c["job_id"] != str(queued_job.id) for c in candidates)

        # Daily alert must remain idempotent (at most 1 notification + 1 audit log per day/resource)
        candidates_again = get_render_dispatch_candidates(max_dispatches=5)
        assert candidates_again == []

    assert Notification.objects.filter(workspace=workspace_a, event_type="free_tier.quota_paused").count() == 1
    assert AuditLog.objects.filter(workspace=workspace_a, action="automation.free_tier.paused").count() == 1

    # Manual render API must also return HTTP 429 cleanly
    client = _make_client(user_a)
    resp_img = client.post(
        "/api/v1/content/studio/render-image/",
        {"workspace": str(workspace_a.id), "product": str(product.id)},
        format="json",
    )
    assert resp_img.status_code == 429
    assert resp_img.data["paused_by_free_quota"] is True
    assert "github_actions" in resp_img.data["paused_resources"]

    # Daily campaign preparation must skip cleanly without generating jobs when paused by quota
    tomorrow = (timezone.now().astimezone(IST) + timedelta(days=1)).date()
    with patch("apps.automation.free_tier.send_workspace_telegram_message", return_value=False):
        prep_res = prepare_daily_campaign(workspace_a, target_date_ist=tomorrow, source="test")
    assert prep_res["skipped"] is True
    assert prep_res["paused_by_free_quota"] is True
    assert prep_res["planned_count"] == 0


@pytest.mark.django_db
def test_auto_pause_before_gemini_daily_free_quota_and_blocks_generation(workspace_a, user_a, amazon_network, settings):
    settings.FREE_GEMINI_DAILY_REQUEST_LIMIT = 10
    settings.FREE_QUOTA_PAUSE_PCT = 80

    product = _create_verified_product(workspace_a, amazon_network, 3)

    # Create 8 AI drafts today IST -> 80% >= 80% threshold
    for i in range(8):
        ContentDraft.objects.create(
            workspace=workspace_a,
            product=product,
            language="en",
            short_caption=f"Draft {i}",
            model_used="gemini-helium",
        )

    # Also test Cloudinary storage footprint check does not interfere here
    with patch("apps.automation.free_tier.send_workspace_telegram_message", return_value=False):
        gate = check_free_tier_quota_for_generation(workspace_a, resource_scope="gemini", record_alert=True)
        assert gate["allowed"] is False
        assert "gemini_free_tier" in gate["paused_resources"]

        with pytest.raises(RuntimeError):
            generate_marketing_content(product, language="en")

        client = _make_client(user_a)
        resp = client.post(
            "/api/v1/content/drafts/generate/",
            {"product": str(product.id), "language": "en"},
            format="json",
        )
        assert resp.status_code == 429
        assert resp.data["paused_by_free_quota"] is True


@pytest.mark.django_db
def test_cloudinary_free_quota_monitoring_counts_assets_and_pauses(workspace_a, amazon_network, settings):
    settings.FREE_CLOUDINARY_STORAGE_MB_LIMIT = 100
    settings.FREE_CLOUDINARY_MONTHLY_UPLOADS_LIMIT = 20
    settings.FREE_QUOTA_PAUSE_PCT = 80

    product = _create_verified_product(workspace_a, amazon_network, 4)
    # 17 uploads / 20 limit = 85% >= 80% pause threshold
    for i in range(17):
        MediaAsset.objects.create(
            workspace=workspace_a,
            product=product,
            asset_type=MediaAsset.AssetType.IMAGE,
            storage_url=f"https://res.cloudinary.com/demo/image/upload/v1/test-{i}.png",
            cloudinary_public_id=f"test-{i}",
            codec_info={"bytes": 250_000},
        )

    with patch("apps.automation.free_tier.send_workspace_telegram_message", return_value=False):
        summary = get_free_tier_usage_summary(workspace_a)
        cld = summary["quotas"]["cloudinary"]
        assert cld["monthly_uploads"] == 17
        assert cld["paused"] is True
        assert summary["generation_paused"] is True
        assert "cloudinary" in summary["paused_resources"]


@pytest.mark.django_db
def test_optional_paid_integrations_disabled_by_default_and_discovery_reports_unavailable_sources(
    workspace_a, user_a, amazon_network
):
    creators_net = AffiliateNetwork.objects.create(
        slug="amazon-creators-india", name="Amazon Creators API India", supports_api=True
    )
    account = AffiliateAccount.objects.create(
        workspace=workspace_a,
        network=creators_net,
        account_label="Optional Creators",
        status=AffiliateAccount.Status.NOT_CONFIGURED,
    )
    product = _create_verified_product(workspace_a, amazon_network, 5)
    assert product.id is not None

    client = _make_client(user_a)
    test_conn_resp = client.post(f"/api/v1/commerce/accounts/{account.id}/test-connection/", {}, format="json")
    assert test_conn_resp.status_code == 200
    assert test_conn_resp.data["connected"] is False
    assert test_conn_resp.data["status"] == "disabled_by_default"
    assert test_conn_resp.data["optional_disabled"] is True

    disc_resp = client.get(f"/api/v1/commerce/discovery/overview/?workspace={workspace_a.id}")
    assert disc_resp.status_code == 200
    assert disc_resp.data["safeguards"]["strict_free_mode"] is True
    assert disc_resp.data["safeguards"]["monthly_paid_api_budget_inr"] == 0
    assert disc_resp.data["safeguards"]["no_fabricated_trending_products"] is True
    unavailable_ids = {s["id"] for s in disc_resp.data["unavailable_sources"]}
    assert "external_trending" in unavailable_ids
    assert "amazon_creators_api" in unavailable_ids or "official_api" in unavailable_ids


@pytest.mark.django_db
def test_free_tier_endpoint_rbac_workspace_isolation_and_blocks_billing_escalation(
    workspace_a, workspace_b, user_a, user_b
):
    viewer = User.objects.create_user(email="viewer@alpha.example", password="StrongPassword!123")
    WorkspaceMember.objects.create(workspace=workspace_a, user=viewer, role=WorkspaceMember.Role.VIEWER)

    client_a = _make_client(user_a)
    client_viewer = _make_client(viewer)
    client_b = _make_client(user_b)

    # Viewer can read free-tier status for own workspace, cannot modify settings or read workspace_b
    ok_get = client_viewer.get(f"/api/v1/automation/free-tier/?workspace={workspace_a.id}")
    assert ok_get.status_code == 200
    assert ok_get.data["policy"]["monthly_paid_api_budget_inr"] == 0

    forbidden_post = client_viewer.post(
        "/api/v1/automation/free-tier/",
        {"workspace": str(workspace_a.id), "pause_at_pct": 75},
        format="json",
    )
    assert forbidden_post.status_code == 403

    cross_ws = client_b.get(f"/api/v1/automation/free-tier/?workspace={workspace_a.id}")
    assert cross_ws.status_code == 404

    # Owner cannot enable paid AI video, activate billing, or breach ₹0 budget
    bad_video = client_a.post(
        "/api/v1/automation/free-tier/",
        {"workspace": str(workspace_a.id), "allow_paid_ai_video": True},
        format="json",
    )
    assert bad_video.status_code == 400

    bad_billing = client_a.post(
        "/api/v1/automation/free-tier/",
        {"workspace": str(workspace_a.id), "activate_billing": True},
        format="json",
    )
    assert bad_billing.status_code == 400

    good_post = client_a.post(
        "/api/v1/automation/free-tier/",
        {
            "workspace": str(workspace_a.id),
            "pause_at_pct": 75,
            "auto_pause_before_quota": True,
            "monthly_paid_api_budget_inr": 5000,  # Must stay clamped to ₹0 in Strict Free Mode
        },
        format="json",
    )
    assert good_post.status_code == 200
    assert good_post.data["policy"]["pause_at_pct"] == 75
    assert good_post.data["policy"]["monthly_paid_api_budget_inr"] == 0
    assert good_post.data["policy"]["billing_enabled"] is False
