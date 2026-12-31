"""Comprehensive regression tests for AffiliatePilot AI Full Autopilot V6 — Affiliate Link Only Workflow."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
import json
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, BrandKit, User, Workspace, WorkspaceMember
from apps.analytics.models import Notification, NotificationChannel
from apps.automation.autopilot_v6 import (
    ACTION_V6_LIVE_AUTHORIZED,
    ACTION_V6_PRODUCT_AUTO_SKIPPED,
    ACTION_V6_PRODUCT_AUTO_VALIDATED,
    ACTION_V6_QUALITY_GATE_FAILED,
    ACTION_V6_QUALITY_GATE_PASSED,
    LIVE_AUTH_CONFIRM_PHRASE,
    acquire_authorized_product_media_v6,
    authorize_autopilot_live_v6,
    check_autopilot_live_publish_gate,
    evaluate_content_quality_gate_v6,
    get_autopilot_v6_status,
    run_autopilot_v6_for_product,
    save_autopilot_v6_config,
)
from apps.automation.campaign import (
    build_daily_report_payload,
    send_daily_campaign_report,
)
from apps.automation.models import AutomationJob, PublishedPost, ScheduledPost
from apps.automation.publisher import execute_publish_post_job
from apps.automation.queue import enqueue_job, seed_default_schedule
from apps.commerce.connectors.amazon_creators import normalize_creators_item
from apps.commerce.intake_v4 import handle_telegram_v4_command
from apps.commerce.models import (
    AffiliateAccount,
    AffiliateLink,
    AffiliateNetwork,
    Product,
    ProductMedia,
)
from apps.content.models import ContentDraft, MediaAsset, VideoProject
from apps.content.services.gemini_service import (
    generate_deterministic_marketing_content,
    generate_marketing_content,
)
from apps.publishing.models import SocialAccountConnection

IST = ZoneInfo("Asia/Kolkata")
pytestmark = pytest.mark.django_db


@pytest.fixture
def autopilot_ctx():
    owner = User.objects.create_user(email="owner-v6@example.com", password="pw")
    admin = User.objects.create_user(email="admin-v6@example.com", password="pw")
    editor = User.objects.create_user(email="editor-v6@example.com", password="pw")
    viewer = User.objects.create_user(email="viewer-v6@example.com", password="pw")
    outsider = User.objects.create_user(email="outsider-v6@example.com", password="pw")

    ws = Workspace.objects.create(
        name="Autopilot V6 WS",
        slug="autopilot-v6-ws",
        owner=owner,
        automation_enabled=True,
        global_pause=False,
        preview_mode=False,
        max_images_per_day=6,
        max_reels_per_day=2,
    )
    other_ws = Workspace.objects.create(
        name="Other V6 WS",
        slug="other-v6-ws",
        owner=outsider,
        automation_enabled=True,
        global_pause=False,
    )
    WorkspaceMember.objects.create(workspace=ws, user=owner, role=WorkspaceMember.Role.OWNER, is_active=True)
    WorkspaceMember.objects.create(workspace=ws, user=admin, role=WorkspaceMember.Role.ADMIN, is_active=True)
    WorkspaceMember.objects.create(workspace=ws, user=editor, role=WorkspaceMember.Role.EDITOR, is_active=True)
    WorkspaceMember.objects.create(workspace=ws, user=viewer, role=WorkspaceMember.Role.VIEWER, is_active=True)
    WorkspaceMember.objects.create(workspace=other_ws, user=outsider, role=WorkspaceMember.Role.OWNER, is_active=True)

    net, _ = AffiliateNetwork.objects.get_or_create(
        slug="amazon",
        defaults={"name": "Amazon India", "supports_api": True},
    )
    if not net.supports_api:
        net.supports_api = True
        net.save(update_fields=["supports_api"])

    account = AffiliateAccount.objects.create(
        workspace=ws,
        network=net,
        account_label="Amazon India Creators API",
        partner_tag="ownerreal-21",
        status=AffiliateAccount.Status.CONNECTED,
    )
    account.set_credentials(
        json.dumps(
            {
                "credential_id": "creators-client-id",
                "credential_secret": "creators-client-secret",
                "partner_tag": "ownerreal-21",
                "marketplace": "www.amazon.in",
            }
        )
    )
    account.save(update_fields=["encrypted_credentials"])

    NotificationChannel.objects.create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="987654321",
        is_enabled=True,
        daily_report_time_ist="22:00",
    )
    ig_conn = SocialAccountConnection.objects.create(
        workspace=ws,
        provider=SocialAccountConnection.Provider.INSTAGRAM,
        external_account_id="ig_17841400001",
        account_name="@affiliatepilot_in",
        status=SocialAccountConnection.Status.CONNECTED,
        can_publish=True,
        is_selected=True,
    )
    ig_conn.set_access_token("ig-test-access-token")
    ig_conn.save(update_fields=["encrypted_access_token"])
    seed_default_schedule(ws)
    return {
        "owner": owner,
        "admin": admin,
        "editor": editor,
        "viewer": viewer,
        "outsider": outsider,
        "ws": ws,
        "other_ws": other_ws,
        "net": net,
        "account": account,
    }


def _create_verified_product(
    ws: Workspace,
    net: AffiliateNetwork,
    *,
    asin: str = "B09G9BL5CP",
    allow_cutout: bool = True,
) -> Product:
    product = Product.objects.create(
        workspace=ws,
        network=net,
        source_url=f"https://www.amazon.in/dp/{asin}",
        affiliate_url=f"https://www.amazon.in/dp/{asin}?tag=ownerreal-21",
        external_sku=asin,
        title="Sony WH-1000XM5 Wireless Noise Cancelling Headphones",
        merchant="Sony",
        category=Product.Category.ELECTRONICS,
        description="Active noise cancellation, 30-hour battery life, multipoint Bluetooth 5.2.",
        current_price=Decimal("24990.00"),
        currency="INR",
        status=Product.Status.DRAFT,
        availability=Product.Availability.IN_STOCK,
    )
    AffiliateLink.objects.create(
        workspace=ws,
        network=net,
        product=product,
        destination_url=f"https://www.amazon.in/dp/{asin}?tag=ownerreal-21",
        short_code=f"go{asin[:6].lower()}",
        preserves_tracking_params=True,
        is_active=True,
    )
    ProductMedia.objects.create(
        product=product,
        image_url="https://res.cloudinary.com/demo/image/upload/v1/sony_xm5.png",
        rights_status=ProductMedia.RightsStatus.AUTHORIZED,
        rights_source="merchant_api",
        allow_modification=allow_cutout,
        is_primary=True,
    )
    AuditLog.objects.create(
        workspace=ws,
        action="product.intake_v4.metadata",
        resource_type="Product",
        resource_id=str(product.id),
        summary="Verified test metadata",
        metadata={
            "brand": "Sony",
            "model": "WH-1000XM5",
            "specifications": product.description,
            "asin": asin,
            "identity_verified": True,
        },
    )
    return product


def test_autopilot_v6_full_end_to_end_telegram_link_to_renders_and_schedule(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    creators_item = normalize_creators_item(
        {
            "asin": "B09G9BL5CP",
            "detailPageURL": "https://www.amazon.in/dp/B09G9BL5CP",
            "itemInfo": {
                "title": {"displayValue": "Sony WH-1000XM5 Wireless Noise Cancelling Headphones"},
                "byLineInfo": {"brand": {"displayValue": "Sony"}},
                "features": {
                    "displayValues": [
                        "Industry-leading noise cancellation with 8 microphones",
                        "Up to 30 hours battery life with quick charging",
                    ]
                },
            },
            "images": {
                "primary": {
                    "large": {"url": "https://res.cloudinary.com/demo/image/upload/v1/creators_xm5.png"}
                }
            },
            "offersV2": {
                "listings": [
                    {
                        "price": {"money": {"amount": "24990.00", "currency": "INR"}},
                        "availability": {"type": "NOW"},
                    }
                ]
            },
        },
        default_category=Product.Category.ELECTRONICS,
    )
    assert creators_item is not None

    url = "https://www.amazon.in/dp/B09G9BL5CP?tag=myexacttag-21&ref_=as_li_ss_tl"

    fixed_morning_ist = timezone.now().astimezone(IST).replace(
        hour=9, minute=0, second=0, microsecond=0
    )

    with patch(
        "apps.automation.autopilot_v6._ist_now",
        return_value=fixed_morning_ist,
    ), patch(
        "apps.automation.autopilot_v6.AmazonCreatorsApiClient.get_items_by_asin",
        return_value=[creators_item],
    ), patch(
        "apps.automation.autopilot_v6.send_workspace_telegram_message",
        return_value=True,
    ), patch(
        "apps.automation.autopilot_v6.generate_marketing_content",
        side_effect=lambda product, language="en", allow_deterministic_fallback=False: (
            generate_deterministic_marketing_content(product, language=language)
        ),
    ):
        res = handle_telegram_v4_command(
            "987654321",
            f"/addproduct {url}",
            actor_user=owner,
            resolve_dns=False,
        )

    assert res["ok"] is True, res
    assert "autopilot_v6" in res, res
    v6 = res["autopilot_v6"]
    assert v6["ok"] is True, v6
    assert v6["skipped"] is False
    assert "product_auto_validated" in v6["stages_completed"]
    assert "renders_queued" in v6["stages_completed"]
    assert {s["content_kind"] for s in v6["scheduled_posts"]} == {"image", "reel"}

    product = Product.objects.get(id=res["product_id"])
    assert product.status == Product.Status.APPROVED
    assert product.availability == Product.Availability.IN_STOCK

    # Must record honest automated AuditLog (actor=None, never human approval)
    auto_log = AuditLog.objects.filter(
        workspace=ws,
        action=ACTION_V6_PRODUCT_AUTO_VALIDATED,
        resource_id=str(product.id),
    ).first()
    assert auto_log is not None
    assert auto_log.actor is None
    assert auto_log.metadata["automated_decision"] is True

    # Storefront enabled and exact tag preserved without fabrication
    brand = BrandKit.objects.get(workspace=ws)
    assert brand.storefront_enabled is True
    link = AffiliateLink.objects.filter(workspace=ws, product=product, is_active=True).first()
    assert link is not None
    assert "myexacttag-21" in link.destination_url

    # Must queue Image & Music-Only Reel renders using deterministic fallback copy
    drafts = ContentDraft.objects.filter(workspace=ws, product=product)
    assert drafts.count() == 2
    assert any("deterministic" in (d.model_used or "") for d in drafts)

    reel_jobs = AutomationJob.objects.filter(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_VIDEO,
        payload__product_id=str(product.id),
    )
    img_jobs = AutomationJob.objects.filter(
        workspace=ws,
        job_type=AutomationJob.JobType.RENDER_IMAGE,
        payload__product_id=str(product.id),
    )
    assert img_jobs.exists() and reel_jobs.exists()
    assert img_jobs.count() == 1
    assert reel_jobs.count() == 1
    for rj in reel_jobs:
        assert rj.payload["music_only"] is True
        assert rj.payload["tts_skipped"] is True
        assert rj.payload["duration_target_seconds"] == 20
        vp = VideoProject.objects.filter(
            id=rj.payload.get("project_id"),
            workspace=ws,
            product=product,
        ).first()
        assert vp is not None
        assert vp.render_status == VideoProject.RenderStatus.PENDING
        assert vp.duration_target_seconds == 20
        assert vp.narration_script == ""


def test_autopilot_v6_missing_media_auto_skips_and_alerts_telegram(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    net = autopilot_ctx["net"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    # Product with unknown ASIN (no Creators API response & no authorized ProductMedia)
    product = Product.objects.create(
        workspace=ws,
        network=net,
        source_url="https://www.amazon.in/dp/B0ZZUNKNOWN",
        affiliate_url="https://www.amazon.in/dp/B0ZZUNKNOWN?tag=ownerreal-21",
        external_sku="B0ZZUNKNOWN",
        title="Unverified Gadget X",
        merchant="BrandX",
        category=Product.Category.ELECTRONICS,
        description="",
        status=Product.Status.DRAFT,
    )

    with patch(
        "apps.automation.autopilot_v6.AmazonCreatorsApiClient.get_items_by_asin",
        return_value=[],
    ), patch("apps.automation.autopilot_v6.send_workspace_telegram_message", return_value=True) as mock_tg:
        res = run_autopilot_v6_for_product(ws, product, notify_telegram=True)

    assert res["skipped"] is True
    assert mock_tg.called
    assert AuditLog.objects.filter(
        workspace=ws,
        action=ACTION_V6_PRODUCT_AUTO_SKIPPED,
        resource_id=str(product.id),
    ).exists()
    assert Notification.objects.filter(
        workspace=ws,
        event_type="autopilot_v6.product_skipped",
    ).exists()


def test_cutout_strictly_respects_allow_modification_flag(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    net = autopilot_ctx["net"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    product = _create_verified_product(ws, net, asin="B08CUTOUTNO", allow_cutout=False)
    media_res = acquire_authorized_product_media_v6(ws, product)
    assert media_res["ok"] is True
    assert media_res["allow_cutout"] is False
    assert media_res["allow_modification"] is False


def test_deterministic_fallback_preserves_strict_free_mode_default_behavior(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    net = autopilot_ctx["net"]
    product = _create_verified_product(ws, net)

    # Default call without allow_deterministic_fallback must still raise RuntimeError when unconfigured
    with override_settings(GEMINI_API_KEY=""), pytest.raises(RuntimeError):
        generate_marketing_content(product, language="en")

    # V6 explicit opt-in uses factual template fallback with zero fabricated claims
    with override_settings(GEMINI_API_KEY=""):
        fallback = generate_marketing_content(product, language="en", allow_deterministic_fallback=True)
    assert fallback["model_used"] == "deterministic-factual-template"
    assert "Sony WH-1000XM5" in fallback["short_caption"]
    assert "Check price on Amazon" in fallback["short_caption"]

    ta_fallback = generate_deterministic_marketing_content(product, language="ta")
    assert ta_fallback["model_used"] == "deterministic-factual-template"
    assert ta_fallback["script_validation_passed"] is True


def test_content_quality_gate_and_live_authorization_safeguards(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    net = autopilot_ctx["net"]
    product = _create_verified_product(ws, net)
    product.status = Product.Status.APPROVED
    product.verified_at = timezone.now()
    product.save(update_fields=["status", "verified_at"])
    slot = ws.publishing_slots.filter(content_kind="image").first()

    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    # Without explicit owner live authorization, live gate MUST stay blocked
    live_ok, blockers = check_autopilot_live_publish_gate(ws)
    assert live_ok is False
    assert any("authorization" in b.lower() for b in blockers)

    # Wrong or blank phrase must reject
    with pytest.raises(ValueError):
        authorize_autopilot_live_v6(ws, actor=owner, confirm=True, confirmation_phrase="wrong")
    with pytest.raises(ValueError):
        authorize_autopilot_live_v6(ws, actor=owner, confirm=True, confirmation_phrase="")

    # Correct phrase records owner live authorization AuditLog
    authorize_autopilot_live_v6(ws, actor=owner, confirm=True, confirmation_phrase=LIVE_AUTH_CONFIRM_PHRASE)
    assert AuditLog.objects.filter(workspace=ws, action=ACTION_V6_LIVE_AUTHORIZED).exists()

    with override_settings(
        DRY_RUN=False,
        ALLOW_LIVE_PUBLISHING=True,
        ENABLE_SCHEDULED_LIVE_PUBLISHING=True,
        AUTOMATION_ENABLED=True,
    ):
        live_ok_after, blockers_after = check_autopilot_live_publish_gate(ws)
        assert live_ok_after is True, blockers_after
        assert blockers_after == []

    # Quality Gate rejects fallback text-only asset
    draft = ContentDraft.objects.create(
        workspace=ws,
        product=product,
        language="en",
        short_caption="Sony WH-1000XM5 verified headphones. Paid Amazon affiliate link.",
        affiliate_disclosure="As an Amazon Associate we earn from qualifying purchases.",
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"tracked_storefront_url": "https://example.com/go"},
    )
    fallback_asset = MediaAsset.objects.create(
        workspace=ws,
        product=product,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/fallback.png",
        width=1080,
        height=1080,
        used_text_only_fallback=True,
        codec_info={"fallback_text_only": True},
    )
    future_slot = timezone.now() + timedelta(hours=2)
    post = ScheduledPost.objects.create(
        workspace=ws,
        product=product,
        draft=draft,
        media_asset=fallback_asset,
        slot=slot,
        channel="instagram",
        content_kind="image",
        scheduled_for=future_slot,
        prepare_after=future_slot - timedelta(minutes=30),
        status=ScheduledPost.Status.PLANNED,
        is_dry_run=False,
        idempotency_key=f"campaign:{ws.id}:2026-12-31:{slot.id}",
    )

    bad_gate = evaluate_content_quality_gate_v6(post)
    assert bad_gate["passed"] is False
    assert any("text-only" in e.lower() or "product image" in e.lower() for e in bad_gate["errors"])

    # Replace with real product image render -> passes gate
    good_asset = MediaAsset.objects.create(
        workspace=ws,
        product=product,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/good_render.png",
        width=1080,
        height=1080,
        used_text_only_fallback=False,
        codec_info={"fallback_text_only": False, "template": "cinematic_tech"},
    )
    post.media_asset = good_asset
    post.save(update_fields=["media_asset"])
    good_gate = evaluate_content_quality_gate_v6(post)
    assert good_gate["passed"] is True


def test_existing_dry_run_post_never_converts_to_live_even_when_v6_live_authorized(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    net = autopilot_ctx["net"]
    product = _create_verified_product(ws, net)
    product.status = Product.Status.APPROVED
    product.verified_at = timezone.now()
    product.save(update_fields=["status", "verified_at"])
    slot = ws.publishing_slots.filter(content_kind="image").first()

    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)
    authorize_autopilot_live_v6(ws, actor=owner, confirm=True, confirmation_phrase=LIVE_AUTH_CONFIRM_PHRASE)

    draft = ContentDraft.objects.create(
        workspace=ws,
        product=product,
        language="en",
        short_caption="Sony WH-1000XM5 verified.",
        affiliate_disclosure="As an Amazon Associate we earn from qualifying purchases.",
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"automated_quality_gate_passed": True},
    )
    asset = MediaAsset.objects.create(
        workspace=ws,
        product=product,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/dry_render.png",
        width=1080,
        height=1080,
        used_text_only_fallback=False,
        codec_info={"fallback_text_only": False},
    )
    post = ScheduledPost.objects.create(
        workspace=ws,
        product=product,
        draft=draft,
        media_asset=asset,
        slot=slot,
        channel="instagram",
        content_kind="image",
        scheduled_for=timezone.now(),
        prepare_after=timezone.now(),
        status=ScheduledPost.Status.READY,
        is_dry_run=True,  # Explicitly DRY_RUN
        idempotency_key=f"campaign:{ws.id}:2026-12-30:{slot.id}",
    )
    job, _ = enqueue_job(
        ws,
        AutomationJob.JobType.PUBLISH_POST,
        idempotency_key=f"pub-dry-immutable:{post.id}",
        payload={"scheduled_post_id": str(post.id), "daily_campaign": True},
    )
    with override_settings(
        DRY_RUN=False,
        ALLOW_LIVE_PUBLISHING=True,
        ENABLE_SCHEDULED_LIVE_PUBLISHING=True,
        AUTOMATION_ENABLED=True,
    ), patch("apps.automation.publisher.send_workspace_telegram_message", return_value=True), patch(
        "apps.automation.publisher._publish_to_meta"
    ) as mock_meta:
        res = execute_publish_post_job(job, worker_id="test-worker")

    assert res.get("ok") is True, res
    assert res["dry_run"] is True
    assert res["simulated"] is True
    assert not mock_meta.called
    assert PublishedPost.objects.filter(scheduled_post=post, is_dry_run=False).count() == 0


def test_emergency_pause_blocks_live_publishing_under_autopilot_v6(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)
    authorize_autopilot_live_v6(ws, actor=owner, confirm=True, confirmation_phrase=LIVE_AUTH_CONFIRM_PHRASE)

    ws.global_pause = True
    ws.save(update_fields=["global_pause"])

    with override_settings(
        DRY_RUN=False, ALLOW_LIVE_PUBLISHING=True, ENABLE_SCHEDULED_LIVE_PUBLISHING=True
    ):
        allowed, blockers = check_autopilot_live_publish_gate(ws)
    assert allowed is False
    assert any("global_pause" in b.lower() or "paused" in b.lower() for b in blockers)


def test_rbac_and_cross_workspace_isolation_on_autopilot_v6_endpoints(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    admin = autopilot_ctx["admin"]
    viewer = autopilot_ctx["viewer"]
    outsider = autopilot_ctx["outsider"]

    client = APIClient()

    # Cross-workspace outsider -> 404
    client.force_authenticate(user=outsider)
    r_outsider = client.get(f"/api/v1/automation/autopilot-v6/?workspace={ws.id}")
    assert r_outsider.status_code == 404

    # Viewer can GET status but cannot configure
    client.force_authenticate(user=viewer)
    r_viewer_get = client.get(f"/api/v1/automation/autopilot-v6/?workspace={ws.id}")
    assert r_viewer_get.status_code == 200
    r_viewer_post = client.post(
        "/api/v1/automation/autopilot-v6/configure/",
        {"workspace": str(ws.id), "enabled": True},
        format="json",
    )
    assert r_viewer_post.status_code == 403

    # Admin cannot authorize live publishing or switch to autopilot_live (owner-only)
    client.force_authenticate(user=admin)
    r_admin_live = client.post(
        "/api/v1/automation/autopilot-v6/authorize-live/",
        {
            "workspace": str(ws.id),
            "confirm": True,
            "confirmation_phrase": LIVE_AUTH_CONFIRM_PHRASE,
        },
        format="json",
    )
    assert r_admin_live.status_code == 403

    r_admin_mode = client.post(
        "/api/v1/automation/autopilot-v6/configure/",
        {"workspace": str(ws.id), "enabled": True, "execution_mode": "autopilot_live"},
        format="json",
    )
    assert r_admin_mode.status_code == 403

    # Owner validation: missing confirm or wrong phrase -> 400
    client.force_authenticate(user=owner)
    r_owner_no_confirm = client.post(
        "/api/v1/automation/autopilot-v6/authorize-live/",
        {
            "workspace": str(ws.id),
            "confirm": False,
            "confirmation_phrase": LIVE_AUTH_CONFIRM_PHRASE,
        },
        format="json",
    )
    assert r_owner_no_confirm.status_code == 400

    r_owner_bad_phrase = client.post(
        "/api/v1/automation/autopilot-v6/authorize-live/",
        {
            "workspace": str(ws.id),
            "confirm": True,
            "confirmation_phrase": "",
        },
        format="json",
    )
    assert r_owner_bad_phrase.status_code == 400

    # Owner succeeds with exact confirmation phrase
    r_owner_auth = client.post(
        "/api/v1/automation/autopilot-v6/authorize-live/",
        {
            "workspace": str(ws.id),
            "confirm": True,
            "confirmation_phrase": LIVE_AUTH_CONFIRM_PHRASE,
        },
        format="json",
    )
    assert r_owner_auth.status_code == 200, r_owner_auth.data
    assert r_owner_auth.data["config"]["live_authorized"]["authorized"] is True


def test_worker_tick_records_scheduler_heartbeat_and_daily_report_includes_v6_metrics(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    client = APIClient()
    with override_settings(WORKER_SERVICE_TOKEN="worker-secret-test"):
        r_unauth = client.post(
            "/api/v1/automation/worker/tick/",
            {"worker_id": "cf-cron-test", "dispatch_render_jobs": False, "execute_publishing_jobs": False},
            format="json",
            HTTP_X_WORKER_TOKEN="wrong-token",
        )
        assert r_unauth.status_code == 401

        with patch("apps.commerce.discovery_v2.run_product_research_v2", return_value={"skipped": True}):
            r_tick = client.post(
                "/api/v1/automation/worker/tick/",
                {"worker_id": "cf-cron-test", "dispatch_render_jobs": False, "execute_publishing_jobs": False},
                format="json",
                HTTP_X_WORKER_TOKEN="worker-secret-test",
            )
    assert r_tick.status_code == 200, r_tick.data
    assert "scheduler_heartbeat" in r_tick.data
    assert r_tick.data["scheduler_heartbeat"]["worker_id"] == "cf-cron-test"

    status_data = get_autopilot_v6_status(ws)
    assert status_data["scheduler"]["heartbeat"]["healthy"] is True

    # Verify 22:00 IST daily report payload + Telegram text includes V6 metrics
    report_payload = build_daily_report_payload(ws, timezone.now().astimezone(IST).date())
    assert "autopilot_v6" in report_payload
    assert "research_recommendations_batches_today" in report_payload["autopilot_v6"]
    assert "affiliate_links_received_today" in report_payload["autopilot_v6"]
    assert "free_tier_usage" in report_payload["autopilot_v6"]

    with patch("apps.automation.campaign.send_workspace_telegram_message", return_value=True) as mock_tg:
        send_res = send_daily_campaign_report(ws, report_date_ist=timezone.now().astimezone(IST).date(), force=True)
    assert send_res["delivered_telegram"] is True
    sent_text = mock_tg.call_args[0][1]
    assert "Research recs sent:" in sent_text
    assert "Free-tier quota usage:" in sent_text
