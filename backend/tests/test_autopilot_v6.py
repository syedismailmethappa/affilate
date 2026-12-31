"""Comprehensive regression tests for AffiliatePilot AI Full Autopilot V6 — Affiliate Link Only Workflow."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
import hashlib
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
    ACTION_V6_RECOVERY_EXECUTED,
    LIVE_AUTH_CONFIRM_PHRASE,
    OUTCOME_AUTOMATICALLY_SCHEDULED,
    OUTCOME_DAILY_QUOTA_REACHED,
    OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE,
    OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY,
    OUTCOME_QUALITY_VALIDATION_BLOCKED,
    OUTCOME_RECOVERY_FAILED,
    SCHEDULING_OUTCOME_LABELS,
    acquire_authorized_product_media_v6,
    authorize_autopilot_live_v6,
    check_autopilot_live_publish_gate,
    diagnose_unscheduled_completed_creatives_v6,
    evaluate_content_quality_gate_v6,
    get_autopilot_v6_status,
    recover_and_schedule_autopilot_v6_creatives,
    run_autopilot_v6_for_product,
    save_autopilot_v6_config,
)
from apps.automation.campaign import (
    build_daily_report_payload,
    prepare_daily_campaign,
    run_due_daily_automation_ticks,
    send_daily_campaign_report,
)
from apps.automation.models import AutomationJob, PublishedPost, ScheduledPost
from apps.automation.publisher import execute_prepare_publishing_job, execute_publish_post_job
from apps.automation.queue import claim_job_by_id, complete_job, enqueue_job, seed_default_schedule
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
from apps.content.serializers import ContentDraftSerializer
from apps.content.services.gemini_service import (
    generate_deterministic_marketing_content,
    generate_marketing_content,
)
from apps.media_pipeline.worker import _attach_rendered_asset_to_draft_and_post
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
    short_digest = hashlib.sha256(f"{ws.id}:{asin}".encode("utf-8")).hexdigest()[:12]
    AffiliateLink.objects.create(
        workspace=ws,
        network=net,
        product=product,
        destination_url=f"https://www.amazon.in/dp/{asin}?tag=ownerreal-21",
        short_code=f"go{short_digest}",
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

    product = _create_verified_product(ws, net, asin="B08CUTOUT0", allow_cutout=False)
    media_res = acquire_authorized_product_media_v6(ws, product)
    assert media_res["ok"] is True
    assert media_res["allow_cutout"] is False
    assert media_res["allow_modification"] is False


def test_deterministic_fallback_preserves_strict_free_mode_default_behavior(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    net = autopilot_ctx["net"]
    product = _create_verified_product(ws, net, asin="B09FREE001")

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
    product = _create_verified_product(ws, net, asin="B09GATE001")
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
    product = _create_verified_product(ws, net, asin="B09DRYRUN1")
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


def test_post_render_quality_gate_and_auto_schedule_for_unscheduled_reel_and_image(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    net = autopilot_ctx["net"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    product = _create_verified_product(ws, net, asin="B09UNSCHD1")
    product.status = Product.Status.APPROVED
    product.verified_at = timezone.now()
    product.save(update_fields=["status", "verified_at"])

    reel_draft = ContentDraft.objects.create(
        workspace=ws,
        product=product,
        language="en",
        short_caption="Sony WH-1000XM5 music-only Reel showcase. Verified Amazon affiliate link.",
        affiliate_disclosure="As an Amazon Associate we earn from qualifying purchases.",
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={
            "autopilot_v6": True,
            "approval_basis": "autopilot_v6_policy",
            "automated_quality_gate_passed": False,
            "tracked_storefront_url": "https://example.com/go/xm5",
            "music_only": True,
        },
    )
    img_draft = ContentDraft.objects.create(
        workspace=ws,
        product=product,
        language="ta",
        short_caption="Sony WH-1000XM5 தமிழ் விவரம். Amazon affiliate link.",
        affiliate_disclosure=ws.affiliate_disclosure_ta,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={
            "autopilot_v6": True,
            "approval_basis": "autopilot_v6_policy",
            "automated_quality_gate_passed": False,
            "tracked_storefront_url": "https://example.com/go/xm5",
        },
    )

    reel_asset = MediaAsset.objects.create(
        workspace=ws,
        product=product,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/reel_unsched.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1", "template": "cinematic_tech"},
    )
    vp = VideoProject.objects.create(
        workspace=ws,
        product=product,
        draft=reel_draft,
        video_asset=reel_asset,
        language="en",
        narration_script="",
        duration_target_seconds=20,
        render_status=VideoProject.RenderStatus.COMPLETED,
    )
    reel_job, _ = enqueue_job(
        ws,
        AutomationJob.JobType.RENDER_VIDEO,
        idempotency_key="render_video:unsched:1",
        payload={
            "product_id": str(product.id),
            "project_id": str(vp.id),
            "draft_id": str(reel_draft.id),
            "scheduled_post_id": None,
        },
    )

    # 1. Worker completes Reel with scheduled_post_id=None on a clean morning IST clock
    morning_ist = timezone.now().astimezone(IST).replace(hour=6, minute=0, second=0, microsecond=0)
    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist):
        res = _attach_rendered_asset_to_draft_and_post(
            reel_asset,
            workspace=ws,
            draft_id=str(reel_draft.id),
            scheduled_post_id=None,
            job=reel_job,
        )

    assert res and res["ok"] is True
    assert res["quality_gate"]["passed"] is True
    assert res["scheduled"] is True
    assert res["created_post"] is True

    reel_draft.refresh_from_db()
    reel_job.refresh_from_db()
    assert reel_draft.approval_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW
    assert reel_draft.approved_by is None
    assert reel_draft.advantages_limitations["automated_quality_gate_passed"] is True
    assert reel_draft.advantages_limitations["review_state"] == "auto_validated"
    assert reel_draft.advantages_limitations["media_asset_id"] == str(reel_asset.id)
    assert reel_job.payload["scheduled_post_id"] == res["scheduled_post_id"]

    reel_post = ScheduledPost.objects.get(id=res["scheduled_post_id"])
    assert reel_post.media_asset_id == reel_asset.id
    assert reel_post.content_kind == "reel"
    assert reel_post.is_dry_run is True
    assert AutomationJob.objects.filter(
        workspace=ws,
        job_type=AutomationJob.JobType.PREPARE_PUBLISHING,
        payload__scheduled_post_id=str(reel_post.id),
    ).exists()

    # Serializer & /drafts/?approval_status=auto_validated API expose Auto-Validated cleanly
    serialized = ContentDraftSerializer(reel_draft).data
    assert serialized["review_metadata"]["is_auto_validated"] is True
    assert serialized["review_metadata"]["display_status"] == "Auto-Validated"
    client = APIClient()
    client.force_authenticate(user=owner)
    r_list = client.get(f"/api/v1/content/drafts/?workspace={ws.id}&approval_status=auto_validated")
    assert r_list.status_code == 200
    rows = r_list.data.get("results", r_list.data)
    assert any(row["id"] == str(reel_draft.id) for row in rows)

    # 2. Remote complete_job() callback for Image with scheduled_post_id=None also validates & schedules
    img_asset = MediaAsset.objects.create(
        workspace=ws,
        product=product,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/img_unsched.png",
        width=1080,
        height=1080,
        used_text_only_fallback=False,
        codec_info={"fallback_text_only": False, "template": "minimal_showcase"},
    )
    img_job, _ = enqueue_job(
        ws,
        AutomationJob.JobType.RENDER_IMAGE,
        idempotency_key="render_image:unsched:1",
        payload={
            "product_id": str(product.id),
            "draft_id": str(img_draft.id),
            "scheduled_post_id": None,
        },
    )
    claimed = claim_job_by_id(str(img_job.id), worker_id="remote-gh-worker")
    assert claimed is not None
    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist):
        completed_img_job = complete_job(
            str(img_job.id),
            "remote-gh-worker",
            {"media_asset_id": str(img_asset.id)},
        )

    assert completed_img_job is not None
    assert completed_img_job.payload.get("scheduled_post_id")
    img_draft.refresh_from_db()
    assert img_draft.advantages_limitations["automated_quality_gate_passed"] is True
    img_post = ScheduledPost.objects.get(id=completed_img_job.payload["scheduled_post_id"])
    assert img_post.media_asset_id == img_asset.id
    assert img_post.content_kind == "image"


def test_quota_full_today_defers_completed_reel_to_next_day_and_recovers_on_tick(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    net = autopilot_ctx["net"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    morning_ist = timezone.now().astimezone(IST).replace(hour=6, minute=0, second=0, microsecond=0)
    today_ist = morning_ist.date()
    reel_slots = list(ws.publishing_slots.filter(content_kind="reel", is_active=True).order_by("time_ist"))
    assert len(reel_slots) >= 2

    # Fill today's max_reels_per_day (2) with 2 other products
    for idx in range(2):
        other = _create_verified_product(ws, net, asin=f"B09QUOTA0{idx}")
        slot = reel_slots[idx]
        dt = datetime.combine(today_ist, slot.time_ist, tzinfo=IST)
        ScheduledPost.objects.create(
            workspace=ws,
            product=other,
            slot=slot,
            channel="instagram",
            content_kind="reel",
            scheduled_for=dt,
            prepare_after=dt - timedelta(minutes=30),
            status=ScheduledPost.Status.PLANNED,
            is_dry_run=True,
            idempotency_key=f"campaign:{ws.id}:{today_ist.isoformat()}:{slot.id}",
        )

    target_prod = _create_verified_product(ws, net, asin="B09DEFER99")
    target_prod.status = Product.Status.APPROVED
    target_prod.verified_at = timezone.now()
    target_prod.save(update_fields=["status", "verified_at"])
    draft = ContentDraft.objects.create(
        workspace=ws,
        product=target_prod,
        language="en",
        short_caption="Deferred Reel caption with Amazon affiliate link.",
        affiliate_disclosure=ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True, "approval_basis": "autopilot_v6_policy"},
    )
    reel_asset = MediaAsset.objects.create(
        workspace=ws,
        product=target_prod,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/reel_deferred.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )
    deferred_job, _ = enqueue_job(
        ws,
        AutomationJob.JobType.RENDER_VIDEO,
        idempotency_key="render_video:deferred:1",
        payload={
            "product_id": str(target_prod.id),
            "draft_id": str(draft.id),
            "scheduled_post_id": None,
        },
    )
    deferred_job.status = AutomationJob.Status.COMPLETED
    deferred_job.payload = {
        **(deferred_job.payload or {}),
        "media_asset_id": str(reel_asset.id),
        "scheduled_post_id": None,
    }
    deferred_job.save(update_fields=["status", "payload", "updated_at"])

    # A. Today is full -> automatically schedules onto tomorrow / next eligible day
    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist):
        res_tomorrow = _attach_rendered_asset_to_draft_and_post(
            reel_asset,
            workspace=ws,
            draft_id=str(draft.id),
            scheduled_post_id=None,
            job=deferred_job,
        )
    assert res_tomorrow["ok"] is True
    assert res_tomorrow["scheduled"] is True
    post_tomorrow = ScheduledPost.objects.get(id=res_tomorrow["scheduled_post_id"])
    assert post_tomorrow.scheduled_for.astimezone(IST).date() > today_ist
    post_tomorrow.delete()
    deferred_job.payload = {
        **(deferred_job.payload or {}),
        "scheduled_post_id": None,
    }
    deferred_job.save(update_fields=["payload", "updated_at"])

    # B. Temporarily paused during render -> preserves asset + quality gate & marks deferred;
    #    once unpaused, scheduler tick recovers it without duplicate VideoProject or RENDER_VIDEO jobs
    ws.global_pause = True
    ws.save(update_fields=["global_pause"])
    draft.advantages_limitations = {"autopilot_v6": True, "approval_basis": "autopilot_v6_policy"}
    draft.save(update_fields=["advantages_limitations"])

    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist):
        res_paused = _attach_rendered_asset_to_draft_and_post(
            reel_asset,
            workspace=ws,
            draft_id=str(draft.id),
            scheduled_post_id=None,
            job=deferred_job,
        )
    assert res_paused["quality_gate"]["passed"] is True
    assert res_paused["deferred"] is True
    draft.refresh_from_db()
    assert draft.advantages_limitations["automated_quality_gate_passed"] is True
    assert draft.advantages_limitations["auto_schedule_deferred"] is True

    ws.global_pause = False
    ws.save(update_fields=["global_pause"])
    vp_count_before = VideoProject.objects.filter(workspace=ws, product=target_prod).count()
    render_jobs_before = AutomationJob.objects.filter(
        workspace=ws, job_type=AutomationJob.JobType.RENDER_VIDEO
    ).count()

    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist), patch(
        "apps.automation.campaign.timezone.now", return_value=morning_ist
    ), patch(
        "apps.commerce.discovery_v2.run_product_research_v2", return_value={"skipped": True}
    ), patch("apps.automation.campaign.send_campaign_approval_reminders", return_value={"sent": 0}):
        tick_res = run_due_daily_automation_ticks(worker_id="tick-recovery-test")
        second_tick_res = run_due_daily_automation_ticks(worker_id="tick-recovery-test-2")

    recoveries = tick_res["autopilot_v6_recovery"]
    assert any(r["scheduled_count"] >= 1 for r in recoveries)
    recovered_post = ScheduledPost.objects.filter(workspace=ws, product=target_prod, media_asset=reel_asset).first()
    assert recovered_post is not None
    assert recovered_post.scheduled_for.astimezone(IST).date() > today_ist
    deferred_job.refresh_from_db()
    assert deferred_job.payload.get("scheduled_post_id") == str(recovered_post.id)
    assert ScheduledPost.objects.filter(workspace=ws, product=target_prod, content_kind="reel").count() == 1
    assert not any(r["scheduled_count"] > 0 for r in second_tick_res["autopilot_v6_recovery"])
    assert VideoProject.objects.filter(workspace=ws, product=target_prod).count() == vp_count_before
    assert AutomationJob.objects.filter(workspace=ws, job_type=AutomationJob.JobType.RENDER_VIDEO).count() == render_jobs_before


def test_autopilot_v6_reuses_completed_media_without_duplicate_renders(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    net = autopilot_ctx["net"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    # A. Daily campaign preparation at 13:30 IST (1 open Reel slot at 19:00 + 3 open Image slots at 15:00/17:00/20:00).
    #    Two eligible products respect zero same-day product repetition and reuse both completed assets.
    afternoon_ist = timezone.now().astimezone(IST).replace(hour=13, minute=30, second=0, microsecond=0)
    prod_reel = _create_verified_product(ws, net, asin="B09REUSE01")
    prod_reel.status = Product.Status.APPROVED
    prod_reel.verified_at = afternoon_ist - timedelta(days=1)
    prod_reel.save(update_fields=["status", "verified_at"])

    prod_img = _create_verified_product(ws, net, asin="B09REUSE02")
    prod_img.status = Product.Status.APPROVED
    prod_img.verified_at = afternoon_ist - timedelta(days=1)
    prod_img.last_promoted_at = afternoon_ist - timedelta(hours=2)
    prod_img.save(update_fields=["status", "verified_at", "last_promoted_at"])

    existing_reel = MediaAsset.objects.create(
        workspace=ws,
        product=prod_reel,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/reusable_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )
    existing_img = MediaAsset.objects.create(
        workspace=ws,
        product=prod_img,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/reusable_img.png",
        width=1080,
        height=1080,
        used_text_only_fallback=False,
        codec_info={"fallback_text_only": False},
    )

    with override_settings(GEMINI_API_KEY=""), patch(
        "apps.automation.campaign.timezone.now", return_value=afternoon_ist
    ), patch("apps.automation.autopilot_v6.timezone.now", return_value=afternoon_ist):
        prep_res = prepare_daily_campaign(
            ws, target_date_ist=afternoon_ist.date(), actor=owner, source="reuse-test"
        )

    assert prep_res["planned_count"] == 2
    reel_post = ScheduledPost.objects.filter(workspace=ws, product=prod_reel, content_kind="reel").first()
    img_post = ScheduledPost.objects.filter(workspace=ws, product=prod_img, content_kind="image").first()
    assert reel_post and reel_post.media_asset_id == existing_reel.id
    assert img_post and img_post.media_asset_id == existing_img.id
    assert VideoProject.objects.filter(workspace=ws).count() == 0
    assert AutomationJob.objects.filter(
        workspace=ws, job_type__in=[AutomationJob.JobType.RENDER_IMAGE, AutomationJob.JobType.RENDER_VIDEO]
    ).count() == 0

    # B. Single-product Autopilot pipeline with both pre-rendered image and Reel reuses both across today/tomorrow
    prod_single = _create_verified_product(ws, net, asin="B09REUSE03")
    single_img = MediaAsset.objects.create(
        workspace=ws,
        product=prod_single,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/single_reusable_img.png",
        width=1080,
        height=1080,
        used_text_only_fallback=False,
        codec_info={"fallback_text_only": False},
    )
    single_reel = MediaAsset.objects.create(
        workspace=ws,
        product=prod_single,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/single_reusable_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )

    clean_day_ist = (afternoon_ist + timedelta(days=2)).replace(hour=6, minute=0, second=0, microsecond=0)
    with override_settings(GEMINI_API_KEY=""), patch(
        "apps.automation.autopilot_v6._ist_now", return_value=clean_day_ist
    ), patch("apps.automation.autopilot_v6.timezone.now", return_value=clean_day_ist), patch(
        "apps.automation.autopilot_v6.AmazonCreatorsApiClient.get_items_by_asin", return_value=[]
    ), patch(
        "apps.automation.autopilot_v6.send_workspace_telegram_message", return_value=True
    ):
        v6_res = run_autopilot_v6_for_product(ws, prod_single, notify_telegram=False)

    assert v6_res["ok"] is True
    assert set(v6_res["reused_media_ids"]) == {str(single_img.id), str(single_reel.id)}
    assert ScheduledPost.objects.filter(
        workspace=ws, product=prod_single, content_kind="image", media_asset=single_img
    ).exists()
    assert ScheduledPost.objects.filter(
        workspace=ws, product=prod_single, content_kind="reel", media_asset=single_reel
    ).exists()
    assert VideoProject.objects.filter(workspace=ws, product=prod_single).count() == 0
    assert AutomationJob.objects.filter(
        workspace=ws,
        job_type__in=[AutomationJob.JobType.RENDER_IMAGE, AutomationJob.JobType.RENDER_VIDEO],
        payload__product_id=str(prod_single.id),
    ).count() == 0


def test_auto_validated_dry_run_post_executes_publishing_pipeline_and_preserves_manual_mode(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    net = autopilot_ctx["net"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    product = _create_verified_product(ws, net, asin="B09PUBTST1")
    product.status = Product.Status.APPROVED
    product.verified_at = timezone.now()
    product.save(update_fields=["status", "verified_at"])

    draft = ContentDraft.objects.create(
        workspace=ws,
        product=product,
        language="en",
        short_caption="Sony WH-1000XM5 music-only Reel. Verified Amazon link.",
        affiliate_disclosure=ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True, "approval_basis": "autopilot_v6_policy"},
    )
    reel_asset = MediaAsset.objects.create(
        workspace=ws,
        product=product,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/pub_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )
    morning_ist = timezone.now().astimezone(IST).replace(hour=6, minute=0, second=0, microsecond=0)
    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist):
        res = _attach_rendered_asset_to_draft_and_post(
            reel_asset,
            workspace=ws,
            draft_id=str(draft.id),
            scheduled_post_id=None,
        )

    post = ScheduledPost.objects.get(id=res["scheduled_post_id"])
    prep_job = AutomationJob.objects.get(
        workspace=ws,
        job_type=AutomationJob.JobType.PREPARE_PUBLISHING,
        payload__scheduled_post_id=str(post.id),
    )
    prep_claimed = claim_job_by_id(str(prep_job.id), worker_id="test-worker")
    assert prep_claimed is not None
    with patch("apps.automation.publisher.send_workspace_telegram_message", return_value=True):
        prep_res = execute_prepare_publishing_job(prep_claimed, worker_id="test-worker")
    assert prep_res["ok"] is True
    assert prep_res["status"] == "completed"
    prep_claimed.refresh_from_db()
    post.refresh_from_db()
    assert prep_claimed.status == AutomationJob.Status.COMPLETED
    assert post.status == ScheduledPost.Status.READY
    assert post.is_dry_run is True

    pub_job = AutomationJob.objects.get(
        workspace=ws,
        job_type=AutomationJob.JobType.PUBLISH_POST,
        payload__scheduled_post_id=str(post.id),
    )
    pub_claimed = claim_job_by_id(str(pub_job.id), worker_id="test-worker")
    assert pub_claimed is not None
    with patch("apps.automation.publisher.send_workspace_telegram_message", return_value=True), patch(
        "apps.automation.publisher._publish_to_meta"
    ) as mock_meta:
        pub_res = execute_publish_post_job(pub_claimed, worker_id="test-worker")
    assert pub_res["ok"] is True
    assert pub_res["status"] == "completed"
    assert pub_res["dry_run"] is True
    assert pub_res["simulated"] is True
    assert pub_res["published_to_meta"] is False
    assert not mock_meta.called
    post.refresh_from_db()
    assert post.status == ScheduledPost.Status.READY
    assert post.is_dry_run is True
    assert PublishedPost.objects.filter(scheduled_post=post).count() == 0

    # Non-Autopilot (manual mode) workspace must NOT auto-validate or auto-schedule unapproved drafts,
    # and manual-mode publishing preparation must skip unapproved drafts cleanly.
    other_ws = autopilot_ctx["other_ws"]
    seed_default_schedule(other_ws)
    other_prod = _create_verified_product(other_ws, net, asin="B09MANUAL1")
    other_prod.status = Product.Status.APPROVED
    other_prod.verified_at = timezone.now()
    other_prod.save(update_fields=["status", "verified_at"])
    manual_draft = ContentDraft.objects.create(
        workspace=other_ws,
        product=other_prod,
        language="en",
        short_caption="Manual mode draft.",
        affiliate_disclosure=other_ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
    )
    manual_asset = MediaAsset.objects.create(
        workspace=other_ws,
        product=other_prod,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/manual_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )
    manual_res = _attach_rendered_asset_to_draft_and_post(
        manual_asset,
        workspace=other_ws,
        draft_id=str(manual_draft.id),
        scheduled_post_id=None,
    )
    assert manual_res is None
    manual_draft.refresh_from_db()
    assert not (manual_draft.advantages_limitations or {}).get("automated_quality_gate_passed")
    assert ScheduledPost.objects.filter(workspace=other_ws, product=other_prod).count() == 0

    manual_slot = other_ws.publishing_slots.filter(content_kind="reel").first()
    due_manual_dt = timezone.now() - timedelta(minutes=5)
    manual_post = ScheduledPost.objects.create(
        workspace=other_ws,
        product=other_prod,
        draft=manual_draft,
        media_asset=manual_asset,
        slot=manual_slot,
        channel="instagram",
        content_kind="reel",
        scheduled_for=due_manual_dt,
        prepare_after=due_manual_dt - timedelta(minutes=30),
        status=ScheduledPost.Status.PLANNED,
        is_dry_run=True,
        idempotency_key=f"campaign:{other_ws.id}:{due_manual_dt.date().isoformat()}:{manual_slot.id}",
    )
    manual_prep_job, _ = enqueue_job(
        other_ws,
        AutomationJob.JobType.PREPARE_PUBLISHING,
        idempotency_key=f"prepare_publishing:{manual_post.id}",
        scheduled_for=due_manual_dt - timedelta(minutes=10),
        payload={"scheduled_post_id": str(manual_post.id), "daily_campaign": True},
    )
    manual_prep_claimed = claim_job_by_id(str(manual_prep_job.id), worker_id="manual-worker")
    assert manual_prep_claimed is not None
    with patch("apps.automation.publisher.send_workspace_telegram_message", return_value=True):
        manual_prep_res = execute_prepare_publishing_job(manual_prep_claimed, worker_id="manual-worker")
    assert manual_prep_res["skipped"] is True
    manual_post.refresh_from_db()
    assert manual_post.status == ScheduledPost.Status.SKIPPED
    assert PublishedPost.objects.filter(scheduled_post=manual_post).count() == 0


def test_scheduling_diagnostics_seven_day_search_and_skipped_slot_reuse(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    net = autopilot_ctx["net"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    morning_ist = timezone.now().astimezone(IST).replace(hour=6, minute=0, second=0, microsecond=0)
    today_ist = morning_ist.date()
    tomorrow_ist = today_ist + timedelta(days=1)
    day2_ist = today_ist + timedelta(days=2)

    realme_prod = _create_verified_product(ws, net, asin="B09REALME6")
    realme_prod.title = "realme Buds Air 6 Pro Wireless Earbuds"
    realme_prod.status = Product.Status.APPROVED
    realme_prod.verified_at = morning_ist
    realme_prod.save(update_fields=["title", "status", "verified_at"])

    draft = ContentDraft.objects.create(
        workspace=ws,
        product=realme_prod,
        language="en",
        short_caption="realme Buds Air 6 Pro music-only Reel.",
        affiliate_disclosure=ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True, "approval_basis": "autopilot_v6_policy"},
    )
    realme_reel = MediaAsset.objects.create(
        workspace=ws,
        product=realme_prod,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/realme_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )

    # Today (day 0): product already has an active Image scheduled (non-repetition blocks Reel today)
    img_slot = ws.publishing_slots.filter(content_kind="image").order_by("time_ist").first()
    assert img_slot is not None
    ScheduledPost.objects.create(
        workspace=ws,
        product=realme_prod,
        slot=img_slot,
        channel="instagram",
        content_kind="image",
        scheduled_for=datetime.combine(today_ist, img_slot.time_ist, tzinfo=IST),
        prepare_after=datetime.combine(today_ist, img_slot.time_ist, tzinfo=IST) - timedelta(minutes=30),
        status=ScheduledPost.Status.PLANNED,
        is_dry_run=True,
        idempotency_key=f"campaign:{ws.id}:{today_ist.isoformat()}:{img_slot.id}",
    )

    # Tomorrow (day 1): Reel daily quota (2/2) is completely full with other products
    reel_slots = list(ws.publishing_slots.filter(content_kind="reel").order_by("time_ist"))
    assert len(reel_slots) >= 2
    for idx, rslot in enumerate(reel_slots[:2]):
        filler = _create_verified_product(ws, net, asin=f"B09FILL7D{idx}")
        r_dt = datetime.combine(tomorrow_ist, rslot.time_ist, tzinfo=IST)
        ScheduledPost.objects.create(
            workspace=ws,
            product=filler,
            slot=rslot,
            channel="instagram",
            content_kind="reel",
            scheduled_for=r_dt,
            prepare_after=r_dt - timedelta(minutes=30),
            status=ScheduledPost.Status.PLANNED,
            is_dry_run=True,
            idempotency_key=f"campaign:{ws.id}:{tomorrow_ist.isoformat()}:{rslot.id}",
        )

    # Day +2 first Reel slot previously SKIPPED -> must still be reusable without idempotency_key collision
    first_reel_slot = reel_slots[0]
    day2_dt = datetime.combine(day2_ist, first_reel_slot.time_ist, tzinfo=IST)
    ScheduledPost.objects.create(
        workspace=ws,
        product=realme_prod,
        slot=first_reel_slot,
        channel="instagram",
        content_kind="reel",
        scheduled_for=day2_dt,
        prepare_after=day2_dt - timedelta(minutes=30),
        status=ScheduledPost.Status.SKIPPED,
        skip_reason="Cancelled earlier slot",
        is_dry_run=True,
        idempotency_key=f"campaign:{ws.id}:{day2_ist.isoformat()}:{first_reel_slot.id}",
    )

    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist):
        diag = diagnose_unscheduled_completed_creatives_v6(ws)
    assert diag["unscheduled_creatives_count"] == 1
    assert diag["reason_counts"][OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE] == 1
    item = diag["unscheduled_creatives"][0]
    assert item["outcome"] == OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
    assert item["outcome_label"] == "Deferred to next eligible date"
    assert item["candidate_next_date_ist"] == day2_ist.isoformat()

    vp_before = VideoProject.objects.filter(workspace=ws).count()
    jobs_before = AutomationJob.objects.filter(workspace=ws, job_type=AutomationJob.JobType.RENDER_VIDEO).count()

    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist):
        rec = recover_and_schedule_autopilot_v6_creatives(ws, worker_id="test-7day-recovery")

    assert rec["scheduled_count"] == 1
    assert rec["reason_counts"][OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE] == 1
    scheduled = ScheduledPost.objects.filter(
        workspace=ws,
        product=realme_prod,
        media_asset=realme_reel,
    ).exclude(status=ScheduledPost.Status.SKIPPED).first()
    assert scheduled is not None
    assert scheduled.scheduled_for.astimezone(IST).date() == day2_ist
    assert scheduled.is_dry_run is True
    assert VideoProject.objects.filter(workspace=ws).count() == vp_before
    assert AutomationJob.objects.filter(workspace=ws, job_type=AutomationJob.JobType.RENDER_VIDEO).count() == jobs_before

    rec_log = AuditLog.objects.filter(workspace=ws, action=ACTION_V6_RECOVERY_EXECUTED).order_by("-created_at").first()
    assert rec_log is not None
    assert rec_log.metadata["reason_counts"][OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE] == 1


def test_all_six_scheduling_outcomes_diagnostics_and_api_payload(autopilot_ctx):
    ws = autopilot_ctx["ws"]
    owner = autopilot_ctx["owner"]
    net = autopilot_ctx["net"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    morning_ist = timezone.now().astimezone(IST).replace(hour=6, minute=0, second=0, microsecond=0)
    today_ist = morning_ist.date()

    # Exact canonical labels check
    assert SCHEDULING_OUTCOME_LABELS == {
        OUTCOME_AUTOMATICALLY_SCHEDULED: "Automatically scheduled",
        OUTCOME_DAILY_QUOTA_REACHED: "Daily quota reached",
        OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY: "Product already scheduled for that day",
        OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE: "Deferred to next eligible date",
        OUTCOME_QUALITY_VALIDATION_BLOCKED: "Quality validation blocked",
        OUTCOME_RECOVERY_FAILED: "Recovery failed",
    }

    # 1. Automatically scheduled (open Today image slot)
    p_auto = _create_verified_product(ws, net, asin="B09OUTCM01")
    p_auto.status = Product.Status.APPROVED
    p_auto.verified_at = morning_ist
    p_auto.save(update_fields=["status", "verified_at"])
    ContentDraft.objects.create(
        workspace=ws,
        product=p_auto,
        language="en",
        short_caption="Ready image caption.",
        affiliate_disclosure=ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True},
    )
    MediaAsset.objects.create(
        workspace=ws,
        product=p_auto,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/auto_img.png",
        width=1080,
        height=1080,
        used_text_only_fallback=False,
        codec_info={"fallback_text_only": False},
    )

    # 2. Deferred to next eligible date (Today reel slots full -> scheduled for Tomorrow)
    reel_slots = list(ws.publishing_slots.filter(content_kind="reel").order_by("time_ist"))
    for idx, rslot in enumerate(reel_slots[:2]):
        filler = _create_verified_product(ws, net, asin=f"B09TDYF{idx}9")
        r_dt = datetime.combine(today_ist, rslot.time_ist, tzinfo=IST)
        ScheduledPost.objects.create(
            workspace=ws,
            product=filler,
            slot=rslot,
            channel="instagram",
            content_kind="reel",
            scheduled_for=r_dt,
            prepare_after=r_dt - timedelta(minutes=30),
            status=ScheduledPost.Status.PLANNED,
            is_dry_run=True,
            idempotency_key=f"campaign:{ws.id}:{today_ist.isoformat()}:{rslot.id}",
        )
    p_def = _create_verified_product(ws, net, asin="B09OUTCM02")
    p_def.status = Product.Status.APPROVED
    p_def.verified_at = morning_ist
    p_def.save(update_fields=["status", "verified_at"])
    ContentDraft.objects.create(
        workspace=ws,
        product=p_def,
        language="en",
        short_caption="Deferred reel caption.",
        affiliate_disclosure=ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True},
    )
    MediaAsset.objects.create(
        workspace=ws,
        product=p_def,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/def_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )

    # 3. Product already scheduled for that day (active image post already queued for this product)
    p_dup = _create_verified_product(ws, net, asin="B09OUTCM03")
    p_dup.status = Product.Status.APPROVED
    p_dup.verified_at = morning_ist
    p_dup.save(update_fields=["status", "verified_at"])
    ContentDraft.objects.create(
        workspace=ws,
        product=p_dup,
        language="en",
        short_caption="Duplicate product caption.",
        affiliate_disclosure=ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True},
    )
    existing_img_asset = MediaAsset.objects.create(
        workspace=ws,
        product=p_dup,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/dup_existing.png",
        width=1080,
        height=1080,
        used_text_only_fallback=False,
    )
    img_slot_dup = ws.publishing_slots.filter(content_kind="image").order_by("time_ist").last()
    dup_dt = datetime.combine(today_ist + timedelta(days=1), img_slot_dup.time_ist, tzinfo=IST)
    ScheduledPost.objects.create(
        workspace=ws,
        product=p_dup,
        media_asset=existing_img_asset,
        slot=img_slot_dup,
        channel="instagram",
        content_kind="image",
        scheduled_for=dup_dt,
        prepare_after=dup_dt - timedelta(minutes=30),
        status=ScheduledPost.Status.PLANNED,
        is_dry_run=True,
        idempotency_key=f"campaign:{ws.id}:{(today_ist + timedelta(days=1)).isoformat()}:{img_slot_dup.id}",
    )
    MediaAsset.objects.create(
        workspace=ws,
        product=p_dup,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/dup_extra.png",
        width=1080,
        height=1080,
        used_text_only_fallback=False,
    )

    # 4. Quality validation blocked (Reel missing music metadata)
    p_qblk = _create_verified_product(ws, net, asin="B09OUTCM04")
    p_qblk.status = Product.Status.APPROVED
    p_qblk.verified_at = morning_ist
    p_qblk.save(update_fields=["status", "verified_at"])
    ContentDraft.objects.create(
        workspace=ws,
        product=p_qblk,
        language="en",
        short_caption="Quality blocked caption.",
        affiliate_disclosure=ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True},
    )
    MediaAsset.objects.create(
        workspace=ws,
        product=p_qblk,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/qblk_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True},
    )

    # 5. Recovery failed (completed asset with missing ContentDraft)
    p_fail = _create_verified_product(ws, net, asin="B09OUTCM05")
    p_fail.status = Product.Status.APPROVED
    p_fail.verified_at = morning_ist
    p_fail.save(update_fields=["status", "verified_at"])
    MediaAsset.objects.create(
        workspace=ws,
        product=p_fail,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/missing_draft.png",
        width=1080,
        height=1080,
        used_text_only_fallback=False,
    )

    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist):
        pre_diag = diagnose_unscheduled_completed_creatives_v6(ws)
    assert pre_diag["unscheduled_creatives_count"] == 5
    assert sum(pre_diag["reason_counts"].values()) == 5
    assert pre_diag["reason_counts"][OUTCOME_AUTOMATICALLY_SCHEDULED] == 1
    assert pre_diag["reason_counts"][OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE] == 1
    assert pre_diag["reason_counts"][OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY] == 1
    assert pre_diag["reason_counts"][OUTCOME_QUALITY_VALIDATION_BLOCKED] == 1
    assert pre_diag["reason_counts"][OUTCOME_RECOVERY_FAILED] == 1

    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist):
        rec = recover_and_schedule_autopilot_v6_creatives(ws, worker_id="test-all-outcomes")

    assert rec["evaluated_count"] == 5
    assert len(rec["creatives"]) == 5
    assert len({c["asset_id"] for c in rec["creatives"]}) == 5
    assert sum(rec["reason_counts"].values()) == rec["evaluated_count"]
    assert rec["reason_counts"][OUTCOME_AUTOMATICALLY_SCHEDULED] == 1
    assert rec["reason_counts"][OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE] == 1
    assert rec["reason_counts"][OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY] == 1
    assert rec["reason_counts"][OUTCOME_QUALITY_VALIDATION_BLOCKED] == 1
    assert rec["reason_counts"][OUTCOME_RECOVERY_FAILED] == 1

    by_product = {c["product_id"]: c for c in rec["creatives"]}
    assert by_product[str(p_auto.id)]["outcome"] == OUTCOME_AUTOMATICALLY_SCHEDULED
    assert by_product[str(p_def.id)]["outcome"] == OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
    assert by_product[str(p_dup.id)]["outcome"] == OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY
    assert by_product[str(p_qblk.id)]["outcome"] == OUTCOME_QUALITY_VALIDATION_BLOCKED
    assert "Music-only soundtrack metadata missing." in by_product[str(p_qblk.id)]["quality_errors"]
    assert by_product[str(p_fail.id)]["outcome"] == OUTCOME_RECOVERY_FAILED
    assert "Missing ContentDraft" in by_product[str(p_fail.id)]["reason"]

    # 6. Daily quota reached across all 7 IST calendar days (isolated workspace check)
    quota_ws = Workspace.objects.create(
        name="Quota Full V6 WS",
        slug="quota-full-v6-ws",
        owner=owner,
        automation_enabled=True,
        global_pause=False,
        max_images_per_day=6,
        max_reels_per_day=2,
    )
    WorkspaceMember.objects.create(workspace=quota_ws, user=owner, role=WorkspaceMember.Role.OWNER, is_active=True)
    seed_default_schedule(quota_ws)
    save_autopilot_v6_config(quota_ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)
    q_slots = list(quota_ws.publishing_slots.filter(content_kind="reel").order_by("time_ist"))[:2]
    for offset in range(7):
        d = today_ist + timedelta(days=offset)
        for s_idx, qslot in enumerate(q_slots):
            fp = _create_verified_product(quota_ws, net, asin=f"B09QF{offset:02d}{s_idx:02d}X")
            dt = datetime.combine(d, qslot.time_ist, tzinfo=IST)
            ScheduledPost.objects.create(
                workspace=quota_ws,
                product=fp,
                slot=qslot,
                channel="instagram",
                content_kind="reel",
                scheduled_for=dt,
                prepare_after=dt - timedelta(minutes=30),
                status=ScheduledPost.Status.PLANNED,
                is_dry_run=True,
                idempotency_key=f"campaign:{quota_ws.id}:{d.isoformat()}:{qslot.id}",
            )
    p_quota = _create_verified_product(quota_ws, net, asin="B09OUTCM06")
    p_quota.status = Product.Status.APPROVED
    p_quota.verified_at = morning_ist
    p_quota.save(update_fields=["status", "verified_at"])
    ContentDraft.objects.create(
        workspace=quota_ws,
        product=p_quota,
        language="en",
        short_caption="7-day quota full caption.",
        affiliate_disclosure=quota_ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True},
    )
    MediaAsset.objects.create(
        workspace=quota_ws,
        product=p_quota,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/quota_blocked.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )
    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist):
        rec_quota = recover_and_schedule_autopilot_v6_creatives(quota_ws, worker_id="test-quota-7d")
    assert rec_quota["reason_counts"][OUTCOME_DAILY_QUOTA_REACHED] == 1
    assert rec_quota["deferred_count"] == 1

    # Verify AuditLog and status API agree cleanly with recovery diagnostics
    audit_log = AuditLog.objects.filter(workspace=ws, action=ACTION_V6_RECOVERY_EXECUTED).order_by("-created_at").first()
    assert audit_log is not None
    assert audit_log.metadata["reason_counts"] == rec["reason_counts"]
    assert len(audit_log.metadata["creatives"]) == 5

    client = APIClient()
    client.force_authenticate(user=owner)
    with patch("apps.automation.autopilot_v6.timezone.now", return_value=morning_ist):
        status_resp = client.get(f"/api/v1/automation/autopilot-v6/?workspace={ws.id}")
    assert status_resp.status_code == 200
    payload = status_resp.json()
    diag_payload = payload["scheduling_diagnostics"]
    assert diag_payload["search_window_days_ist"] == 7
    assert diag_payload["outcome_labels"] == SCHEDULING_OUTCOME_LABELS
    assert diag_payload["unscheduled_creatives_count"] == 3
    assert diag_payload["reason_counts"][OUTCOME_PRODUCT_ALREADY_SCHEDULED_FOR_DAY] == 1
    assert diag_payload["reason_counts"][OUTCOME_QUALITY_VALIDATION_BLOCKED] == 1
    assert diag_payload["reason_counts"][OUTCOME_RECOVERY_FAILED] == 1
    assert diag_payload["last_recovery"] is not None
    assert diag_payload["last_recovery"]["reason_counts"] == rec["reason_counts"]
    assert diag_payload["last_recovery"]["reason_counts"][OUTCOME_AUTOMATICALLY_SCHEDULED] == 1
    assert diag_payload["last_recovery"]["reason_counts"][OUTCOME_QUALITY_VALIDATION_BLOCKED] == 1
    assert diag_payload["last_recovery"]["reason_counts"][OUTCOME_RECOVERY_FAILED] == 1


def test_completed_dry_run_post_retaining_ready_status_defers_distinct_newer_reel_without_republishing(autopilot_ctx):
    """Completed DRY_RUN post (status=ready, DRY_RUN_SIMULATED) blocks only its own IST date and recovers distinct Reel to tomorrow."""
    ws = autopilot_ctx["ws"]
    net = autopilot_ctx["net"]
    owner = autopilot_ctx["owner"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    after_dry_run_ist = datetime(2027, 1, 1, 1, 0, tzinfo=IST)
    older_dt_ist = datetime(2027, 1, 1, 0, 33, tzinfo=IST)
    completed_at_ist = datetime(2027, 1, 1, 0, 40, tzinfo=IST)

    product = _create_verified_product(ws, net, asin="B09REALME1")
    product.title = "realme Buds Wireless 3 ANC"
    product.status = Product.Status.APPROVED
    product.verified_at = older_dt_ist
    product.save(update_fields=["title", "status", "verified_at"])

    shared_draft = ContentDraft.objects.create(
        workspace=ws,
        product=product,
        language="en",
        short_caption="realme Buds Wireless 3 ANC review and deal.",
        affiliate_disclosure=ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True},
    )

    older_reel = MediaAsset.objects.create(
        workspace=ws,
        product=product,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/realme_older_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )
    reel_slot = ws.publishing_slots.filter(content_kind="reel").order_by("time_ist").first()
    older_post = ScheduledPost.objects.create(
        workspace=ws,
        product=product,
        draft=shared_draft,
        media_asset=older_reel,
        slot=reel_slot,
        channel="instagram",
        content_kind="reel",
        scheduled_for=older_dt_ist,
        prepare_after=older_dt_ist - timedelta(minutes=30),
        status=ScheduledPost.Status.READY,
        is_dry_run=True,
        skip_reason="DRY_RUN_SIMULATED: Simulated dry-run completed at 00:40 IST.",
        idempotency_key=f"campaign:{ws.id}:2027-01-01:{reel_slot.id}",
    )
    pub_job, _ = enqueue_job(
        ws,
        AutomationJob.JobType.PUBLISH_POST,
        idempotency_key=f"publish_post:{older_post.id}",
        scheduled_for=older_dt_ist,
        payload={
            "scheduled_post_id": str(older_post.id),
            "product_id": str(product.id),
            "simulated": True,
            "dry_run": True,
        },
    )
    pub_job.status = AutomationJob.Status.COMPLETED
    pub_job.save(update_fields=["status"])
    AutomationJob.objects.filter(id=pub_job.id).update(updated_at=completed_at_ist)

    # Newer distinct completed Reel asset (different media_asset_id) still awaiting scheduling
    newer_reel = MediaAsset.objects.create(
        workspace=ws,
        product=product,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/realme_newer_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=22.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "ambient_glow_2"},
    )
    render_job, _ = enqueue_job(
        ws,
        AutomationJob.JobType.RENDER_VIDEO,
        idempotency_key=f"autopilot_v6_reel:{ws.id}:{product.id}:newer",
        scheduled_for=completed_at_ist,
        payload={
            "autopilot_v6": True,
            "scheduled_post_id": None,
            "product_id": str(product.id),
            "draft_id": str(shared_draft.id),
            "media_asset_id": str(newer_reel.id),
        },
    )
    render_job.status = AutomationJob.Status.COMPLETED
    render_job.save(update_fields=["status"])

    with (
        patch("apps.automation.autopilot_v6.timezone.now", return_value=after_dry_run_ist),
        patch("apps.automation.queue.timezone.now", return_value=after_dry_run_ist),
    ):
        pre_diag = diagnose_unscheduled_completed_creatives_v6(ws)
        assert pre_diag["unscheduled_creatives_count"] == 1
        assert pre_diag["reason_counts"][OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE] == 1
        pre_item = pre_diag["unscheduled_creatives"][0]
        assert pre_item["asset_id"] == str(newer_reel.id)
        assert pre_item["blocking_dates"] == ["2027-01-01"]
        assert pre_item["next_eligible_date_ist"] == "2027-01-02"

        rec = recover_and_schedule_autopilot_v6_creatives(ws, worker_id="test-neon-dryrun-conflict")

    assert rec["evaluated_count"] == 1
    assert rec["scheduled_count"] == 1
    assert rec["reason_counts"][OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE] == 1
    rec_item = rec["creatives"][0]
    assert rec_item["asset_id"] == str(newer_reel.id)
    assert rec_item["outcome"] == OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
    assert rec_item["blocking_dates"] == ["2027-01-01"]
    assert rec_item["next_eligible_date_ist"] == "2027-01-02"

    # Older completed DRY_RUN post & job are untouched and never republished
    older_post.refresh_from_db()
    assert older_post.status == ScheduledPost.Status.READY
    assert older_post.media_asset_id == older_reel.id
    assert older_post.skip_reason.startswith("DRY_RUN_SIMULATED:")
    assert (
        AutomationJob.objects.filter(
            workspace=ws,
            job_type=AutomationJob.JobType.PUBLISH_POST,
            idempotency_key=f"publish_post:{older_post.id}",
        ).count()
        == 1
    )

    # Newer Reel asset was reused without rerendering and scheduled for tomorrow (2027-01-02)
    assert AutomationJob.objects.filter(workspace=ws, job_type=AutomationJob.JobType.RENDER_VIDEO).count() == 1
    assert VideoProject.objects.filter(workspace=ws, product=product).count() == 0
    new_post = ScheduledPost.objects.get(workspace=ws, media_asset=newer_reel)
    assert new_post.id != older_post.id
    assert new_post.status == ScheduledPost.Status.PLANNED
    assert new_post.scheduled_for.astimezone(IST).date().isoformat() == "2027-01-02"

    # AuditLog & API payload both record blocking_dates, next_eligible_date_ist, and final outcome
    audit_log = AuditLog.objects.filter(workspace=ws, action=ACTION_V6_RECOVERY_EXECUTED).order_by("-created_at").first()
    assert audit_log is not None
    assert audit_log.metadata["creatives"][0]["blocking_dates"] == ["2027-01-01"]
    assert audit_log.metadata["creatives"][0]["next_eligible_date_ist"] == "2027-01-02"
    assert audit_log.metadata["creatives"][0]["outcome"] == OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE

    client = APIClient()
    client.force_authenticate(user=owner)
    with patch("apps.automation.autopilot_v6.timezone.now", return_value=after_dry_run_ist):
        status_resp = client.get(f"/api/v1/automation/autopilot-v6/?workspace={ws.id}")
    assert status_resp.status_code == 200
    last_rec = status_resp.json()["scheduling_diagnostics"]["last_recovery"]
    assert last_rec["creatives"][0]["blocking_dates"] == ["2027-01-01"]
    assert last_rec["creatives"][0]["next_eligible_date_ist"] == "2027-01-02"


def test_historical_simulated_post_from_yesterday_allows_today_slot_for_distinct_reel(autopilot_ctx):
    """A historical DRY_RUN_SIMULATED post (status=ready) from yesterday must not block today's open IST slot."""
    ws = autopilot_ctx["ws"]
    net = autopilot_ctx["net"]
    owner = autopilot_ctx["owner"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    now_ist = datetime(2027, 1, 1, 9, 0, tzinfo=IST)
    yesterday_dt_ist = datetime(2026, 12, 31, 19, 0, tzinfo=IST)

    product = _create_verified_product(ws, net, asin="B09HISTDR1")
    product.status = Product.Status.APPROVED
    product.verified_at = yesterday_dt_ist
    product.save(update_fields=["status", "verified_at"])

    draft = ContentDraft.objects.create(
        workspace=ws,
        product=product,
        language="en",
        short_caption="Historical simulated Reel test caption.",
        affiliate_disclosure=ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True},
    )
    old_reel = MediaAsset.objects.create(
        workspace=ws,
        product=product,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/yesterday_sim.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )
    reel_slot = ws.publishing_slots.filter(content_kind="reel").order_by("time_ist").first()
    old_post = ScheduledPost.objects.create(
        workspace=ws,
        product=product,
        draft=draft,
        media_asset=old_reel,
        slot=reel_slot,
        channel="instagram",
        content_kind="reel",
        scheduled_for=yesterday_dt_ist,
        prepare_after=yesterday_dt_ist - timedelta(minutes=30),
        status=ScheduledPost.Status.READY,
        is_dry_run=True,
        skip_reason="DRY_RUN_SIMULATED: Completed dry-run yesterday.",
        idempotency_key=f"campaign:{ws.id}:2026-12-31:{reel_slot.id}",
    )

    today_reel = MediaAsset.objects.create(
        workspace=ws,
        product=product,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/today_new_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=21.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "clean_groove_1"},
    )

    with (
        patch("apps.automation.autopilot_v6.timezone.now", return_value=now_ist),
        patch("apps.automation.queue.timezone.now", return_value=now_ist),
    ):
        rec = recover_and_schedule_autopilot_v6_creatives(ws, worker_id="test-yesterday-dryrun")

    assert rec["scheduled_count"] == 1
    assert rec["reason_counts"][OUTCOME_AUTOMATICALLY_SCHEDULED] == 1
    assert rec["creatives"][0]["blocking_dates"] == []
    assert rec["creatives"][0]["next_eligible_date_ist"] == "2027-01-01"

    old_post.refresh_from_db()
    assert old_post.media_asset_id == old_reel.id
    assert old_post.status == ScheduledPost.Status.READY

    new_post = ScheduledPost.objects.get(workspace=ws, media_asset=today_reel)
    assert new_post.scheduled_for.astimezone(IST).date().isoformat() == "2027-01-01"
    assert new_post.status == ScheduledPost.Status.PLANNED


