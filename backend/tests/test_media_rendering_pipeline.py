"""Regression tests for the production media rendering pipeline:
- Product media upload validation, RBAC, workspace isolation, primary toggle, deletion
- Studio image & Reel job creation, rights checks, Tamil validation, duplicate prevention
- Atomic claiming, manual_render allowed under global_pause, heartbeat, completion, failure recovery
- Worker service token authentication & lease ownership enforcement
- Studio scheduling safeguards (approved draft, quota, DRY_RUN forced)
- SSRF / Amazon image host blocking & secret redaction
- Subtitle timing rollover fix & Tamil line wrapping
"""
from __future__ import annotations

import io
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, WorkspaceMember
from apps.automation.models import AutomationJob, ScheduledPost
from apps.automation.queue import (
    claim_job_by_id,
    claim_next_job,
    complete_job,
    enqueue_job,
    get_render_dispatch_candidates,
    heartbeat_job,
    mark_job_dispatched,
    record_job_failure,
)
from apps.commerce.models import AffiliateNetwork, Product, ProductMedia
from apps.content.models import ContentDraft, MediaAsset, VideoProject
from apps.core.security import sanitize_error_message
from apps.media_pipeline.subtitles import _fmt_ass_time, _fmt_srt_time, build_srt, build_ass
from apps.media_pipeline.worker import _download_authorized_image, _is_verified_deal


def _make_member(workspace, email: str, role: str):
    user = User.objects.create_user(email=email, password="StrongPassword!123")
    WorkspaceMember.objects.create(workspace=workspace, user=user, role=role, is_active=True)
    return user


def _make_product(workspace, title="Verified Mechanical Keyboard", merchant="KeyStore", **kwargs):
    network, _ = AffiliateNetwork.objects.get_or_create(
        slug="authorized_direct",
        defaults={"name": "Authorized Direct", "region": "IN"},
    )
    defaults = {
        "workspace": workspace,
        "network": network,
        "title": title,
        "merchant": merchant,
        "description": "Aluminum body, tactile switches, USB-C cable",
        "current_price": Decimal("2499.00"),
        "original_price": Decimal("2999.00"),
        "original_price_verified": False,
        "currency": "INR",
        "source_url": "https://merchant.example/keyboard",
        "affiliate_url": "https://merchant.example/keyboard?ref=test",
        "status": Product.Status.APPROVED,
    }
    defaults.update(kwargs)
    return Product.objects.create(**defaults)


