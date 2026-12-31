from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, User, WorkspaceMember
from apps.analytics.models import (
    ClickEvent,
    CommissionRecord,
    Notification,
    NotificationChannel,
    ReportRun,
)
from apps.automation.campaign import (
    IST,
    prepare_daily_campaign,
    send_campaign_approval_reminders,
    send_daily_campaign_report,
)
from apps.automation.models import AutomationJob, PublishedPost, PublishingSlot, ScheduledPost
from apps.automation.publisher import execute_prepare_publishing_job, execute_publish_post_job
from apps.automation.queue import enqueue_job, seed_default_schedule
from apps.commerce.models import AffiliateNetwork, Product, ProductMedia
from apps.content.models import ContentDraft, MediaAsset
from apps.media_pipeline.worker import _attach_rendered_asset_to_draft_and_post
from apps.publishing.models import SocialAccountConnection


def _make_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _make_worker_client(token="test-worker-token-value"):
    client = APIClient()
    client.credentials(HTTP_X_WORKER_TOKEN=token)
    return client


def _create_verified_product(
    workspace,
    network,
    idx: int,
    *,
    category: str = "electronics",
    merchant: str = "Flipkart",
    current_price: str = "2499.00",
    with_authorized_media: bool = True,
    status: str = Product.Status.APPROVED,
    source_url: str | None = None,
    affiliate_url: str | None = None,
    last_promoted_at=None,
) -> Product:
    product = Product.objects.create(
        workspace=workspace,
        network=network,
        title=f"Campaign Product {idx}",
        merchant=merchant,
        category=category,
        description=f"Verified specification item {idx} for daily campaign automation.",
        current_price=Decimal(current_price),
        original_price=None,
        source_url=source_url or f"https://example.com/p/{idx}",
        affiliate_url=affiliate_url or f"https://example.com/p/{idx}?tag=affiliate",
        status=status,
        verified_at=timezone.now(),
        last_promoted_at=last_promoted_at,
    )
    if with_authorized_media:
        ProductMedia.objects.create(
            product=product,
            image_url=f"https://cdn.example.com/media/{idx}.jpg",
            rights_status=ProductMedia.RightsStatus.AUTHORIZED,
            rights_source="merchant_portal",
            allow_modification=True,
            is_primary=True,
        )
    return product


def _connect_instagram(workspace):
    ig = SocialAccountConnection.objects.create(
        workspace=workspace,
        provider=SocialAccountConnection.Provider.INSTAGRAM,
        external_account_id="17841400000099999",
        account_name="Daily Deals Official",
        username="daily_deals_official",
        status=SocialAccountConnection.Status.CONNECTED,
        can_publish=True,
        is_selected=True,
        token_expires_at=timezone.now() + timedelta(days=30),
    )
    ig.set_access_token("valid-ig-token-for-campaign-tests")
    ig.save()
    return ig


def _fake_generate_marketing(product: Product, language: str = "en"):
    if language == "ta":
        return {
            "recommendation": f"{product.title} தினசரி பயன்பாட்டிற்கு ஏற்ற தேர்வு.",
            "short_caption": f"{product.title} — சரிபார்க்கப்பட்ட தயாரிப்பு விவரம். விலை: {product.public_price_display}.",
            "features_summary": ["சரிபார்க்கப்பட்ட விவரக்குறிப்பு"],
            "comparison_notes": "உண்மையான தரவுகள் மட்டுமே.",
            "advantages_limitations": {"advantages": ["நம்பகமான தரம்"], "limitations": []},
            "call_to_action": "கடை இணைப்பைப் பார்க்கவும்.",
            "hashtags": ["#TechTamil", "#AffiliateDeals"],
            "reel_narration": "",
            "story_content": "",
            "affiliate_disclosure": "",
            "script_validation_passed": True,
            "script_validation_errors": [],
            "model_used": "gemini-test-ta",
        }
    return {
        "recommendation": f"{product.title} is a solid verified pick.",
        "short_caption": f"{product.title} — verified details. Price: {product.public_price_display}.",
        "features_summary": ["Verified spec"],
        "comparison_notes": "No fabricated claims.",
        "advantages_limitations": {"advantages": ["Verified quality"], "limitations": []},
        "call_to_action": "Visit storefront link.",
        "hashtags": ["#VerifiedDeals", "#Tech"],
        "reel_narration": "",
        "story_content": "",
        "affiliate_disclosure": "",
        "script_validation_passed": True,
        "script_validation_errors": [],
        "model_used": "gemini-test-en",
    }


