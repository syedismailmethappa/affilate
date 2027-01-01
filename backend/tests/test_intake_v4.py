"""Comprehensive regression tests for Smart Affiliate Link Intake V4."""
from __future__ import annotations

import struct
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, User, Workspace, WorkspaceMember
from apps.analytics.models import NotificationChannel
from apps.automation.models import AutomationJob, PublishedPost, ScheduledPost
from apps.commerce.intake_v4 import (
    ONBOARDING_STAGES_V4,
    _detect_image_format_and_size,
    approve_product_for_content_v4,
    build_onboarding_pipeline_v4,
    extract_normalized_amazon_asin,
    get_onboarding_stage_v4,
    handle_telegram_v4_command,
    intake_affiliate_link_v4,
    intake_authorized_product_media_v4,
    prepare_verified_product_content_v4,
    resolve_shortlink_safely,
    verify_product_completeness_v4,
)
from apps.commerce.models import AffiliateLink, AffiliateNetwork, Product, ProductMedia
from apps.content.models import ContentDraft

pytestmark = pytest.mark.django_db


def _make_png_bytes(width: int = 800, height: int = 800) -> bytes:
    """Create a minimal valid PNG header payload with specified dimensions."""
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00"
    iend = struct.pack(">I", 0) + b"IEND" + b"\x00\x00\x00\x00"
    return sig + ihdr + iend


class _FakeResp:
    def __init__(self, status_code: int, location: str = ""):
        self.status_code = status_code
        self.headers = {"Location": location} if location else {}
        self.closed = False

    def close(self):
        self.closed = True


@pytest.fixture
def intake_ctx():
    owner = User.objects.create_user(email="owner-v4@example.com", password="pw")
    editor = User.objects.create_user(email="editor-v4@example.com", password="pw")
    viewer = User.objects.create_user(email="viewer-v4@example.com", password="pw")
    outsider = User.objects.create_user(email="outsider-v4@example.com", password="pw")

    ws = Workspace.objects.create(
        name="Intake V4 WS",
        slug="intake-v4-ws",
        owner=owner,
        automation_enabled=True,
        global_pause=False,
    )
    other_ws = Workspace.objects.create(
        name="Other V4 WS",
        slug="other-v4-ws",
        owner=outsider,
        automation_enabled=True,
        global_pause=False,
    )

    WorkspaceMember.objects.create(workspace=ws, user=owner, role=WorkspaceMember.Role.OWNER, is_active=True)
    WorkspaceMember.objects.create(workspace=ws, user=editor, role=WorkspaceMember.Role.EDITOR, is_active=True)
    WorkspaceMember.objects.create(workspace=ws, user=viewer, role=WorkspaceMember.Role.VIEWER, is_active=True)
    WorkspaceMember.objects.create(workspace=other_ws, user=outsider, role=WorkspaceMember.Role.OWNER, is_active=True)

    net, _ = AffiliateNetwork.objects.get_or_create(slug="amazon", defaults={"name": "Amazon India"})
    tg = NotificationChannel.objects.create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="123456789",
        is_enabled=True,
    )
    return {
        "owner": owner,
        "editor": editor,
        "viewer": viewer,
        "outsider": outsider,
        "ws": ws,
        "other_ws": other_ws,
        "net": net,
        "tg": tg,
    }


def _complete_verified_product(ctx):
    ws = ctx["ws"]
    owner = ctx["owner"]
    res = intake_affiliate_link_v4(
        ws,
        "https://www.amazon.in/dp/B09G9BL5CP?tag=myrealtag-21&ref_=as_li_ss_tl",
        title="Sony WH-1000XM5 Wireless Noise Cancelling Headphones",
        brand="Sony",
        model="WH-1000XM5",
        specifications="Active noise cancellation, 30-hour battery life, multipoint Bluetooth 5.2.",
        actor=owner,
        resolve_dns=False,
        notify_telegram=False,
    )
    assert res["ok"] is True
    product = Product.objects.get(id=res["product_id"])
    media_res = intake_authorized_product_media_v4(
        ws,
        product,
        file_bytes=_make_png_bytes(1080, 1080),
        filename="sony-xm5.png",
        content_type="image/png",
        rights_status="user_owned",
        rights_source="Owner studio photograph captured in-house",
        allow_modification=True,
        exact_product_confirmed=True,
        request_cutout=True,
        actor=owner,
        uploader=lambda path, resource_type="image", folder="": {
            "secure_url": "https://res.cloudinary.com/demo/image/upload/v1/sony-xm5.png",
            "public_id": "affiliatepilot/sony-xm5",
        },
    )
    assert media_res["ok"] is True
    return product