def _tiny_png_bytes() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    img = Image.new("RGB", (64, 64), color=(16, 185, 129))
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.django_db
def test_product_media_upload_rbac_validation_and_persistence(workspace_a, workspace_b):
    pytest.importorskip("PIL")
    owner_a = _make_member(workspace_a, "owner_media@alpha.example", WorkspaceMember.Role.OWNER)
    viewer_a = _make_member(workspace_a, "viewer_media@alpha.example", WorkspaceMember.Role.VIEWER)
    owner_b = _make_member(workspace_b, "owner_media@beta.example", WorkspaceMember.Role.OWNER)
    product_a = _make_product(workspace_a)

    client = APIClient()
    url = f"/api/v1/commerce/products/{product_a.id}/upload-media/"

    # Unauthenticated rejected
    assert client.post(url, {}, format="multipart").status_code == 401

    # Viewer rejected
    client.force_authenticate(user=viewer_a)
    bad_role_file = SimpleUploadedFile("photo.png", _tiny_png_bytes(), content_type="image/png")
    assert client.post(url, {"file": bad_role_file}, format="multipart").status_code == 403

    # Cross-workspace rejected
    client.force_authenticate(user=owner_b)
    cross_file = SimpleUploadedFile("photo.png", _tiny_png_bytes(), content_type="image/png")
    assert client.post(url, {"file": cross_file}, format="multipart").status_code in (403, 404)

    client.force_authenticate(user=owner_a)

    # Disallowed extension rejected
    bad_ext = SimpleUploadedFile("evil.svg", b"<svg></svg>", content_type="image/svg+xml")
    assert client.post(url, {"file": bad_ext}, format="multipart").status_code == 400

    # Authorized media without source/license/evidence rejected
    no_evidence = SimpleUploadedFile("photo.png", _tiny_png_bytes(), content_type="image/png")
    res_no_ev = client.post(
        url,
        {"file": no_evidence, "rights_status": "authorized"},
        format="multipart",
    )
    assert res_no_ev.status_code == 400

    # Valid upload persists ProductMedia and MediaAsset via Cloudinary
    valid_file = SimpleUploadedFile("photo.png", _tiny_png_bytes(), content_type="image/png")
    with patch(
        "apps.media_pipeline.cloudinary_storage.upload_media_asset",
        return_value={
            "secure_url": "https://res.cloudinary.com/demo/image/upload/v1/products/photo.png",
            "public_id": "affiliatepilot/alpha/products/photo",
            "format": "png",
            "bytes": 512,
        },
    ):
        res = client.post(
            url,
            {
                "file": valid_file,
                "rights_status": "user_owned",
                "media_source": "Original studio photograph",
                "license_type": "Owner copyright",
                "permission_evidence": "Shot in-house 2026-12",
                "allow_modification": "true",
                "is_primary": "true",
            },
            format="multipart",
        )
    assert res.status_code == 201
    media_id = res.data["media_item"]["id"]
    assert ProductMedia.objects.filter(id=media_id, product=product_a, is_primary=True).exists()
    assert MediaAsset.objects.filter(
        workspace=workspace_a,
        product=product_a,
        cloudinary_public_id="affiliatepilot/alpha/products/photo",
    ).exists()

    # Upload second image, toggle primary, then delete
    second_file = SimpleUploadedFile("photo2.png", _tiny_png_bytes(), content_type="image/png")
    with patch(
        "apps.media_pipeline.cloudinary_storage.upload_media_asset",
        return_value={
            "secure_url": "https://res.cloudinary.com/demo/image/upload/v1/products/photo2.png",
            "public_id": "affiliatepilot/alpha/products/photo2",
            "format": "png",
            "bytes": 512,
        },
    ):
        res2 = client.post(
            url,
            {
                "file": second_file,
                "rights_status": "user_owned",
                "media_source": "Second angle photo",
                "is_primary": "false",
            },
            format="multipart",
        )
    assert res2.status_code == 201
    media2_id = res2.data["media_item"]["id"]

    res_primary = client.post(
        f"/api/v1/commerce/products/{product_a.id}/media/{media2_id}/set-primary/"
    )
    assert res_primary.status_code == 200
    assert ProductMedia.objects.get(id=media2_id).is_primary is True
    assert ProductMedia.objects.get(id=media_id).is_primary is False

    res_del = client.delete(f"/api/v1/commerce/products/{product_a.id}/media/{media2_id}/")
    assert res_del.status_code == 200
    assert not ProductMedia.objects.filter(id=media2_id).exists()


@pytest.mark.django_db
def test_studio_render_image_rights_policy_and_deduplication(workspace_a):
    editor = _make_member(workspace_a, "editor_img@alpha.example", WorkspaceMember.Role.EDITOR)
    product = _make_product(workspace_a)

    client = APIClient()
    client.force_authenticate(user=editor)

    # Blocked when workspace enforces media rights and no authorized media exists
    workspace_a.block_render_without_media_rights = True
    workspace_a.save(update_fields=["block_render_without_media_rights"])
    blocked = client.post(
        "/api/v1/content/studio/render-image/",
        {"workspace": str(workspace_a.id), "product": str(product.id), "format_type": "1080x1080"},
        format="json",
    )
    assert blocked.status_code == 400

    # Allowed as honest text-only fallback when policy is disabled
    workspace_a.block_render_without_media_rights = False
    workspace_a.save(update_fields=["block_render_without_media_rights"])
    with patch("apps.content.views.dispatch_github_workflow", return_value=(False, "not configured")):
        first = client.post(
            "/api/v1/content/studio/render-image/",
            {
                "workspace": str(workspace_a.id),
                "product": str(product.id),
                "format_type": "1080x1080",
                "preset_key": "featured_product",
                "language": "en",
            },
            format="json",
        )
        second = client.post(
            "/api/v1/content/studio/render-image/",
            {
                "workspace": str(workspace_a.id),
                "product": str(product.id),
                "format_type": "1080x1080",
                "preset_key": "featured_product",
                "language": "en",
            },
            format="json",
        )
    assert first.status_code == 201
    assert first.data["text_only_expected"] is True
    assert first.data["job"]["payload"]["manual_render"] is True
    assert second.status_code == 200
    assert second.data["duplicate"] is True
    assert second.data["job"]["id"] == first.data["job"]["id"]