@pytest.mark.django_db
def test_seed_default_schedule_creates_6_images_2_reels_and_preserves_custom_schedules(
    workspace_a,
):
    slots = seed_default_schedule(workspace_a)
    assert len(slots) == 8

    img_times = sorted(
        s.time_ist.strftime("%H:%M") for s in slots if s.content_kind == PublishingSlot.ContentKind.IMAGE
    )
    reel_times = sorted(
        s.time_ist.strftime("%H:%M") for s in slots if s.content_kind == PublishingSlot.ContentKind.REEL
    )
    rep_times = [
        s.time_ist.strftime("%H:%M") for s in slots if s.content_kind == PublishingSlot.ContentKind.REPORT
    ]
    assert img_times == ["08:00", "10:00", "13:00", "15:00", "17:00", "20:00"]
    assert reel_times == ["12:00", "19:00"]
    assert rep_times == []

    # Custom schedules must be preserved when sync_defaults=False.
    first_slot = PublishingSlot.objects.filter(workspace=workspace_a, time_ist=time(8, 0)).first()
    first_slot.is_active = False
    first_slot.save(update_fields=["is_active"])
    preserved = seed_default_schedule(workspace_a, sync_defaults=False)
    assert len(preserved) == 8
    first_slot.refresh_from_db()
    assert first_slot.is_active is False

    # sync_defaults=True restores defaults cleanly without duplicates.
    restored = seed_default_schedule(workspace_a, sync_defaults=True)
    assert len(restored) == 8
    assert PublishingSlot.objects.filter(workspace=workspace_a).count() == 8
    first_slot.refresh_from_db()
    assert first_slot.is_active is True


@pytest.mark.django_db
def test_prepare_daily_campaign_selects_6_images_2_reels_no_repeats_manual_amazon_music_only_and_idempotent(
    workspace_a, amazon_network, settings
):
    settings.TELEGRAM_BOT_TOKEN = "tg-test-token"
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["automation_enabled", "global_pause"])

    flipkart_net = AffiliateNetwork.objects.create(
        slug="flipkart-affiliate", name="Flipkart Affiliate", supports_api=False
    )
    NotificationChannel.objects.create(
        workspace=workspace_a,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="99887766",
        is_enabled=True,
    )

    # Seed 9 Flipkart/other products + 1 manual Amazon link without PA-API (current_price=0)
    cats = ["electronics", "smartphones", "computers", "fashion", "home_kitchen", "books", "accessories", "beauty", "other"]
    for idx in range(1, 10):
        _create_verified_product(
            workspace_a,
            flipkart_net,
            idx,
            category=cats[(idx - 1) % len(cats)],
            merchant="Flipkart",
            current_price=f"{1499 + idx * 100}.00",
            with_authorized_media=True,
        )
    manual_amazon = _create_verified_product(
        workspace_a,
        amazon_network,
        10,
        category="electronics",
        merchant="Amazon India",
        current_price="0.00",
        with_authorized_media=True,
        source_url="https://www.amazon.in/dp/B0TESTMANUAL",
        affiliate_url="https://www.amazon.in/dp/B0TESTMANUAL?tag=demo-21",
    )
    assert manual_amazon.public_price_display == "Check price on Amazon"

    tomorrow = (timezone.now().astimezone(IST) + timedelta(days=1)).date()
    mock_tg = MagicMock()
    mock_tg.status_code = 200

    with patch("apps.automation.campaign.generate_marketing_content", side_effect=_fake_generate_marketing), patch(
        "apps.analytics.services.requests.post", return_value=mock_tg
    ) as mock_tg_post:
        res = prepare_daily_campaign(
            workspace_a,
            target_date_ist=tomorrow,
            source="test-run",
            allow_while_paused=False,
        )

    assert res["skipped"] is False
    assert res["planned_count"] == 8

    day_posts = ScheduledPost.objects.filter(workspace=workspace_a, idempotency_key__startswith=f"campaign:{workspace_a.id}:{tomorrow.isoformat()}:")
    assert day_posts.count() == 8
    assert day_posts.filter(content_kind="image").count() == 6
    assert day_posts.filter(content_kind="reel").count() == 2

    # Never repeat products across same-day campaign slots
    selected_product_ids = [str(p.product_id) for p in day_posts]
    assert len(set(selected_product_ids)) == 8

    # All drafts must remain AWAITING_REVIEW (never auto-approved) and contain tracked storefront link + disclosure
    for post in day_posts.select_related("draft"):
        assert post.draft is not None
        assert post.draft.approval_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW
        assert post.draft.reel_narration == ""
        meta = post.draft.advantages_limitations or {}
        assert meta.get("live_publish_confirmed") is False
        assert f"/?storefront={workspace_a.slug}&product={post.product_id}" in (meta.get("tracked_storefront_url") or "")
        assert (post.draft.short_caption or "").strip()

    # Check RENDER_IMAGE presets vary & RENDER_VIDEO Reels are music-only with zero TTS narration
    image_jobs = list(AutomationJob.objects.filter(workspace=workspace_a, job_type=AutomationJob.JobType.RENDER_IMAGE))
    video_jobs = list(AutomationJob.objects.filter(workspace=workspace_a, job_type=AutomationJob.JobType.RENDER_VIDEO))
    assert len(image_jobs) == 6
    assert len(video_jobs) == 2

    presets = {j.payload.get("preset_key") for j in image_jobs}
    assert len(presets) >= 2

    for vj in video_jobs:
        assert vj.payload["music_only"] is True
        assert vj.payload["tts_skipped"] is True
        assert vj.payload.get("animation_style")
        assert vj.payload.get("music_track_id")

    assert mock_tg_post.call_count == 1

    # Calling prepare_daily_campaign a second time for same IST date is idempotent
    with patch("apps.automation.campaign.generate_marketing_content", side_effect=_fake_generate_marketing), patch(
        "apps.analytics.services.requests.post", return_value=mock_tg
    ) as mock_tg_repeat:
        res_repeat = prepare_daily_campaign(
            workspace_a,
            target_date_ist=tomorrow,
            source="test-repeat",
        )
    assert res_repeat["planned_count"] == 0
    assert mock_tg_repeat.call_count == 0
    assert ScheduledPost.objects.filter(workspace=workspace_a).count() == 8