def test_stale_planned_posts_do_not_hijack_or_block_future_reel_recovery(autopilot_ctx):
    """Stale PLANNED posts (yesterday or earlier today) are never hijacked for attachment and never halt 7-day search."""
    ws = autopilot_ctx["ws"]
    net = autopilot_ctx["net"]
    owner = autopilot_ctx["owner"]
    save_autopilot_v6_config(ws, {"enabled": True, "execution_mode": "auto_dry_run"}, actor=owner)

    now_ist = datetime(2027, 1, 1, 1, 0, tzinfo=IST)
    reel_slots = list(ws.publishing_slots.filter(content_kind="reel").order_by("time_ist"))
    slot_primary = reel_slots[0]
    slot_secondary = reel_slots[-1]

    # Product A: stale PLANNED post from yesterday (2026-12-31) -> schedules onto today (2027-01-01)
    p_a = _create_verified_product(ws, net, asin="B09STALEP1")
    p_a.status = Product.Status.APPROVED
    p_a.verified_at = now_ist - timedelta(days=1)
    p_a.save(update_fields=["status", "verified_at"])
    draft_a = ContentDraft.objects.create(
        workspace=ws,
        product=p_a,
        language="en",
        short_caption="Product A stale yesterday planned test.",
        affiliate_disclosure=ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True},
    )
    stale_yest_dt = datetime(2026, 12, 31, 19, 0, tzinfo=IST)
    stale_yest_post = ScheduledPost.objects.create(
        workspace=ws,
        product=p_a,
        draft=draft_a,
        media_asset=None,
        slot=slot_primary,
        channel="instagram",
        content_kind="reel",
        scheduled_for=stale_yest_dt,
        prepare_after=stale_yest_dt - timedelta(minutes=30),
        status=ScheduledPost.Status.PLANNED,
        is_dry_run=True,
        idempotency_key=f"campaign:{ws.id}:2026-12-31:{slot_primary.id}",
    )
    reel_a = MediaAsset.objects.create(
        workspace=ws,
        product=p_a,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/stale_a_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )

    # Product B: stale PLANNED post from earlier today (2027-01-01 00:33 IST) -> searches past today to 2027-01-02
    p_b = _create_verified_product(ws, net, asin="B09STALEP2")
    p_b.status = Product.Status.APPROVED
    p_b.verified_at = now_ist - timedelta(hours=1)
    p_b.save(update_fields=["status", "verified_at"])
    draft_b = ContentDraft.objects.create(
        workspace=ws,
        product=p_b,
        language="en",
        short_caption="Product B stale earlier-today planned test.",
        affiliate_disclosure=ws.affiliate_disclosure_en,
        script_validation_passed=True,
        approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        advantages_limitations={"autopilot_v6": True},
    )
    stale_today_dt = datetime(2027, 1, 1, 0, 33, tzinfo=IST)
    stale_today_post = ScheduledPost.objects.create(
        workspace=ws,
        product=p_b,
        draft=draft_b,
        media_asset=None,
        slot=slot_secondary,
        channel="instagram",
        content_kind="reel",
        scheduled_for=stale_today_dt,
        prepare_after=stale_today_dt - timedelta(minutes=30),
        status=ScheduledPost.Status.PLANNED,
        is_dry_run=True,
        idempotency_key=f"campaign:{ws.id}:2027-01-01:{slot_secondary.id}",
    )
    reel_b = MediaAsset.objects.create(
        workspace=ws,
        product=p_b,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/stale_b_reel.mp4",
        width=1080,
        height=1920,
        duration_seconds=20.0,
        used_text_only_fallback=False,
        verified_by_ffprobe=True,
        codec_info={"music_only": True, "music_track_id": "upbeat_pulse_1"},
    )

    with (
        patch("apps.automation.autopilot_v6.timezone.now", return_value=now_ist),
        patch("apps.automation.queue.timezone.now", return_value=now_ist),
    ):
        rec = recover_and_schedule_autopilot_v6_creatives(ws, worker_id="test-stale-planned")

    assert rec["evaluated_count"] == 2
    assert rec["attached_posts"] == 0
    assert rec["scheduled_count"] == 2

    stale_yest_post.refresh_from_db()
    stale_today_post.refresh_from_db()
    assert stale_yest_post.media_asset_id is None
    assert stale_today_post.media_asset_id is None

    by_prod = {c["product_id"]: c for c in rec["creatives"]}
    assert by_prod[str(p_a.id)]["outcome"] == OUTCOME_AUTOMATICALLY_SCHEDULED
    assert by_prod[str(p_a.id)]["blocking_dates"] == []
    assert by_prod[str(p_a.id)]["next_eligible_date_ist"] == "2027-01-01"

    assert by_prod[str(p_b.id)]["outcome"] == OUTCOME_DEFERRED_TO_NEXT_ELIGIBLE_DATE
    assert by_prod[str(p_b.id)]["blocking_dates"] == ["2027-01-01"]
    assert by_prod[str(p_b.id)]["next_eligible_date_ist"] == "2027-01-02"

    post_a = ScheduledPost.objects.get(workspace=ws, media_asset=reel_a)
    post_b = ScheduledPost.objects.get(workspace=ws, media_asset=reel_b)
    assert post_a.scheduled_for.astimezone(IST).date().isoformat() == "2027-01-01"
    assert post_b.scheduled_for.astimezone(IST).date().isoformat() == "2027-01-02"




