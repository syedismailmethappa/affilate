"""Regression tests for atomic cinematic Reel queuing, bounded idempotency keys, and orphan recovery."""
from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.accounts.models import Workspace, WorkspaceMember
from apps.automation.models import AutomationJob
from apps.automation.queue import MAX_IDEMPOTENCY_KEY_LENGTH, build_bounded_idempotency_key
from apps.commerce.models import AffiliateNetwork, Product, ProductMedia
from apps.content.models import MediaAsset, VideoProject

User = get_user_model()
pytestmark = pytest.mark.django_db


@pytest.fixture
def reel_ctx():
    owner = User.objects.create_user(email="owner-reel@example.com", password="pw")
    editor = User.objects.create_user(email="editor-reel@example.com", password="pw")
    viewer = User.objects.create_user(email="viewer-reel@example.com", password="pw")
    outsider = User.objects.create_user(email="outsider-reel@example.com", password="pw")

    ws = Workspace.objects.create(
        name="Reel Queue WS",
        slug="reel-queue-ws",
        owner=owner,
        automation_enabled=True,
        global_pause=False,
        block_render_without_media_rights=True,
    )
    other_ws = Workspace.objects.create(
        name="Other Reel WS",
        slug="other-reel-ws",
        owner=outsider,
        automation_enabled=True,
        global_pause=False,
    )

    WorkspaceMember.objects.create(workspace=ws, user=owner, role=WorkspaceMember.Role.OWNER, is_active=True)
    WorkspaceMember.objects.create(workspace=ws, user=editor, role=WorkspaceMember.Role.EDITOR, is_active=True)
    WorkspaceMember.objects.create(workspace=ws, user=viewer, role=WorkspaceMember.Role.VIEWER, is_active=True)
    WorkspaceMember.objects.create(workspace=other_ws, user=outsider, role=WorkspaceMember.Role.OWNER, is_active=True)

    net, _ = AffiliateNetwork.objects.get_or_create(slug="amazon", defaults={"name": "Amazon India"})
    product = Product.objects.create(
        workspace=ws,
        network=net,
        external_sku="B0D1REALME",
        title="Realme Buds T310 True Wireless Earbuds",
        merchant="Amazon India",
        category=Product.Category.ELECTRONICS,
        current_price=Decimal("2199.00"),
        source_url="https://www.amazon.in/dp/B0D1REALME",
        affiliate_url="https://www.amazon.in/dp/B0D1REALME?tag=test-21",
        status=Product.Status.APPROVED,
    )
    ProductMedia.objects.create(
        product=product,
        image_url="https://res.cloudinary.com/demo/image/upload/v1/realme-buds-t310.jpg",
        rights_status=ProductMedia.RightsStatus.USER_OWNED,
        rights_source="Owner product photography",
        allow_modification=True,
        is_primary=True,
    )

    unverified_product = Product.objects.create(
        workspace=ws,
        network=net,
        external_sku="B0NOMEDIA",
        title="Product Without Authorized Media",
        merchant="Amazon India",
        category=Product.Category.ELECTRONICS,
        current_price=Decimal("1499.00"),
        source_url="https://www.amazon.in/dp/B0NOMEDIA",
        affiliate_url="https://www.amazon.in/dp/B0NOMEDIA?tag=test-21",
        status=Product.Status.APPROVED,
    )

    track = MediaAsset.objects.create(
        workspace=ws,
        product=None,
        asset_type=MediaAsset.AssetType.AUDIO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/licensed-track.mp3",
        codec_info={"kind": "music_track", "commercial_use_allowed": True, "style": "upbeat_tech"},
    )

    client = APIClient()
    client.force_authenticate(user=editor)

    return {
        "owner": owner,
        "editor": editor,
        "viewer": viewer,
        "outsider": outsider,
        "ws": ws,
        "other_ws": other_ws,
        "net": net,
        "product": product,
        "unverified_product": unverified_product,
        "track": track,
        "client": client,
    }