@pytest.mark.django_db
def test_prepare_daily_campaign_generates_fewer_posts_when_insufficient_eligible_products(
    workspace_a, amazon_network
):
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["automation_enabled", "global_pause"])

    # Only 2 eligible products + 1 manual Amazon product + 1 unapproved draft product (should be excluded)
    _create_verified_product(workspace_a, amazon_network, 1, source_url="https://amazon.in/dp/B000000001", affiliate_url="https://amazon.in/dp/B000000001?tag=x")
    _create_verified_product(workspace_a, amazon_network, 2, source_url="https://amazon.in/dp/B000000002", affiliate_url="https://amazon.in/dp/B000000002?tag=x")
    _create_verified_product(
        workspace_a,
        amazon_network,
        3,
        status=Product.Status.DRAFT,
        source_url="https://amazon.in/dp/B000000003",
        affiliate_url="https://amazon.in/dp/B000000003?tag=x",
    )

    tomorrow = (timezone.now().astimezone(IST) + timedelta(days=1)).date()
    with patch("apps.automation.campaign.generate_marketing_content", side_effect=_fake_generate_marketing), patch(
        "apps.analytics.services.send_workspace_telegram_message", return_value=True
    ):
        res = prepare_daily_campaign(workspace_a, target_date_ist=tomorrow, source="small-catalog")

    # Never pad/duplicate beyond the 2 eligible products
    assert res["planned_count"] == 2
    assert ScheduledPost.objects.filter(workspace=workspace_a).count() == 2