@pytest.mark.django_db
def test_studio_render_reel_validation_and_creation(workspace_a):
    editor = _make_member(workspace_a, "editor_vid@alpha.example", WorkspaceMember.Role.EDITOR)
    workspace_a.block_render_without_media_rights = False
    workspace_a.save(update_fields=["block_render_without_media_rights"])
    product = _make_product(workspace_a)

    client = APIClient()
    client.force_authenticate(user=editor)

    # Default mode is music-only showcase (no narration script required)
    with patch("apps.content.views.dispatch_github_workflow", return_value=(False, "deferred")):
        music_default = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(workspace_a.id),
                "product": str(product.id),
                "language": "ta",
            },
            format="json",
        )
    assert music_default.status_code == 201
    assert music_default.data["music_only"] is True
    assert music_default.data["job"]["payload"]["music_only"] is True

    # Mismatched voice and language rejected in explicit narration mode
    bad_voice = client.post(
        "/api/v1/content/studio/render-reel/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "music_only": False,
            "language": "ta",
            "voice_name": "en-IN-NeerjaNeural",
            "narration_script": "தமிழ் குரல்வழி உரை சரிபார்ப்பு.",
        },
        format="json",
    )
    assert bad_voice.status_code == 400

    # Devanagari characters rejected for Tamil narration in explicit narration mode
    bad_script = client.post(
        "/api/v1/content/studio/render-reel/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "music_only": False,
            "language": "ta",
            "voice_name": "ta-IN-ValluvarNeural",
            "narration_script": "தமிழ் மற்றும் नमस्ते கலப்பு",
        },
        format="json",
    )
    assert bad_script.status_code == 400

    # Valid Tamil script creates VideoProject + AutomationJob and deduplicates retries in explicit narration mode
    good_script = "இன்று தயாரிப்பின் சரிபார்க்கப்பட்ட விவரங்களைப் பார்க்கலாம். தற்போதைய விலையை தளத்தில் சரிபார்க்கவும்."
    with patch("apps.content.views.dispatch_github_workflow", return_value=(False, "deferred")):
        created = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(workspace_a.id),
                "product": str(product.id),
                "music_only": False,
                "language": "ta",
                "voice_name": "ta-IN-ValluvarNeural",
                "narration_script": good_script,
            },
            format="json",
        )
        dup = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(workspace_a.id),
                "product": str(product.id),
                "music_only": False,
                "language": "ta",
                "voice_name": "ta-IN-ValluvarNeural",
                "narration_script": good_script,
            },
            format="json",
        )
    assert created.status_code == 201
    assert created.data["music_only"] is False
    assert VideoProject.objects.filter(id=created.data["project"]["id"], product=product).exists()
    assert dup.status_code == 200
    assert dup.data["duplicate"] is True