def test_shortlink_resolution_per_hop_ssrf_and_tracking_preservation():
    # Reject non-HTTPS outright
    r_http = resolve_shortlink_safely("http://amzn.to/3abc123", resolve_dns=False)
    assert r_http["ok"] is False
    assert r_http["ssrf_blocked"] is True

    # Reject metadata / loopback targets on initial URL
    for bad in ("https://127.0.0.1/admin", "https://169.254.169.254/latest/meta-data", "https://localhost/foo"):
        res = resolve_shortlink_safely(bad, resolve_dns=False)
        assert res["ok"] is False
        assert res["ssrf_blocked"] is True

    # Safe multi-hop shortlink expansion preserving original tracking parameters
    calls = []

    def fake_get(url, allow_redirects=True, stream=False, timeout=8, headers=None):
        assert allow_redirects is False, "Must NEVER enable automatic redirects"
        calls.append(url)
        if url == "https://amzn.to/test123":
            return _FakeResp(301, "https://amzn.in/d/step2")
        if url == "https://amzn.in/d/step2":
            return _FakeResp(302, "https://www.amazon.in/dp/b08n5wrwnw?tag=owner-21&ascsubtag=camp9")
        return _FakeResp(200)

    good = resolve_shortlink_safely("https://amzn.to/test123", resolve_dns=False, http_get=fake_get)
    assert good["ok"] is True
    assert good["is_shortlink"] is True
    assert good["asin"] == "B08N5WRWNW"
    assert "tag" in good["tracking_params_present"]
    assert "ascsubtag" in good["tracking_params_present"]
    assert good["fabricated_tag"] is False
    assert len(calls) == 2

    # Block SSRF on redirect hop
    def evil_redirect(url, allow_redirects=True, stream=False, timeout=8, headers=None):
        assert allow_redirects is False
        return _FakeResp(302, "https://169.254.169.254/latest/meta-data/iam")

    blocked = resolve_shortlink_safely("https://amzn.to/evil", resolve_dns=False, http_get=evil_redirect)
    assert blocked["ok"] is False
    assert blocked["ssrf_blocked"] is True
    assert blocked["resolution_status"] == "redirect_blocked"

    # Detect redirect loops
    def loop_redirect(url, allow_redirects=True, stream=False, timeout=8, headers=None):
        return _FakeResp(302, "https://amzn.to/loop")

    looped = resolve_shortlink_safely("https://amzn.to/loop", resolve_dns=False, http_get=loop_redirect)
    assert looped["ok"] is False
    assert looped["resolution_status"] == "redirect_loop"