@pytest.mark.django_db
def test_render_attachment_links_asset_without_auto_approving_and_unapproved_campaign_posts_skip_cleanly(
    workspace_a, user_a, amazon_network, settings
):
    settings.DRY_RUN = False
    settings.ALLOW_LIVE_PUBLISHING = True
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = True
    settings.AUTOMATION_ENABLED = True
    settings.TELEGRAM_BOT_TOKEN = "tg-test-token"

    workspace_a.preview_mode = False
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["preview_mode", "automation_enabled", "global_pause"])

    _connect_instagram(workspace_a)
    NotificationChannel.objects.create(
        workspace=workspace_a,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="11223344",
        is_enabled=True,
    )

    p1 = _create_verified_product(workspace_a, amazon_network, 1)
    draft = ContentDraft.objects.create(
        workspace=workspace_a,
        product=p1,
        language="en",
        short_caption="Verified campaign post copy.",
        affiliate_disclosure="Affiliate disclosure.",
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        script_validation_passed=True,
        advantages_limitations={"live_publish_confirmed": False},
    )
    rendered_asset = MediaAsset.objects.create(
        workspace=workspace_a,
        product=p1,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/camp1.png",
        cloudinary_public_id="demo/camp1",
        width=1080,
        height=1080,
        codec_info={"kind": "rendered_promo", "rights_verified": True},
    )

    # Due unapproved campaign post
    due_dt = timezone.now() - timedelta(minutes=2)
    post = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=p1,
        draft=draft,
        media_asset=None,
        channel="instagram",
        content_kind="image",
        scheduled_for=due_dt,
        idempotency_key=f"campaign:{workspace_a.id}:{due_dt.date().isoformat()}:slot1",
        status=ScheduledPost.Status.PLANNED,
        is_dry_run=False,
    )

    _attach_rendered_asset_to_draft_and_post(
        rendered_asset,
        workspace=workspace_a,
        draft_id=str(draft.id),
        scheduled_post_id=str(post.id),
    )
    draft.refresh_from_db()
    post.refresh_from_db()
    assert draft.approval_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW
    assert draft.advantages_limitations["media_asset_id"] == str(rendered_asset.id)
    assert post.media_asset_id == rendered_asset.id

    # Now execute prepare_publishing when due while draft is still AWAITING_REVIEW -> SKIPPED cleanly without Meta call
    prep_job, _ = enqueue_job(
        workspace_a,
        AutomationJob.JobType.PREPARE_PUBLISHING,
        idempotency_key=f"prepare_publishing:{post.id}",
        scheduled_for=due_dt,
        payload={
            "daily_campaign": True,
            "scheduled_post_id": str(post.id),
            "is_dry_run": False,
        },
    )
    mock_tg = MagicMock()
    mock_tg.status_code = 200
    with patch("apps.automation.publisher._publish_to_meta") as mock_meta, patch(
        "apps.analytics.services.requests.post", return_value=mock_tg
    ) as mock_tg_post:
        res = execute_prepare_publishing_job(prep_job, "worker-test")

    assert res["ok"] is True
    assert res["skipped"] is True
    assert res["published_to_meta"] is False
    assert mock_meta.call_count == 0
    assert mock_tg_post.call_count == 1

    post.refresh_from_db()
    prep_job.refresh_from_db()
    assert post.status == ScheduledPost.Status.SKIPPED
    assert "not approved" in post.skip_reason.lower()
    assert prep_job.status == AutomationJob.Status.SKIPPED
    assert PublishedPost.objects.filter(scheduled_post=post).count() == 0

    # Even if a publish_post job exists for an unapproved/skipped campaign post, it skips cleanly without calling Meta
    post2 = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=p1,
        draft=draft,
        media_asset=rendered_asset,
        channel="instagram",
        content_kind="image",
        scheduled_for=due_dt,
        idempotency_key=f"campaign:{workspace_a.id}:{due_dt.date().isoformat()}:slot2",
        status=ScheduledPost.Status.READY,
        is_dry_run=False,
    )
    pub_job, _ = enqueue_job(
        workspace_a,
        AutomationJob.JobType.PUBLISH_POST,
        idempotency_key=f"publish_post:{post2.id}",
        scheduled_for=due_dt,
        payload={"daily_campaign": True, "scheduled_post_id": str(post2.id), "is_dry_run": False},
    )
    with patch("apps.automation.publisher._publish_to_meta") as mock_meta, patch(
        "apps.analytics.services.requests.post", return_value=mock_tg
    ):
        pub_res = execute_publish_post_job(pub_job, "worker-test")

    assert pub_res["skipped"] is True
    assert mock_meta.call_count == 0
    post2.refresh_from_db()
    pub_job.refresh_from_db()
    assert post2.status == ScheduledPost.Status.SKIPPED
    assert pub_job.status == AutomationJob.Status.SKIPPED