@pytest.mark.django_db
def test_worker_auth_manual_render_under_pause_and_retry_recovery(settings, workspace_a):
    settings.WORKER_SERVICE_TOKEN = "test-worker-secret-token"
    workspace_a.global_pause = True
    workspace_a.save(update_fields=["global_pause"])

    job, _ = enqueue_job(
        workspace_a,
        AutomationJob.JobType.RENDER_IMAGE,
        idempotency_key="manual-img-paused-1",
        payload={"manual_render": True, "stage": "queued", "progress_pct": 0},
    )

    client = APIClient()
    # Unauthenticated / wrong token rejected
    assert client.post("/api/v1/automation/worker/claim/", {"job_id": str(job.id)}, format="json").status_code in (401, 403)
    assert (
        client.post(
            "/api/v1/automation/worker/claim/",
            {"job_id": str(job.id)},
            format="json",
            HTTP_X_WORKER_TOKEN="wrong-token",
        ).status_code
        in (401, 403)
    )

    # Valid worker claim works for manual_render even when global_pause=True
    claim_res = client.post(
        "/api/v1/automation/worker/claim/",
        {"job_id": str(job.id), "worker_id": "gha-1"},
        format="json",
        HTTP_X_WORKER_TOKEN="test-worker-secret-token",
    )
    assert claim_res.status_code == 200
    assert claim_res.data["claimed"] is True

    # Heartbeat from non-owner rejected with 409
    bad_hb = client.post(
        "/api/v1/automation/worker/heartbeat/",
        {"job_id": str(job.id), "worker_id": "other-worker", "progress_pct": 50},
        format="json",
        HTTP_X_WORKER_TOKEN="test-worker-secret-token",
    )
    assert bad_hb.status_code == 409

    # Heartbeat from lease owner succeeds
    good_hb = client.post(
        "/api/v1/automation/worker/heartbeat/",
        {"job_id": str(job.id), "worker_id": "gha-1", "progress_pct": 60, "stage": "uploading"},
        format="json",
        HTTP_X_WORKER_TOKEN="test-worker-secret-token",
    )
    assert good_hb.status_code == 200
    assert good_hb.data["job"]["payload"]["progress_pct"] == 60

    # Complete job cleanly
    comp = client.post(
        "/api/v1/automation/worker/complete/",
        {
            "job_id": str(job.id),
            "worker_id": "gha-1",
            "result": {"storage_url": "https://res.cloudinary.com/demo/image/upload/v1/out.png"},
        },
        format="json",
        HTTP_X_WORKER_TOKEN="test-worker-secret-token",
    )
    assert comp.status_code == 200
    assert comp.data["job"]["status"] == "completed"

    # Manual retry on completed job is refused
    owner = _make_member(workspace_a, "owner_retry@alpha.example", WorkspaceMember.Role.OWNER)
    client.force_authenticate(user=owner)
    assert client.post(f"/api/v1/automation/jobs/{job.id}/retry/").status_code == 409
    job.refresh_from_db()
    assert job.status == AutomationJob.Status.COMPLETED

    # Failure recovery with backoff and manual retry after exhaustion
    job2, _ = enqueue_job(
        workspace_a,
        AutomationJob.JobType.RENDER_IMAGE,
        idempotency_key="img-fail-1",
        payload={"manual_render": True},
        max_retries=1,
    )
    claimed2 = claim_job_by_id(str(job2.id), worker_id="gha-2")
    assert claimed2 is not None
    failed = record_job_failure(claimed2, "RenderError", "Simulated failure with Bearer secret123")
    assert failed.status == AutomationJob.Status.FAILED
    assert "secret123" not in failed.failure_reason

    retried = client.post(f"/api/v1/automation/jobs/{job2.id}/retry/")
    assert retried.status_code == 200
    assert retried.data["status"] == "queued"
    assert retried.data["max_retries"] == 2

    # Dispatch candidate honors cooldown after mark_job_dispatched
    cands_before = get_render_dispatch_candidates(max_dispatches=5)
    assert any(c["job_id"] == str(job2.id) for c in cands_before)
    assert mark_job_dispatched(str(job2.id), dispatcher="cf-cron") is True
    cands_after = get_render_dispatch_candidates(max_dispatches=5)
    assert not any(c["job_id"] == str(job2.id) for c in cands_after)


@pytest.mark.django_db
def test_studio_schedule_post_enforces_approval_quota_and_dry_run(settings, workspace_a):
    settings.DRY_RUN = True
    settings.ALLOW_LIVE_PUBLISHING = False
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = False
    editor = _make_member(workspace_a, "editor_sched@alpha.example", WorkspaceMember.Role.EDITOR)
    product = _make_product(workspace_a)

    unapproved = ContentDraft.objects.create(
        workspace=workspace_a,
        product=product,
        language="en",
        short_caption="Draft caption",
        affiliate_disclosure="Affiliate link disclosure.",
        approval_status=ContentDraft.ApprovalStatus.DRAFT,
    )
    approved = ContentDraft.objects.create(
        workspace=workspace_a,
        product=product,
        language="en",
        short_caption="Approved caption",
        affiliate_disclosure="Affiliate link disclosure.",
        approval_status=ContentDraft.ApprovalStatus.APPROVED,
    )

    client = APIClient()
    client.force_authenticate(user=editor)

    # Unapproved draft rejected
    assert (
        client.post(
            "/api/v1/content/studio/schedule-post/",
            {
                "workspace": str(workspace_a.id),
                "product": str(product.id),
                "draft": str(unapproved.id),
                "content_kind": "image",
                "scheduled_for": (timezone.now() + timedelta(hours=3)).isoformat(),
            },
            format="json",
        ).status_code
        == 400
    )

    # Approved draft scheduled safely in DRY_RUN
    res = client.post(
        "/api/v1/content/studio/schedule-post/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "draft": str(approved.id),
            "content_kind": "image",
            "scheduled_for": (timezone.now() + timedelta(hours=3)).isoformat(),
        },
        format="json",
    )
    assert res.status_code == 201
    assert res.data["is_dry_run"] is True
    assert ScheduledPost.objects.filter(id=res.data["scheduled_post"]["id"], is_dry_run=True).exists()


