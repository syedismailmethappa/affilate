"""End-to-end regression tests for ContentDraft persistence, review workflow, RBAC, and IST scheduling."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, User, WorkspaceMember
from apps.automation.models import AutomationJob, ScheduledPost
from apps.commerce.models import Product
from apps.content.models import ContentDraft, MediaAsset

IST = ZoneInfo("Asia/Kolkata")


def _auth_client(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _make_product(workspace, network, title="Verified Tech Earbuds"):
    return Product.objects.create(
        workspace=workspace,
        network=network,
        title=title,
        merchant="Flipkart",
        category="electronics",
        description="Active noise cancellation, USB-C fast charging, 30h battery.",
        current_price="2499.00",
        original_price="2999.00",
        source_url="https://example.com/earbuds",
        affiliate_url="https://example.com/earbuds?tag=demo",
        status=Product.Status.APPROVED,
    )


def _make_asset(workspace, product, asset_type=MediaAsset.AssetType.IMAGE):
    url = (
        "https://res.cloudinary.com/demo/video/upload/v1/reel.mp4"
        if asset_type == MediaAsset.AssetType.VIDEO
        else "https://res.cloudinary.com/demo/image/upload/v1/promo.png"
    )
    return MediaAsset.objects.create(
        workspace=workspace,
        product=product,
        asset_type=asset_type,
        storage_url=url,
        cloudinary_public_id=f"demo/{product.id}-{asset_type}",
        width=1080,
        height=1920 if asset_type == MediaAsset.AssetType.VIDEO else 1080,
        duration_seconds=20.0 if asset_type == MediaAsset.AssetType.VIDEO else None,
        verified_by_ffprobe=asset_type == MediaAsset.AssetType.VIDEO,
    )


@pytest.mark.django_db
def test_save_draft_and_submit_for_review_persist_across_refresh(
    user_a, workspace_a, amazon_network
):
    product = _make_product(workspace_a, amazon_network)
    image_asset = _make_asset(workspace_a, product, MediaAsset.AssetType.IMAGE)
    client = _auth_client(user_a)

    # 1. Save Draft (status = draft) with completed media asset
    create_res = client.post(
        "/api/v1/content/drafts/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "language": "en",
            "short_caption": "Curated overview: Verified Tech Earbuds listed at ₹2,499.",
            "hashtags": ["#VerifiedOffer", "#Tech"],
            "media_asset": str(image_asset.id),
            "platform": "instagram_feed",
            "content_type": "caption",
            "tone": "editorial",
            "approval_status": "draft",
        },
        format="json",
    )
    assert create_res.status_code == 201, create_res.data
    draft_id = create_res.data["id"]
    assert create_res.data["approval_status"] == "draft"
    assert create_res.data["media_asset_id"] == str(image_asset.id)
    assert create_res.data["media_asset_detail"]["storage_url"] == image_asset.storage_url
    # Affiliate disclosure is automatically appended
    assert "affiliate" in create_res.data["short_caption"].lower()

    # 2. Submit for Review persists awaiting_review status
    submit_res = client.post(
        f"/api/v1/content/drafts/{draft_id}/submit-review/",
        {"media_asset": str(image_asset.id)},
        format="json",
    )
    assert submit_res.status_code == 200, submit_res.data
    assert submit_res.data["approval_status"] == "awaiting_review"

    # 3. Simulated browser refresh: GET list returns persisted record from DB
    list_res = client.get(f"/api/v1/content/drafts/?workspace={workspace_a.id}")
    assert list_res.status_code == 200
    rows = list_res.data.get("results", list_res.data)
    assert len(rows) == 1
    assert rows[0]["id"] == draft_id
    assert rows[0]["approval_status"] == "awaiting_review"
    assert rows[0]["media_asset_id"] == str(image_asset.id)
    assert AuditLog.objects.filter(
        workspace=workspace_a,
        action="content.draft.submitted",
        resource_id=draft_id,
    ).exists()


@pytest.mark.django_db
def test_cannot_bypass_review_on_create_or_update(user_a, workspace_a, amazon_network):
    product = _make_product(workspace_a, amazon_network)
    client = _auth_client(user_a)

    # Attempting to create directly as approved must fail validation
    res = client.post(
        "/api/v1/content/drafts/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "language": "en",
            "short_caption": "Trying to self-approve.",
            "approval_status": "approved",
        },
        format="json",
    )
    assert res.status_code == 400
    assert ContentDraft.objects.filter(workspace=workspace_a).count() == 0

    # Empty caption draft must fail validation
    empty_res = client.post(
        "/api/v1/content/drafts/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "language": "en",
            "short_caption": "   ",
            "approval_status": "awaiting_review",
        },
        format="json",
    )
    assert empty_res.status_code == 400


@pytest.mark.django_db
def test_rbac_review_actions_approve_request_changes_reject(user_a, workspace_a, amazon_network):
    editor = User.objects.create_user(email="editor@alpha.example", password="StrongPassword!123")
    viewer = User.objects.create_user(email="viewer@alpha.example", password="StrongPassword!123")
    admin = User.objects.create_user(email="admin@alpha.example", password="StrongPassword!123")
    WorkspaceMember.objects.create(workspace=workspace_a, user=editor, role=WorkspaceMember.Role.EDITOR)
    WorkspaceMember.objects.create(workspace=workspace_a, user=viewer, role=WorkspaceMember.Role.VIEWER)
    WorkspaceMember.objects.create(workspace=workspace_a, user=admin, role=WorkspaceMember.Role.ADMIN)

    product = _make_product(workspace_a, amazon_network)
    viewer_client = _auth_client(viewer)
    editor_client = _auth_client(editor)
    admin_client = _auth_client(admin)
    owner_client = _auth_client(user_a)

    # Viewer cannot create drafts
    assert (
        viewer_client.post(
            "/api/v1/content/drafts/",
            {
                "workspace": str(workspace_a.id),
                "product": str(product.id),
                "language": "en",
                "short_caption": "Viewer draft attempt",
            },
            format="json",
        ).status_code
        == 403
    )

    # Editor can create and submit for review
    create_res = editor_client.post(
        "/api/v1/content/drafts/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "language": "en",
            "short_caption": "Editor draft for review.",
            "approval_status": "awaiting_review",
        },
        format="json",
    )
    assert create_res.status_code == 201, create_res.data
    draft_id = create_res.data["id"]

    # Editor CANNOT approve, reject, or request changes
    assert editor_client.post(f"/api/v1/content/drafts/{draft_id}/approve/", {}, format="json").status_code == 403
    assert (
        editor_client.post(
            f"/api/v1/content/drafts/{draft_id}/reject/", {"note": "Nope"}, format="json"
        ).status_code
        == 403
    )
    assert (
        editor_client.post(
            f"/api/v1/content/drafts/{draft_id}/request-changes/", {"note": "Fix"}, format="json"
        ).status_code
        == 403
    )

    # Request changes requires a note
    assert (
        admin_client.post(f"/api/v1/content/drafts/{draft_id}/request-changes/", {}, format="json").status_code
        == 400
    )

    # Admin can request changes
    rc_res = admin_client.post(
        f"/api/v1/content/drafts/{draft_id}/request-changes/",
        {"note": "Tighten CTA wording."},
        format="json",
    )
    assert rc_res.status_code == 200
    assert rc_res.data["approval_status"] == "draft"
    assert rc_res.data["review_metadata"]["review_state"] == "changes_requested"
    assert rc_res.data["review_metadata"]["review_note"] == "Tighten CTA wording."

    # Admin can reject (note required)
    assert admin_client.post(f"/api/v1/content/drafts/{draft_id}/reject/", {}, format="json").status_code == 400
    rej_res = admin_client.post(
        f"/api/v1/content/drafts/{draft_id}/reject/",
        {"note": "Offer expired before review."},
        format="json",
    )
    assert rej_res.status_code == 200
    assert rej_res.data["approval_status"] == "rejected"
    assert rej_res.data["approved_by"] is None

    # Owner can approve after resubmission
    assert editor_client.post(f"/api/v1/content/drafts/{draft_id}/submit-review/", {}, format="json").status_code == 200
    app_res = owner_client.post(
        f"/api/v1/content/drafts/{draft_id}/approve/", {"note": "Looks accurate."}, format="json"
    )
    assert app_res.status_code == 200
    assert app_res.data["approval_status"] == "approved"
    assert app_res.data["approved_by_email"] == user_a.email


@pytest.mark.django_db
def test_workspace_isolation_blocks_cross_tenant_drafts_and_assets(
    user_a, user_b, workspace_a, workspace_b, amazon_network
):
    product_a = _make_product(workspace_a, amazon_network, title="Alpha Exclusive")
    asset_a = _make_asset(workspace_a, product_a, MediaAsset.AssetType.IMAGE)
    product_b = _make_product(workspace_b, amazon_network, title="Beta Product")

    client_a = _auth_client(user_a)
    client_b = _auth_client(user_b)

    # User B cannot create a draft referencing Workspace A's product
    bad_prod_res = client_b.post(
        "/api/v1/content/drafts/",
        {
            "workspace": str(workspace_b.id),
            "product": str(product_a.id),
            "language": "en",
            "short_caption": "Cross tenant attempt",
        },
        format="json",
    )
    assert bad_prod_res.status_code == 400

    # User B cannot attach Workspace A's media asset
    bad_asset_res = client_b.post(
        "/api/v1/content/drafts/",
        {
            "workspace": str(workspace_b.id),
            "product": str(product_b.id),
            "language": "en",
            "short_caption": "Cross tenant asset attempt",
            "media_asset": str(asset_a.id),
        },
        format="json",
    )
    assert bad_asset_res.status_code == 400

    # Draft in workspace A is invisible to workspace B
    d_res = client_a.post(
        "/api/v1/content/drafts/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product_a.id),
            "language": "en",
            "short_caption": "Private Alpha Draft",
            "approval_status": "awaiting_review",
        },
        format="json",
    )
    assert d_res.status_code == 201
    draft_a_id = d_res.data["id"]

    list_b = client_b.get(f"/api/v1/content/drafts/?workspace={workspace_a.id}")
    assert list_b.status_code == 403
    approve_b = client_b.post(f"/api/v1/content/drafts/{draft_a_id}/approve/", {}, format="json")
    assert approve_b.status_code in (403, 404)


@pytest.mark.django_db
def test_tamil_validation_blocks_mixed_script_submission(user_a, workspace_a, amazon_network):
    product = _make_product(workspace_a, amazon_network)
    client = _auth_client(user_a)

    bad_ta = client.post(
        "/api/v1/content/drafts/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "language": "ta",
            "short_caption": "இன்று சிறந்த தயாரிப்பு नमस्ते",
            "approval_status": "awaiting_review",
        },
        format="json",
    )
    assert bad_ta.status_code == 400


@pytest.mark.django_db
def test_schedule_approved_reel_in_ist_creates_post_and_automation_job_dry_run(
    settings, user_a, workspace_a, amazon_network
):
    settings.DRY_RUN = True
    settings.ALLOW_LIVE_PUBLISHING = False
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = False

    product = _make_product(workspace_a, amazon_network)
    video_asset = _make_asset(workspace_a, product, MediaAsset.AssetType.VIDEO)
    image_asset = _make_asset(workspace_a, product, MediaAsset.AssetType.IMAGE)
    client = _auth_client(user_a)

    draft_res = client.post(
        "/api/v1/content/drafts/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "language": "en",
            "short_caption": "Showcase Reel copy for verified earbuds.",
            "media_asset": str(video_asset.id),
            "approval_status": "awaiting_review",
        },
        format="json",
    )
    assert draft_res.status_code == 201
    draft_id = draft_res.data["id"]

    future_ist = (datetime.now(IST) + timedelta(days=1)).replace(hour=18, minute=30, second=0, microsecond=0)

    # Cannot schedule before approval
    unapproved_sched = client.post(
        "/api/v1/content/studio/schedule-post/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "draft": draft_id,
            "media_asset": str(video_asset.id),
            "content_kind": "reel",
            "channel": "instagram",
            "scheduled_for": future_ist.isoformat(),
        },
        format="json",
    )
    assert unapproved_sched.status_code == 400

    # Approve via owner
    assert client.post(f"/api/v1/content/drafts/{draft_id}/approve/", {}, format="json").status_code == 200

    # Mismatched asset type (image for reel) rejected
    mismatch_res = client.post(
        "/api/v1/content/studio/schedule-post/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "draft": draft_id,
            "media_asset": str(image_asset.id),
            "content_kind": "reel",
            "channel": "instagram",
            "scheduled_for": future_ist.isoformat(),
        },
        format="json",
    )
    assert mismatch_res.status_code == 400

    # Valid IST schedule creates ScheduledPost (READY, DRY_RUN) AND AutomationJob (PUBLISH_POST)
    sched_res = client.post(
        "/api/v1/content/studio/schedule-post/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "draft": draft_id,
            "media_asset": str(video_asset.id),
            "content_kind": "reel",
            "channel": "instagram",
            "scheduled_for": future_ist.isoformat(),
        },
        format="json",
    )
    assert sched_res.status_code == 201, sched_res.data
    post_id = sched_res.data["scheduled_post"]["id"]
    job_id = sched_res.data["automation_job"]["id"]
    assert sched_res.data["is_dry_run"] is True
    assert sched_res.data["scheduled_post"]["status"] == ScheduledPost.Status.READY
    assert sched_res.data["automation_job"]["job_type"] == AutomationJob.JobType.PUBLISH_POST
    assert sched_res.data["automation_job"]["payload"]["scheduled_post_id"] == post_id
    assert sched_res.data["automation_job"]["payload"]["is_dry_run"] is True

    # Confirm persisted in DB and exposed by list endpoints
    sp_list = client.get(f"/api/v1/automation/scheduled-posts/?workspace={workspace_a.id}")
    assert sp_list.status_code == 200
    sp_rows = sp_list.data.get("results", sp_list.data)
    assert len(sp_rows) == 1
    assert sp_rows[0]["media_asset_detail"]["storage_url"] == video_asset.storage_url
    assert AutomationJob.objects.filter(id=job_id, workspace=workspace_a).exists()

    # Enforce daily Reel quota (default max_reels_per_day = 2)
    second_ist = future_ist.replace(hour=20, minute=0)
    third_ist = future_ist.replace(hour=21, minute=0)
    assert (
        client.post(
            "/api/v1/content/studio/schedule-post/",
            {
                "workspace": str(workspace_a.id),
                "product": str(product.id),
                "draft": draft_id,
                "media_asset": str(video_asset.id),
                "content_kind": "reel",
                "channel": "instagram",
                "scheduled_for": second_ist.isoformat(),
            },
            format="json",
        ).status_code
        == 201
    )
    quota_res = client.post(
        "/api/v1/content/studio/schedule-post/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "draft": draft_id,
            "media_asset": str(video_asset.id),
            "content_kind": "reel",
            "channel": "instagram",
            "scheduled_for": third_ist.isoformat(),
        },
        format="json",
    )
    assert quota_res.status_code == 429