def test_build_bounded_idempotency_key_never_exceeds_varchar_180():
    long_dedupe = (
        "render_video:11111111-1111-1111-1111-111111111111:"
        "22222222-2222-2222-2222-222222222222:music:ta:"
        "premium_motion_v3:electronics_spotlight:abcdef123456:fedcba654321:"
        "futuristic_electronic:33333333-3333-3333-3333-333333333333:"
        "cinematic_parallax_zoom_showcase:20:electronics_spotlight"
    )
    assert len(long_dedupe) > MAX_IDEMPOTENCY_KEY_LENGTH

    key_a = build_bounded_idempotency_key("render_video", long_dedupe, nonce="aabbccddeeff")
    key_b = build_bounded_idempotency_key("render_video", long_dedupe, nonce="112233445566")
    assert len(key_a) <= MAX_IDEMPOTENCY_KEY_LENGTH
    assert len(key_b) <= MAX_IDEMPOTENCY_KEY_LENGTH
    assert key_a.startswith("render_video:")
    assert key_a != key_b

    short_key = build_bounded_idempotency_key("render_image", "render_image:ws:prod:1080x1080", nonce="abc123")
    assert short_key == "render_image:ws:prod:1080x1080:abc123"


def test_render_reel_creates_project_and_job_with_bounded_key(reel_ctx):
    client = reel_ctx["client"]
    ws = reel_ctx["ws"]
    product = reel_ctx["product"]
    track = reel_ctx["track"]

    with patch("apps.content.views.dispatch_github_workflow", return_value=(False, "disabled_in_test")):
        resp = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(ws.id),
                "product": str(product.id),
                "language": "ta",
                "music_only": True,
                "music_style": "upbeat_tech",
                "music_track_id": str(track.id),
                "animation_style": "cinematic_zoom",
                "duration_target_seconds": 20,
                "preset_key": "electronics_spotlight",
                "template_id": "electronics_spotlight",
                "background_config": {"mode": "gradient", "preset_id": "obsidian_indigo"},
                "motion_config": {"mode": "hero_zoom", "style": "cinematic_zoom"},
            },
            format="json",
        )

    assert resp.status_code == 201, resp.data
    assert resp.data["duplicate"] is False
    project_id = resp.data["project"]["id"]
    job_id = resp.data["job"]["id"]

    project = VideoProject.objects.get(id=project_id)
    job = AutomationJob.objects.get(id=job_id)

    assert project.workspace_id == ws.id
    assert project.product_id == product.id
    assert project.render_status == VideoProject.RenderStatus.PENDING
    assert job.workspace_id == ws.id
    assert job.job_type == AutomationJob.JobType.RENDER_VIDEO
    assert job.status == AutomationJob.Status.QUEUED
    assert len(job.idempotency_key) <= MAX_IDEMPOTENCY_KEY_LENGTH
    assert job.payload["project_id"] == str(project.id)
    assert job.payload["product_id"] == str(product.id)
    assert job.payload["music_only"] is True
    assert str(track.id) in job.payload["dedupe_key"]


def test_render_reel_rolls_back_project_when_enqueue_fails(reel_ctx):
    client = reel_ctx["client"]
    ws = reel_ctx["ws"]
    product = reel_ctx["product"]

    with patch("apps.content.views.enqueue_job", side_effect=RuntimeError("simulated DB failure")):
        resp = client.post(
            "/api/v1/content/studio/render-reel/",
            {
                "workspace": str(ws.id),
                "product": str(product.id),
                "language": "en",
                "music_only": True,
                "preset_key": "electronics_spotlight",
                "template_id": "electronics_spotlight",
            },
            format="json",
        )

    assert resp.status_code == 500
    assert "Unable to queue Reel render job" in resp.data["detail"]
    assert VideoProject.objects.filter(workspace=ws, product=product).count() == 0
    assert AutomationJob.objects.filter(workspace=ws, job_type=AutomationJob.JobType.RENDER_VIDEO).count() == 0


def test_render_reel_prevents_duplicate_active_jobs_and_projects(reel_ctx):
    client = reel_ctx["client"]
    ws = reel_ctx["ws"]
    product = reel_ctx["product"]
    payload = {
        "workspace": str(ws.id),
        "product": str(product.id),
        "language": "en",
        "music_only": True,
        "music_style": "auto",
        "animation_style": "cinematic_zoom",
        "duration_target_seconds": 20,
        "preset_key": "electronics_spotlight",
        "template_id": "electronics_spotlight",
    }

    with patch("apps.content.views.dispatch_github_workflow", return_value=(False, "disabled")):
        first = client.post("/api/v1/content/studio/render-reel/", payload, format="json")
        second = client.post("/api/v1/content/studio/render-reel/", payload, format="json")

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.data["duplicate"] is True
    assert VideoProject.objects.filter(workspace=ws, product=product).count() == 1
    assert AutomationJob.objects.filter(workspace=ws, job_type=AutomationJob.JobType.RENDER_VIDEO).count() == 1