@pytest.mark.django_db
def test_bulk_review_rbac_workspace_isolation_dry_run_preservation_and_reject_skip(
    workspace_a, workspace_b, user_a, user_b, amazon_network, settings
):
    settings.DRY_RUN = False
    settings.ALLOW_LIVE_PUBLISHING = True
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = True
    settings.AUTOMATION_ENABLED = True
    workspace_a.preview_mode = False
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["preview_mode", "automation_enabled", "global_pause"])

    editor_user = User.objects.create_user(email="editor@alpha.example", password="StrongPassword!123")
    WorkspaceMember.objects.create(workspace=workspace_a, user=editor_user, role=WorkspaceMember.Role.EDITOR)

    p1 = _create_verified_product(workspace_a, amazon_network, 1)
    p2 = _create_verified_product(workspace_a, amazon_network, 2)
    p3 = _create_verified_product(workspace_a, amazon_network, 3)
    pb = _create_verified_product(workspace_b, amazon_network, 99)

    d_live_default = ContentDraft.objects.create(
        workspace=workspace_a,
        product=p1,
        language="en",
        short_caption="Draft 1",
        affiliate_disclosure="Disc.",
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        script_validation_passed=True,
    )
    d_dry_existing = ContentDraft.objects.create(
        workspace=workspace_a,
        product=p2,
        language="en",
        short_caption="Draft 2",
        affiliate_disclosure="Disc.",
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        script_validation_passed=True,
    )
    d_reject = ContentDraft.objects.create(
        workspace=workspace_a,
        product=p3,
        language="en",
        short_caption="Draft 3",
        affiliate_disclosure="Disc.",
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        script_validation_passed=True,
    )
    d_other_ws = ContentDraft.objects.create(
        workspace=workspace_b,
        product=pb,
        language="en",
        short_caption="Other ws",
        affiliate_disclosure="Disc.",
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        script_validation_passed=True,
    )

    future_dt = timezone.now() + timedelta(hours=3)
    post_d1 = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=p1,
        draft=d_live_default,
        channel="instagram",
        content_kind="image",
        scheduled_for=future_dt,
        idempotency_key=f"campaign:{workspace_a.id}:2026-12-31:s1",
        status=ScheduledPost.Status.PLANNED,
        is_dry_run=False,
    )
    post_d2_dry = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=p2,
        draft=d_dry_existing,
        channel="instagram",
        content_kind="image",
        scheduled_for=future_dt + timedelta(hours=1),
        idempotency_key=f"campaign:{workspace_a.id}:2026-12-31:s2",
        status=ScheduledPost.Status.PLANNED,
        is_dry_run=True,
    )
    post_d3_rej = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=p3,
        draft=d_reject,
        channel="instagram",
        content_kind="reel",
        scheduled_for=future_dt + timedelta(hours=2),
        idempotency_key=f"campaign:{workspace_a.id}:2026-12-31:s3",
        status=ScheduledPost.Status.PLANNED,
        is_dry_run=True,
    )

    # Editor cannot bulk-approve
    editor_resp = _make_client(editor_user).post(
        "/api/v1/content/drafts/bulk-review/",
        {"workspace": str(workspace_a.id), "action": "approve", "draft_ids": [str(d_live_default.id)]},
        format="json",
    )
    assert editor_resp.status_code == 403

    # Owner bulk approves d1 (without confirm_live_publish) -> stays DRY_RUN safe default; cross-workspace ID is rejected cleanly
    approve_resp = _make_client(user_a).post(
        "/api/v1/content/drafts/bulk-review/",
        {
            "workspace": str(workspace_a.id),
            "action": "approve",
            "draft_ids": [str(d_live_default.id), str(d_other_ws.id)],
            "confirm_live_publish": False,
        },
        format="json",
    )
    assert approve_resp.status_code == 200
    assert approve_resp.data["updated_count"] == 1
    assert len(approve_resp.data["errors"]) == 1
    post_d1.refresh_from_db()
    d_live_default.refresh_from_db()
    d_other_ws.refresh_from_db()
    assert d_live_default.approval_status == ContentDraft.ApprovalStatus.APPROVED
    assert d_live_default.advantages_limitations["live_publish_confirmed"] is False
    assert post_d1.is_dry_run is True
    assert d_other_ws.approval_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW

    # Approving d2 WITH confirm_live_publish=True must NEVER convert existing is_dry_run=True post to live
    approve_live_resp = _make_client(user_a).post(
        "/api/v1/content/drafts/bulk-review/",
        {
            "workspace": str(workspace_a.id),
            "action": "approve",
            "draft_ids": [str(d_dry_existing.id)],
            "confirm_live_publish": True,
        },
        format="json",
    )
    assert approve_live_resp.status_code == 200
    post_d2_dry.refresh_from_db()
    assert post_d2_dry.is_dry_run is True

    # Rejecting d3 cleanly skips its linked campaign post
    rej_resp = _make_client(user_a).post(
        "/api/v1/content/drafts/bulk-review/",
        {
            "workspace": str(workspace_a.id),
            "action": "reject",
            "draft_ids": [str(d_reject.id)],
            "note": "Needs updated product photo.",
        },
        format="json",
    )
    assert rej_resp.status_code == 200
    post_d3_rej.refresh_from_db()
    d_reject.refresh_from_db()
    assert d_reject.approval_status == ContentDraft.ApprovalStatus.REJECTED
    assert post_d3_rej.status == ScheduledPost.Status.SKIPPED