def test_asin_extraction_duplicate_detection_and_mismatch_rejection(intake_ctx):
    ws = intake_ctx["ws"]
    assert extract_normalized_amazon_asin("https://www.amazon.in/dp/b09g9bl5cp?tag=t-21") == "B09G9BL5CP"
    assert extract_normalized_amazon_asin("https://example.com/item/123") is None

    first = intake_affiliate_link_v4(
        ws,
        "https://www.amazon.in/dp/B09G9BL5CP?tag=real-21",
        title="Apple AirPods Pro 2nd Gen",
        brand="Apple",
        model="MTJV3HN/A",
        specifications="USB-C MagSafe case, Active Noise Cancellation, Spatial Audio.",
        resolve_dns=False,
        notify_telegram=False,
    )
    assert first["ok"] is True
    assert first["created_draft"] is True
    assert first["duplicate_detected"] is False
    assert AffiliateLink.objects.filter(workspace=ws, destination_url="https://www.amazon.in/dp/B09G9BL5CP?tag=real-21").exists()

    # Same ASIN should match existing product rather than creating duplicate
    dup = intake_affiliate_link_v4(
        ws,
        "https://www.amazon.in/gp/product/B09G9BL5CP?tag=real-21&ref_=x",
        title="Apple AirPods Pro 2nd Gen",
        resolve_dns=False,
        notify_telegram=False,
    )
    assert dup["ok"] is True
    assert dup["created_draft"] is False
    assert dup["duplicate_detected"] is True
    assert dup["product_id"] == first["product_id"]

    # Explicit product with mismatched ASIN must be rejected
    mismatch = intake_affiliate_link_v4(
        ws,
        "https://www.amazon.in/dp/B000000000?tag=real-21",
        product_id=first["product_id"],
        resolve_dns=False,
        notify_telegram=False,
    )
    assert mismatch["ok"] is False
    assert mismatch["asin_mismatch"] is True
    assert "does not match" in mismatch["error"].lower()


def test_media_intake_rights_quality_cutout_and_amazon_block(intake_ctx):
    ws = intake_ctx["ws"]
    product = Product.objects.create(
        workspace=ws,
        network=intake_ctx["net"],
        title="Bose QuietComfort Headphones",
        merchant="Amazon India",
        category=Product.Category.ELECTRONICS,
        source_url="https://www.amazon.in/dp/B0CCZ26B5V",
        affiliate_url="https://www.amazon.in/dp/B0CCZ26B5V?tag=real-21",
        current_price=Decimal("24999.00"),
    )

    # Low-resolution image blocked
    fmt, w, h = _detect_image_format_and_size(_make_png_bytes(200, 200))
    assert (fmt, w, h) == ("image/png", 200, 200)
    low_res = intake_authorized_product_media_v4(
        ws,
        product,
        file_bytes=_make_png_bytes(200, 200),
        filename="tiny.png",
        rights_status="user_owned",
        rights_source="Owner camera",
        exact_product_confirmed=True,
        uploader=lambda *a, **k: {"secure_url": "https://res.cloudinary.com/demo/tiny.png", "public_id": "t"},
    )
    assert low_res["ok"] is False
    assert "below" in low_res["error"].lower()

    # Unverified rights blocked
    bad_rights = intake_authorized_product_media_v4(
        ws,
        product,
        image_url="https://cdn.example.com/bose.png",
        rights_status="unverified",
        rights_source="Found on web",
        exact_product_confirmed=True,
    )
    assert bad_rights["ok"] is False

    # Missing exact product confirmation blocked
    no_confirm = intake_authorized_product_media_v4(
        ws,
        product,
        image_url="https://cdn.example.com/bose.png",
        rights_status="licensed",
        rights_source="Stock license #8841",
        exact_product_confirmed=False,
    )
    assert no_confirm["ok"] is False

    # Cutout request blocked without allow_modification=True
    no_cutout = intake_authorized_product_media_v4(
        ws,
        product,
        image_url="https://cdn.example.com/bose.png",
        rights_status="licensed",
        rights_source="Stock license #8841",
        exact_product_confirmed=True,
        allow_modification=False,
        request_cutout=True,
    )
    assert no_cutout["ok"] is False
    assert "allow_modification" in no_cutout["error"]

    # Restricted Amazon CDN URL blocked
    amz_img = intake_authorized_product_media_v4(
        ws,
        product,
        image_url="https://m.media-amazon.com/images/I/61xyz.jpg",
        rights_status="authorized",
        rights_source="Amazon listing",
        exact_product_confirmed=True,
    )
    assert amz_img["ok"] is False
    assert "amazon" in amz_img["error"].lower()

    # Authorized upload succeeds
    ok_res = intake_authorized_product_media_v4(
        ws,
        product,
        file_bytes=_make_png_bytes(1080, 1080),
        filename="bose.png",
        rights_status="authorized",
        rights_source="Bose India press kit email",
        allow_modification=False,
        exact_product_confirmed=True,
        uploader=lambda *a, **k: {"secure_url": "https://res.cloudinary.com/demo/bose.png", "public_id": "bose"},
    )
    assert ok_res["ok"] is True
    assert ok_res["cutout_enabled"] is False
    assert ProductMedia.objects.filter(product=product, rights_status="authorized").exists()