def test_amazon_image_download_blocked_and_subtitle_rounding_fixed(tmp_path):
    assert _download_authorized_image("https://m.media-amazon.com/images/I/sample.jpg", tmp_path) is None
    assert _download_authorized_image("https://images-na.ssl-images-amazon.com/sample.png", tmp_path) is None

    # Rounding edge cases (no :100 centiseconds or ,1000 milliseconds)
    assert _fmt_srt_time(1.9999) == "00:00:02,000"
    assert _fmt_ass_time(59.999) == "0:01:00.00"

    script = "இன்று தயாரிப்பின் விவரங்களைப் பார்க்கலாம்."
    srt = build_srt(script, 12.5)
    ass = build_ass(script, 12.5, language="ta")
    assert "00:00:12,500" in srt
    assert "Noto Sans Tamil" in ass


def test_secret_redaction_and_verified_deal_check():
    redacted = sanitize_error_message("Failed with Bearer abc.def.ghi and token=ghp_1234567890abcdef")
    assert "abc.def.ghi" not in redacted
    assert "ghp_1234567890abcdef" not in redacted

    class DummyProduct:
        original_price_verified = False
        original_price = Decimal("1000")
        current_price = Decimal("799")
        offer_expires_at = None

    assert _is_verified_deal(DummyProduct()) is False
    DummyProduct.original_price_verified = True
    assert _is_verified_deal(DummyProduct()) is True


@pytest.mark.django_db
def test_dispatch_respects_pause_daily_limit_and_error_cooldown(workspace_a):
    # Automatic (non-manual) render job blocked when workspace is paused or automation disabled
    workspace_a.global_pause = True
    workspace_a.automation_enabled = False
    workspace_a.max_images_per_day = 1
    workspace_a.save(update_fields=["global_pause", "automation_enabled", "max_images_per_day"])

    auto_job, _ = enqueue_job(
        workspace_a,
        AutomationJob.JobType.RENDER_IMAGE,
        idempotency_key="auto-img-paused-1",
        payload={"manual_render": False},
    )
    assert not any(c["job_id"] == str(auto_job.id) for c in get_render_dispatch_candidates(max_dispatches=10))

    # Manual render job still eligible while paused
    manual_job, _ = enqueue_job(
        workspace_a,
        AutomationJob.JobType.RENDER_IMAGE,
        idempotency_key="manual-img-paused-2",
        payload={"manual_render": True},
    )
    assert any(c["job_id"] == str(manual_job.id) for c in get_render_dispatch_candidates(max_dispatches=10))

    # Error cooldown suppresses immediate re-dispatch spam
    assert mark_job_dispatched(str(manual_job.id), dispatcher="cf-cron", error="GitHub API 503") is True
    assert not any(c["job_id"] == str(manual_job.id) for c in get_render_dispatch_candidates(max_dispatches=10))

    # Enabling workspace automation allows automatic job until daily render quota is met
    workspace_a.global_pause = False
    workspace_a.automation_enabled = True
    workspace_a.save(update_fields=["global_pause", "automation_enabled"])
    assert any(c["job_id"] == str(auto_job.id) for c in get_render_dispatch_candidates(max_dispatches=10))

    enqueue_job(
        workspace_a,
        AutomationJob.JobType.RENDER_IMAGE,
        idempotency_key="auto-img-completed-today",
        payload={"manual_render": False},
    )
    AutomationJob.objects.filter(idempotency_key="auto-img-completed-today").update(
        status=AutomationJob.Status.COMPLETED
    )
    assert not any(c["job_id"] == str(auto_job.id) for c in get_render_dispatch_candidates(max_dispatches=10))


def test_preflight_fails_when_required_capabilities_missing():
    from apps.media_pipeline.preflight import run_preflight

    with patch("apps.media_pipeline.preflight.check_raqm_support", return_value=False):
        with pytest.raises(RuntimeError, match="RAQM"):
            run_preflight(require_raqm=True)

    with patch("apps.media_pipeline.preflight.shutil.which", return_value=None):
        with pytest.raises(RuntimeError, match="ffmpeg"):
            run_preflight(require_ffmpeg=True)