@pytest.mark.django_db
def test_daily_campaign_endpoints_slots_and_idempotent_2200_ist_report(
    workspace_a, workspace_b, user_a, user_b, amazon_network, settings
):
    settings.TELEGRAM_BOT_TOKEN = "tg-test-token"
    NotificationChannel.objects.create(
        workspace=workspace_a,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="77665544",
        is_enabled=True,
    )
    p1 = _create_verified_product(workspace_a, amazon_network, 1)
    today_ist = timezone.now().astimezone(IST).date()

    # Record a live PublishedPost, a ClickEvent, and a CommissionRecord without reported_clicks -> merchant clicks must report "Unavailable"
    live_post = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=p1,
        channel="instagram",
        content_kind="image",
        scheduled_for=timezone.now(),
        idempotency_key=f"campaign:{workspace_a.id}:{today_ist.isoformat()}:live1",
        status=ScheduledPost.Status.PUBLISHED,
        is_dry_run=False,
    )
    PublishedPost.objects.create(
        workspace=workspace_a,
        scheduled_post=live_post,
        product=p1,
        channel="instagram",
        platform_post_id="17999900001",
        published_url="https://www.instagram.com/p/C_CAMPAIGN_TEST/",
        is_dry_run=False,
    )
    ClickEvent.objects.create(workspace=workspace_a, product=p1, source_channel="storefront")
    CommissionRecord.objects.create(
        workspace=workspace_a,
        network=amazon_network,
        product=p1,
        external_transaction_id="TX-CAMPAIGN-01",
        order_value=Decimal("2499.00"),
        commission_amount=Decimal("125.00"),
        status=CommissionRecord.Status.APPROVED,
        reported_clicks=None,
    )

    mock_tg = MagicMock()
    mock_tg.status_code = 200
    with patch("apps.analytics.services.requests.post", return_value=mock_tg) as mock_tg_post:
        rep1 = send_daily_campaign_report(workspace_a, report_date_ist=today_ist, force=False)
        rep2 = send_daily_campaign_report(workspace_a, report_date_ist=today_ist, force=False)

    assert rep1["already_sent"] is False
    assert rep1["delivered_telegram"] is True
    assert rep2["already_sent"] is True
    assert mock_tg_post.call_count == 1
    assert ReportRun.objects.filter(workspace=workspace_a, report_type="daily_summary").count() == 1

    summary = rep1["summary"]
    assert summary["live_published_count"] == 1
    assert summary["outbound_clicks_local"] == 1
    assert summary["reported_clicks_merchant"] == "Unavailable"
    assert summary["confirmed_commissions_inr"] == "125.00"
    assert summary["live_permalinks"][0]["published_url"] == "https://www.instagram.com/p/C_CAMPAIGN_TEST/"

    # Endpoint workspace isolation + campaign summary + slots reset
    status_ok = _make_client(user_a).get(f"/api/v1/automation/campaign/?workspace={workspace_a.id}")
    assert status_ok.status_code == 200
    assert len(status_ok.data["slots"]) == 8
    assert len(status_ok.data["publishing_history"]) == 1

    status_forbidden = _make_client(user_b).get(f"/api/v1/automation/campaign/?workspace={workspace_a.id}")
    assert status_forbidden.status_code == 404

    with patch("apps.automation.campaign.generate_marketing_content", side_effect=_fake_generate_marketing), patch(
        "apps.analytics.services.requests.post", return_value=mock_tg
    ):
        prep_resp = _make_client(user_a).post(
            "/api/v1/automation/campaign/prepare/",
            {"workspace": str(workspace_a.id), "target_date_ist": "tomorrow"},
            format="json",
        )
    assert prep_resp.status_code == 200
    assert prep_resp.data["preparation"]["planned_count"] == 1
    assert AuditLog.objects.filter(workspace=workspace_a, action="automation.campaign.prepared").exists()