def test_content_prep_gating_bilingual_drafts_quotas_and_duplicate_guard(intake_ctx):
    ws = intake_ctx["ws"]
    owner = intake_ctx["owner"]
    product = _complete_verified_product(intake_ctx)

    # Cannot prepare content before explicit product approval
    blocked = prepare_verified_product_content_v4(ws, product, actor=owner, send_telegram_preview=False)
    assert blocked["ok"] is False
    assert "approved" in blocked["error"].lower()

    # Explicit confirmation required
    no_confirm = approve_product_for_content_v4(ws, product, actor=owner, confirm=False)
    assert no_confirm["ok"] is False

    approved = approve_product_for_content_v4(ws, product, actor=owner, confirm=True)
    assert approved["ok"] is True
    product.refresh_from_db()
    assert product.status == Product.Status.APPROVED

    # Prepare Tamil & English drafts + image & music-only Reel jobs
    prep = prepare_verified_product_content_v4(ws, product, actor=owner, send_telegram_preview=False)
    assert prep["ok"] is True
    assert prep["approval_status"] == ContentDraft.ApprovalStatus.AWAITING_REVIEW
    assert prep["auto_approved"] is False
    assert prep["music_only"] is True
    assert len(prep["draft_ids"]) == 2
    assert len(prep["job_ids"]) == 2

    langs = set(ContentDraft.objects.filter(id__in=prep["draft_ids"]).values_list("language", flat=True))
    assert langs == {"en", "ta"}
    for draft in ContentDraft.objects.filter(id__in=prep["draft_ids"]):
        assert draft.approval_status == ContentDraft.ApprovalStatus.AWAITING_REVIEW
        assert draft.reel_narration == ""
        assert draft.affiliate_disclosure

    # Duplicate active render job guard
    dup_prep = prepare_verified_product_content_v4(ws, product, actor=owner, send_telegram_preview=False)
    assert dup_prep["ok"] is False
    assert dup_prep["duplicate_job"] is True


def test_all_10_onboarding_pipeline_stages(intake_ctx):
    ws = intake_ctx["ws"]
    assert len(ONBOARDING_STAGES_V4) == 10
    p = Product.objects.create(
        workspace=ws,
        network=intake_ctx["net"],
        title="Anker PowerCore 20000mAh Power Bank",
        merchant="Amazon India",
        category=Product.Category.ELECTRONICS,
        source_url="https://www.amazon.in/dp/B07S829LBX",
        affiliate_url="",
        current_price=Decimal("2999.00"),
    )

    assert get_onboarding_stage_v4(p, is_discovered_only=True)["stage"] == "discovered"
    assert get_onboarding_stage_v4(p)["stage"] == "affiliate_link_required"

    p.affiliate_url = "https://www.amazon.in/dp/B07S829LBX?tag=real-21"
    p.save(update_fields=["affiliate_url"])
    assert get_onboarding_stage_v4(p)["stage"] == "verification_required"

    meta = {"brand": "Anker", "model": "A1271", "identity_verified": True}
    p.description = "20000mAh high-capacity portable charger with PowerIQ fast charging."
    p.save(update_fields=["description"])
    assert get_onboarding_stage_v4(p, metadata=meta)["stage"] == "media_required"

    media_ok = {
        "ready_for_content": True,
        "rights_source": "Authorized brand press photo",
        "identity_verified": True,
        "allow_modification": True,
    }
    assert get_onboarding_stage_v4(p, metadata=meta, media_check=media_ok, exact_media_confirmed=True)["stage"] == "product_approval_required"
    assert get_onboarding_stage_v4(p, metadata=meta, media_check=media_ok, exact_media_confirmed=True, is_approved=True)["stage"] == "ready_for_content"
    assert get_onboarding_stage_v4(p, has_active_render_job=True)["stage"] == "rendering"
    assert get_onboarding_stage_v4(p, has_awaiting_draft=True)["stage"] == "awaiting_content_approval"
    assert get_onboarding_stage_v4(p, has_scheduled_post=True)["stage"] == "scheduled"
    assert get_onboarding_stage_v4(p, has_published_post=True)["stage"] == "published"

    ScheduledPost.objects.create(
        workspace=ws,
        product=p,
        scheduled_for=timezone.now(),
        idempotency_key=f"v4-stage-{p.id}",
        status=ScheduledPost.Status.READY,
    )
    PublishedPost.objects.create(
        workspace=ws,
        product=p,
        channel="instagram",
        platform_post_id="ig_v4_1",
        is_dry_run=False,
    )
    pipeline = build_onboarding_pipeline_v4(ws)
    assert pipeline["stage_counts"]["published"] == 1
    assert pipeline["items"][0]["stage"] == "published"