def test_render_reel_blocks_missing_media_rights_without_orphan_project(reel_ctx):
    client = reel_ctx["client"]
    ws = reel_ctx["ws"]
    unverified = reel_ctx["unverified_product"]

    resp = client.post(
        "/api/v1/content/studio/render-reel/",
        {
            "workspace": str(ws.id),
            "product": str(unverified.id),
            "language": "en",
            "music_only": True,
        },
        format="json",
    )

    assert resp.status_code == 400
    assert VideoProject.objects.filter(workspace=ws, product=unverified).count() == 0


def test_recover_pending_reels_dedupes_five_orphans_and_is_idempotent(reel_ctx):
    client = reel_ctx["client"]
    ws = reel_ctx["ws"]
    product = reel_ctx["product"]

    orphans = [
        VideoProject.objects.create(
            workspace=ws,
            product=product,
            language="en",
            voice_name=VideoProject.Voice.EN_NEERJA,
            narration_script="",
            normalized_script="",
            duration_target_seconds=20,
            render_status=VideoProject.RenderStatus.PENDING,
        )
        for _ in range(5)
    ]
    newest_orphan = orphans[-1]

    with patch("apps.content.views.dispatch_github_workflow", return_value=(False, "disabled")):
        resp = client.post(
            "/api/v1/content/studio/recover-pending-reels/",
            {"workspace": str(ws.id)},
            format="json",
        )
        repeat = client.post(
            "/api/v1/content/studio/recover-pending-reels/",
            {"workspace": str(ws.id)},
            format="json",
        )

    assert resp.status_code == 200, resp.data
    assert resp.data["recovered_count"] == 1
    assert resp.data["duplicate_orphans_marked"] == 4
    assert resp.data["blocked_count"] == 0

    jobs = AutomationJob.objects.filter(workspace=ws, job_type=AutomationJob.JobType.RENDER_VIDEO)
    assert jobs.count() == 1
    job = jobs.first()
    assert job.payload["project_id"] == str(newest_orphan.id)
    assert job.payload["product_id"] == str(product.id)
    assert len(job.idempotency_key) <= MAX_IDEMPOTENCY_KEY_LENGTH

    newest_orphan.refresh_from_db()
    assert newest_orphan.render_status == VideoProject.RenderStatus.PENDING
    for dup in orphans[:-1]:
        dup.refresh_from_db()
        assert dup.render_status == VideoProject.RenderStatus.FAILED
        assert "Superseded duplicate orphaned pending project" in dup.error_reason

    assert repeat.status_code == 200
    assert repeat.data["recovered_count"] == 0
    assert repeat.data["skipped_with_active_job"] == 1
    assert AutomationJob.objects.filter(workspace=ws, job_type=AutomationJob.JobType.RENDER_VIDEO).count() == 1


def test_render_reel_and_recovery_enforce_rbac_and_workspace_isolation(reel_ctx):
    ws = reel_ctx["ws"]
    product = reel_ctx["product"]

    viewer_client = APIClient()
    viewer_client.force_authenticate(user=reel_ctx["viewer"])
    assert (
        viewer_client.post(
            "/api/v1/content/studio/render-reel/",
            {"workspace": str(ws.id), "product": str(product.id), "language": "en", "music_only": True},
            format="json",
        ).status_code
        == 403
    )
    assert (
        viewer_client.post(
            "/api/v1/content/studio/recover-pending-reels/",
            {"workspace": str(ws.id)},
            format="json",
        ).status_code
        == 403
    )

    outsider_client = APIClient()
    outsider_client.force_authenticate(user=reel_ctx["outsider"])
    assert (
        outsider_client.post(
            "/api/v1/content/studio/recover-pending-reels/",
            {"workspace": str(ws.id)},
            format="json",
        ).status_code
        == 403
    )