def test_telegram_commands_auth_rbac_and_webhook_secret(intake_ctx):
    ws = intake_ctx["ws"]
    owner = intake_ctx["owner"]
    editor = intake_ctx["editor"]
    viewer = intake_ctx["viewer"]
    outsider = intake_ctx["outsider"]

    # Unauthorized chat rejected
    unauth = handle_telegram_v4_command("999999", "/pending", resolve_dns=False)
    assert unauth["handled"] is False

    # Outsider from another workspace rejected
    cross = handle_telegram_v4_command("123456789", "/pending", actor_user=outsider, resolve_dns=False)
    assert cross["ok"] is False

    # Viewer cannot run /addproduct
    v_add = handle_telegram_v4_command(
        "123456789",
        "/addproduct https://www.amazon.in/dp/B09G9BL5CP?tag=real-21 | Sony XM5",
        actor_user=viewer,
        resolve_dns=False,
    )
    assert v_add["ok"] is False
    assert "editor" in v_add["reply"].lower()

    # Editor can add product and reply to recommendation
    e_add = handle_telegram_v4_command(
        "123456789",
        "/addproduct https://www.amazon.in/dp/B09G9BL5CP?tag=real-21 | Sony WH-1000XM5",
        actor_user=editor,
        resolve_dns=False,
    )
    assert e_add["ok"] is True
    short_id = e_add["product_id"][:8]

    # Reply-to-recommendation updates the matched product
    reply_res = handle_telegram_v4_command(
        "123456789",
        "https://www.amazon.in/dp/B09G9BL5CP?tag=updated-21",
        reply_to_text=f"Affiliate Link Required\nID: {short_id}\nReply with your link.",
        actor_user=editor,
        resolve_dns=False,
    )
    assert reply_res["ok"] is True
    assert reply_res["product_id"] == e_add["product_id"]

    # /pending and /status work for viewer
    assert handle_telegram_v4_command("123456789", "/pending", actor_user=viewer)["ok"] is True
    assert handle_telegram_v4_command("123456789", f"/status {short_id}", actor_user=viewer)["ok"] is True

    # Editor cannot /approve or /reject
    assert handle_telegram_v4_command("123456789", f"/approve {short_id} confirm", actor_user=editor)["ok"] is False
    assert handle_telegram_v4_command("123456789", f"/reject {short_id}", actor_user=editor)["ok"] is False

    # Owner /approve requires explicit confirm token
    assert handle_telegram_v4_command("123456789", f"/approve {short_id}", actor_user=owner)["ok"] is False

    # Owner /reject succeeds
    rej = handle_telegram_v4_command("123456789", f"/reject {short_id} Wrong variant", actor_user=owner)
    assert rej["ok"] is True

    # Webhook enforces secret token
    client = APIClient()
    with override_settings(TELEGRAM_WEBHOOK_SECRET="super-secret-v4"):
        bad_secret = client.post(
            "/api/v1/commerce/discovery/v2/telegram-webhook/",
            {"message": {"chat": {"id": 123456789}, "text": "/pending"}},
            format="json",
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="wrong",
        )
        assert bad_secret.status_code == 403

        with patch("apps.analytics.services.send_workspace_telegram_message", return_value=True):
            good_secret = client.post(
                "/api/v1/commerce/discovery/v2/telegram-webhook/",
                {"message": {"chat": {"id": 123456789}, "text": "/status"}},
                format="json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="super-secret-v4",
            )
        assert good_secret.status_code == 200
        assert good_secret.json()["ok"] is True


def test_link_amazon_shortlink_intake_expansion_and_diagnostics(intake_ctx):
    ws = intake_ctx["ws"]
    owner = intake_ctx["owner"]

    calls = []

    def fake_link_amazon_get(url, allow_redirects=True, stream=False, timeout=8, headers=None):
        assert allow_redirects is False
        calls.append(url)
        parsed = urlsplit(url)
        if (
            parsed.scheme.lower() == "https"
            and parsed.hostname
            and parsed.hostname.lower().removeprefix("www.") == "link.amazon"
            and parsed.path == "/xyz123"
        ):
            return _FakeResp(301, "https://www.amazon.in/dp/B09G9BL5CP?tag=ownerreal-21&linkCode=ll1")
        # Legitimate HTTP 200 non-redirect failure test case for unrecognized shortlink path
        return _FakeResp(200)

    # Test untagged shortlink resolution
    res_link_untagged = resolve_shortlink_safely("https://link.amazon/xyz123", resolve_dns=False, http_get=fake_link_amazon_get)
    assert res_link_untagged["ok"] is True
    assert res_link_untagged["is_shortlink"] is True

    # Test tagged shortlink resolution preserving tracking parameters
    res_link = resolve_shortlink_safely("https://link.amazon/xyz123?tag=ownerreal-21", resolve_dns=False, http_get=fake_link_amazon_get)
    assert res_link["ok"] is True
    assert res_link["is_shortlink"] is True
    assert res_link["asin"] == "B09G9BL5CP"
    assert "tag" in res_link["tracking_params_present"]
    assert res_link["resolved_url"].startswith("https://www.amazon.in/dp/B09G9BL5CP")

    # Test legitimate HTTP 200 non-redirect failure case
    res_fail = resolve_shortlink_safely("https://link.amazon/invalidpath", resolve_dns=False, http_get=fake_link_amazon_get)
    assert res_fail["ok"] is False

    stale_prod = Product.objects.create(
        workspace=ws,
        network=intake_ctx["net"],
        title="Unverified product — title required",
        merchant="Link",
        category=Product.Category.ELECTRONICS,
        source_url="https://link.amazon/xyz123",
        affiliate_url="https://link.amazon/xyz123",
        external_sku="",
        status=Product.Status.PAUSED,
    )

    intake_res = intake_affiliate_link_v4(
        ws,
        "https://link.amazon/xyz123?tag=ownerreal-21",
        title="Realme Narzo 70 Pro 5G",
        brand="Realme",
        model="Narzo 70 Pro",
        specifications="MediaTek Dimensity 7050, 120Hz AMOLED display, 50MP Sony IMX890 camera.",
        actor=owner,
        resolve_dns=False,
        http_get=fake_link_amazon_get,
        notify_telegram=False,
    )
    assert intake_res["ok"] is True
    assert intake_res["duplicate_detected"] is True or intake_res["reprocessed_unverified"] is True
    assert intake_res["asin"] == "B09G9BL5CP"

    product = Product.objects.get(id=intake_res["product_id"])
    assert product.external_sku == "B09G9BL5CP"
    assert product.status == Product.Status.DRAFT

    with patch("apps.commerce.intake_v4.resolve_shortlink_safely", return_value=res_link):
        tg_res = handle_telegram_v4_command(
            "123456789",
            "/addproduct https://link.amazon/xyz123 | Realme Narzo 70 Pro",
            actor_user=owner,
            resolve_dns=False,
            http_get=fake_link_amazon_get,
        )
    assert tg_res["handled"] is True
    assert tg_res["ok"] is True
    assert "Realme Narzo 70 Pro" in tg_res["reply"]
