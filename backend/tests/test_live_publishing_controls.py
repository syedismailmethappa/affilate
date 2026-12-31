from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, User, WorkspaceMember
from apps.automation.models import AutomationJob, ScheduledPost
from apps.automation.queue import get_workspace_publishing_safeguards, is_live_publishing_allowed
from apps.commerce.models import Product
from apps.content.models import ContentDraft, MediaAsset

IST = ZoneInfo("Asia/Kolkata")


def _next_ist_morning(hour: int = 10, minute: int = 0):
    """Return a deterministic future timestamp safely inside one IST day (away from 00:00 IST)."""
    now_ist = timezone.now().astimezone(IST)
    target_date = now_ist.date() + timedelta(days=1)
    return now_ist.replace(
        year=target_date.year,
        month=target_date.month,
        day=target_date.day,
        hour=hour,
        minute=minute,
        second=0,
        microsecond=0,
    )


def _make_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _open_server_live_gates(settings):
    settings.DRY_RUN = False
    settings.ALLOW_LIVE_PUBLISHING = True
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = True
    settings.AUTOMATION_ENABLED = True


def _seed_approved_content(workspace, network, *, title="Reference Studio Mic"):
    product = Product.objects.create(
        workspace=workspace,
        network=network,
        title=title,
        merchant="Flipkart",
        category="electronics",
        description="Cardioid condenser USB microphone for studio voiceovers.",
        current_price="3499.00",
        original_price="4499.00",
        source_url="https://example.com/mic",
        affiliate_url="https://example.com/mic?tag=demo",
        status=Product.Status.APPROVED,
    )
    draft = ContentDraft.objects.create(
        workspace=workspace,
        product=product,
        language="en",
        short_caption="Reference Studio Mic — clear voice capture.",
        affiliate_disclosure="Affiliate disclosure: commission may be earned.",
        approval_status=ContentDraft.ApprovalStatus.APPROVED,
        script_validation_passed=True,
    )
    asset = MediaAsset.objects.create(
        workspace=workspace,
        product=product,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url="https://res.cloudinary.com/demo/image/upload/v1/mic.png",
        cloudinary_public_id=f"demo/{product.id}-image",
        width=1080,
        height=1080,
        codec_info={"kind": "rendered_promo", "rights_verified": True},
    )
    return product, draft, asset


def _make_member(workspace, email, role):
    user = User.objects.create_user(email=email, password="Password123!")
    WorkspaceMember.objects.create(workspace=workspace, user=user, role=role)
    return user


@pytest.mark.django_db
def test_is_live_publishing_allowed_enforces_workspace_preview_mode(workspace_a, settings):
    _open_server_live_gates(settings)
    workspace_a.preview_mode = True
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["preview_mode", "automation_enabled", "global_pause"])

    allowed, reason = is_live_publishing_allowed(workspace_a)
    assert allowed is False
    assert "preview" in reason.lower()

    safeguards = get_workspace_publishing_safeguards(workspace_a)
    assert safeguards["live_publishing_allowed"] is False
    assert safeguards["effective_mode"] == "dry_run_only"
    assert safeguards["server"]["dry_run"] is False
    assert safeguards["server"]["allow_live_publishing"] is True
    assert safeguards["server"]["enable_scheduled_live_publishing"] is True
    assert safeguards["server"]["automation_enabled"] is True
    assert safeguards["workspace"]["preview_mode"] is True


@pytest.mark.django_db
def test_owner_can_read_and_update_publishing_controls_with_audit_log(workspace_a, user_a, settings):
    _open_server_live_gates(settings)
    workspace_a.preview_mode = True
    workspace_a.automation_enabled = False
    workspace_a.global_pause = True
    workspace_a.save(update_fields=["preview_mode", "automation_enabled", "global_pause"])

    client = _make_client(user_a)
    url = f"/api/v1/auth/workspaces/{workspace_a.id}/publishing-controls/"

    get_resp = client.get(url)
    assert get_resp.status_code == 200
    assert get_resp.data["preview_mode"] is True
    assert get_resp.data["automation_enabled"] is False
    assert get_resp.data["global_pause"] is True
    assert get_resp.data["publishing_safeguards"]["live_publishing_allowed"] is False

    # Opening live state without explicit confirmation must fail
    no_confirm = client.patch(
        url,
        {
            "preview_mode": False,
            "automation_enabled": True,
            "global_pause": False,
        },
        format="json",
    )
    assert no_confirm.status_code == 400
    assert no_confirm.data.get("requires_confirmation") is True
    workspace_a.refresh_from_db()
    assert workspace_a.preview_mode is True
    assert workspace_a.automation_enabled is False
    assert workspace_a.global_pause is True

    # Opening live state with explicit confirmation succeeds when all server gates are open
    ok_resp = client.patch(
        url,
        {
            "preview_mode": False,
            "automation_enabled": True,
            "global_pause": False,
            "confirm_live_controls": True,
        },
        format="json",
    )
    assert ok_resp.status_code == 200
    assert ok_resp.data["preview_mode"] is False
    assert ok_resp.data["automation_enabled"] is True
    assert ok_resp.data["global_pause"] is False
    assert ok_resp.data["publishing_safeguards"]["live_publishing_allowed"] is True
    assert ok_resp.data["publishing_safeguards"]["effective_mode"] == "live_permitted"

    log = AuditLog.objects.filter(
        workspace=workspace_a,
        action="workspace.publishing_controls.updated",
    ).first()
    assert log is not None
    assert log.actor == user_a
    assert log.metadata["current"] == {
        "preview_mode": False,
        "automation_enabled": True,
        "global_pause": False,
    }


@pytest.mark.django_db
def test_opening_live_controls_blocked_when_server_gate_closed_but_pause_allowed(
    workspace_a, user_a, settings
):
    settings.DRY_RUN = True
    settings.ALLOW_LIVE_PUBLISHING = False
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = False
    settings.AUTOMATION_ENABLED = False

    workspace_a.preview_mode = False
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["preview_mode", "automation_enabled", "global_pause"])

    client = _make_client(user_a)
    url = f"/api/v1/auth/workspaces/{workspace_a.id}/publishing-controls/"

    # Safe pause works immediately without confirmation even when server gates are closed
    pause_resp = client.patch(url, {"global_pause": True}, format="json")
    assert pause_resp.status_code == 200
    workspace_a.refresh_from_db()
    assert workspace_a.global_pause is True

    # Attempting to resume into live-ready state fails while server DRY_RUN=True
    resume_resp = client.patch(
        url,
        {
            "preview_mode": False,
            "automation_enabled": True,
            "global_pause": False,
            "confirm_live_controls": True,
        },
        format="json",
    )
    assert resume_resp.status_code == 400
    assert len(resume_resp.data.get("blockers", [])) >= 1
    workspace_a.refresh_from_db()
    assert workspace_a.global_pause is True


@pytest.mark.django_db
def test_publishing_controls_rbac_and_workspace_isolation(
    workspace_a, workspace_b, user_b, settings
):
    _open_server_live_gates(settings)
    editor = _make_member(workspace_a, "editor_ctrl@example.com", WorkspaceMember.Role.EDITOR)
    viewer = _make_member(workspace_a, "viewer_ctrl@example.com", WorkspaceMember.Role.VIEWER)

    ctrl_url = f"/api/v1/auth/workspaces/{workspace_a.id}/publishing-controls/"
    ws_url = f"/api/v1/auth/workspaces/{workspace_a.id}/"

    for member in (editor, viewer):
        client = _make_client(member)
        r_ctrl = client.patch(
            ctrl_url,
            {
                "preview_mode": False,
                "automation_enabled": True,
                "global_pause": False,
                "confirm_live_controls": True,
            },
            format="json",
        )
        assert r_ctrl.status_code == 403

        r_ws = client.patch(
            ws_url,
            {
                "preview_mode": False,
                "automation_enabled": True,
                "global_pause": False,
                "confirm_live_controls": True,
            },
            format="json",
        )
        assert r_ws.status_code == 403

    # Cross-workspace user cannot access or mutate workspace_a controls
    other_client = _make_client(user_b)
    assert other_client.get(ctrl_url).status_code == 404
    assert other_client.patch(ctrl_url, {"global_pause": True}, format="json").status_code == 404

    workspace_a.refresh_from_db()
    assert workspace_a.preview_mode is True


@pytest.mark.django_db
def test_studio_schedule_defaults_to_dry_run_even_when_all_gates_open(
    workspace_a, user_a, amazon_network, settings
):
    _open_server_live_gates(settings)
    workspace_a.preview_mode = False
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["preview_mode", "automation_enabled", "global_pause"])

    product, draft, asset = _seed_approved_content(workspace_a, amazon_network)
    when = (timezone.now() + timedelta(hours=3)).isoformat()

    client = _make_client(user_a)
    resp = client.post(
        "/api/v1/content/studio/schedule-post/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "draft": str(draft.id),
            "media_asset": str(asset.id),
            "channel": "instagram",
            "content_kind": "image",
            "scheduled_for": when,
        },
        format="json",
    )
    assert resp.status_code == 201
    assert resp.data["is_dry_run"] is True
    assert resp.data["scheduled_post"]["is_dry_run"] is True
    assert resp.data["publishing_safeguards"]["live_publishing_allowed"] is True

    post = ScheduledPost.objects.get(id=resp.data["scheduled_post"]["id"])
    job = AutomationJob.objects.get(id=resp.data["automation_job"]["id"])
    assert post.is_dry_run is True
    assert job.payload["is_dry_run"] is True


@pytest.mark.django_db
def test_explicit_live_scheduling_requires_admin_open_gates_and_confirmation(
    workspace_a, user_a, amazon_network, settings
):
    _open_server_live_gates(settings)
    product, draft, asset = _seed_approved_content(workspace_a, amazon_network)
    editor = _make_member(workspace_a, "editor_sched@example.com", WorkspaceMember.Role.EDITOR)
    when = (timezone.now() + timedelta(hours=4)).isoformat()

    base_payload = {
        "workspace": str(workspace_a.id),
        "product": str(product.id),
        "draft": str(draft.id),
        "media_asset": str(asset.id),
        "channel": "instagram",
        "content_kind": "image",
        "scheduled_for": when,
        "is_dry_run": False,
        "confirm_live_publish": True,
    }

    # Blocked while workspace preview_mode=True
    owner_client = _make_client(user_a)
    blocked_ws = owner_client.post("/api/v1/content/studio/schedule-post/", base_payload, format="json")
    assert blocked_ws.status_code == 400
    assert len(blocked_ws.data.get("blockers", [])) >= 1

    # Open workspace gates
    workspace_a.preview_mode = False
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["preview_mode", "automation_enabled", "global_pause"])

    # Editor cannot schedule live publishing
    editor_client = _make_client(editor)
    ed_resp = editor_client.post("/api/v1/content/studio/schedule-post/", base_payload, format="json")
    assert ed_resp.status_code == 403

    # Missing confirmation is rejected
    no_confirm_payload = dict(base_payload)
    no_confirm_payload["confirm_live_publish"] = False
    nc_resp = owner_client.post("/api/v1/content/studio/schedule-post/", no_confirm_payload, format="json")
    assert nc_resp.status_code == 400
    assert nc_resp.data.get("requires_confirmation") is True

    # Global pause blocks live scheduling
    workspace_a.global_pause = True
    workspace_a.save(update_fields=["global_pause"])
    paused_resp = owner_client.post("/api/v1/content/studio/schedule-post/", base_payload, format="json")
    assert paused_resp.status_code == 400
    assert any("paused" in b.lower() for b in paused_resp.data.get("blockers", []))
    assert any("workspace is paused" in b.lower() for b in paused_resp.data.get("blockers", []))
    assert ScheduledPost.objects.filter(workspace=workspace_a).count() == 0
    assert AutomationJob.objects.filter(workspace=workspace_a).count() == 0

    # Multiple blockers are preserved together when more than one gate is closed
    workspace_a.preview_mode = True
    workspace_a.save(update_fields=["preview_mode"])
    multi_resp = owner_client.post("/api/v1/content/studio/schedule-post/", base_payload, format="json")
    assert multi_resp.status_code == 400
    multi_blockers = [b.lower() for b in multi_resp.data.get("blockers", [])]
    assert any("preview mode" in b for b in multi_blockers)
    assert any("workspace is paused" in b for b in multi_blockers)
    assert ScheduledPost.objects.filter(workspace=workspace_a).count() == 0
    assert AutomationJob.objects.filter(workspace=workspace_a).count() == 0

    # Resume -> explicit confirmed live scheduling succeeds
    workspace_a.preview_mode = False
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["preview_mode", "global_pause"])
    ok_resp = owner_client.post("/api/v1/content/studio/schedule-post/", base_payload, format="json")
    assert ok_resp.status_code == 201
    assert ok_resp.data["is_dry_run"] is False
    post = ScheduledPost.objects.get(id=ok_resp.data["scheduled_post"]["id"])
    job = AutomationJob.objects.get(id=ok_resp.data["automation_job"]["id"])
    assert post.is_dry_run is False
    assert job.payload["is_dry_run"] is False


@pytest.mark.django_db
def test_existing_dry_run_post_is_never_converted_to_live(
    workspace_a, user_a, amazon_network, settings
):
    _open_server_live_gates(settings)
    workspace_a.preview_mode = False
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["preview_mode", "automation_enabled", "global_pause"])

    product, draft, asset = _seed_approved_content(workspace_a, amazon_network)
    when = (timezone.now() + timedelta(hours=5)).replace(second=0, microsecond=0).isoformat()
    client = _make_client(user_a)

    dry_resp = client.post(
        "/api/v1/content/studio/schedule-post/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "draft": str(draft.id),
            "media_asset": str(asset.id),
            "channel": "instagram",
            "content_kind": "image",
            "scheduled_for": when,
            "is_dry_run": True,
        },
        format="json",
    )
    assert dry_resp.status_code == 201
    post_id = dry_resp.data["scheduled_post"]["id"]

    # Attempting to overwrite the same slot as live returns 409 Conflict
    live_dup = client.post(
        "/api/v1/content/studio/schedule-post/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "draft": str(draft.id),
            "media_asset": str(asset.id),
            "channel": "instagram",
            "content_kind": "image",
            "scheduled_for": when,
            "is_dry_run": False,
            "confirm_live_publish": True,
        },
        format="json",
    )
    assert live_dup.status_code == 409

    # Direct PATCH on ScheduledPost cannot convert dry-run to live
    patch_resp = client.patch(
        f"/api/v1/automation/scheduled-posts/{post_id}/",
        {"is_dry_run": False},
        format="json",
    )
    assert patch_resp.status_code == 400

    post = ScheduledPost.objects.get(id=post_id)
    assert post.is_dry_run is True


def _seed_reel_asset(workspace, product):
    return MediaAsset.objects.create(
        workspace=workspace,
        product=product,
        asset_type=MediaAsset.AssetType.VIDEO,
        storage_url="https://res.cloudinary.com/demo/video/upload/v1/reel.mp4",
        cloudinary_public_id=f"demo/{product.id}-video",
        width=1080,
        height=1920,
        duration_seconds=18.5,
        verified_by_ffprobe=True,
        codec_info={"kind": "rendered_reel", "rights_verified": True},
    )


@pytest.mark.django_db
def test_workspace_detail_exposes_owner_role_and_live_permitted_safeguards(
    workspace_a, user_a, settings
):
    _open_server_live_gates(settings)
    workspace_a.preview_mode = False
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save(update_fields=["preview_mode", "automation_enabled", "global_pause"])

    client = _make_client(user_a)
    resp = client.get(f"/api/v1/auth/workspaces/{workspace_a.id}/")
    assert resp.status_code == 200
    assert resp.data["role"] == "owner"
    assert resp.data["preview_mode"] is False
    assert resp.data["automation_enabled"] is True
    assert resp.data["global_pause"] is False
    sg = resp.data["publishing_safeguards"]
    assert sg["live_publishing_allowed"] is True
    assert sg["effective_mode"] == "live_permitted"
    assert sg["blockers"] == []


@pytest.mark.django_db
def test_cancelled_dry_run_reels_do_not_consume_daily_quota_and_preserve_real_limit(
    workspace_a, user_a, amazon_network, settings
):
    from apps.automation.queue import check_daily_quota

    _open_server_live_gates(settings)
    workspace_a.preview_mode = False
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.max_reels_per_day = 2
    workspace_a.save(
        update_fields=["preview_mode", "automation_enabled", "global_pause", "max_reels_per_day"]
    )

    product, draft, _ = _seed_approved_content(workspace_a, amazon_network, title="Wireless Mic Reel")
    reel = _seed_reel_asset(workspace_a, product)
    base_time = _next_ist_morning(hour=10, minute=0)

    # Seed two pre-existing dry-run Reel posts stuck in READY/PLANNED with CANCELLED jobs
    for idx, st in enumerate((ScheduledPost.Status.READY, ScheduledPost.Status.PLANNED)):
        when = (base_time + timedelta(minutes=15 * idx)).replace(second=0, microsecond=0)
        old_post = ScheduledPost.objects.create(
            workspace=workspace_a,
            product=product,
            draft=draft,
            media_asset=reel,
            channel="instagram",
            content_kind="reel",
            scheduled_for=when,
            idempotency_key=f"legacy-dry-reel-{idx}-{when.timestamp()}",
            status=st,
            is_dry_run=True,
        )
        AutomationJob.objects.create(
            workspace=workspace_a,
            job_type=AutomationJob.JobType.PUBLISH_POST,
            status=AutomationJob.Status.CANCELLED,
            idempotency_key=f"publish_post:{old_post.id}",
            payload={"scheduled_post_id": str(old_post.id), "is_dry_run": True},
            scheduled_for=when,
        )

    allowed, count, limit = check_daily_quota(workspace_a, "reel", target_dt=base_time)
    assert allowed is True
    assert count == 0
    assert limit == 2

    client = _make_client(user_a)
    list_resp = client.get(f"/api/v1/automation/scheduled-posts/?workspace={workspace_a.id}")
    assert list_resp.status_code == 200
    rows = list_resp.data["results"] if isinstance(list_resp.data, dict) else list_resp.data
    assert len(rows) == 2
    assert all(r["execution_summary"]["mode"] == "cancelled" for r in rows)
    assert all(r["execution_summary"]["counts_toward_quota"] is False for r in rows)

    # Schedule two legitimate active live Reels -> allowed (reaches 2/2)
    for offset in (60, 90):
        slot_dt = (base_time + timedelta(minutes=offset)).replace(second=0, microsecond=0)
        r = client.post(
            "/api/v1/content/studio/schedule-post/",
            {
                "workspace": str(workspace_a.id),
                "product": str(product.id),
                "draft": str(draft.id),
                "media_asset": str(reel.id),
                "channel": "instagram",
                "content_kind": "reel",
                "scheduled_for": slot_dt.isoformat(),
                "is_dry_run": False,
                "confirm_live_publish": True,
            },
            format="json",
        )
        assert r.status_code == 201
        assert r.data["is_dry_run"] is False

    # Third active Reel on the same IST day MUST still be blocked by the legitimate 2/day quota
    third_dt = (base_time + timedelta(minutes=120)).replace(second=0, microsecond=0)
    r3 = client.post(
        "/api/v1/content/studio/schedule-post/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "draft": str(draft.id),
            "media_asset": str(reel.id),
            "channel": "instagram",
            "content_kind": "reel",
            "scheduled_for": third_dt.isoformat(),
            "is_dry_run": False,
            "confirm_live_publish": True,
        },
        format="json",
    )
    assert r3.status_code == 429


@pytest.mark.django_db
def test_job_and_post_cancellation_stay_synchronized_and_free_quota(
    workspace_a, workspace_b, user_a, user_b, amazon_network, settings
):
    from apps.automation.queue import check_daily_quota

    _open_server_live_gates(settings)
    workspace_a.preview_mode = False
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.max_reels_per_day = 2
    workspace_a.save(
        update_fields=["preview_mode", "automation_enabled", "global_pause", "max_reels_per_day"]
    )

    product, draft, _ = _seed_approved_content(workspace_a, amazon_network, title="Sync Cancel Reel")
    reel = _seed_reel_asset(workspace_a, product)
    owner_client = _make_client(user_a)
    viewer = _make_member(workspace_a, "viewer_cancel@example.com", WorkspaceMember.Role.VIEWER)
    viewer_client = _make_client(viewer)
    other_client = _make_client(user_b)

    t1 = _next_ist_morning(hour=10, minute=0)
    t2 = t1 + timedelta(hours=1)

    r1 = owner_client.post(
        "/api/v1/content/studio/schedule-post/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "draft": str(draft.id),
            "media_asset": str(reel.id),
            "channel": "instagram",
            "content_kind": "reel",
            "scheduled_for": t1.isoformat(),
            "is_dry_run": True,
        },
        format="json",
    )
    assert r1.status_code == 201
    post1_id = r1.data["scheduled_post"]["id"]
    job1_id = r1.data["automation_job"]["id"]
    assert check_daily_quota(workspace_a, "reel", target_dt=t1) == (True, 1, 2)

    # Schedule second Reel on the same IST day to confirm cancelling job1 only frees post1's quota
    r2 = owner_client.post(
        "/api/v1/content/studio/schedule-post/",
        {
            "workspace": str(workspace_a.id),
            "product": str(product.id),
            "draft": str(draft.id),
            "media_asset": str(reel.id),
            "channel": "instagram",
            "content_kind": "reel",
            "scheduled_for": t2.isoformat(),
            "is_dry_run": True,
        },
        format="json",
    )
    assert r2.status_code == 201
    post2_id = r2.data["scheduled_post"]["id"]
    job2_id = r2.data["automation_job"]["id"]
    assert check_daily_quota(workspace_a, "reel", target_dt=t2) == (False, 2, 2)

    # Cancelling job1 syncs linked post1 -> SKIPPED, frees only post1's quota, leaves post2 active
    jc = owner_client.post(f"/api/v1/automation/jobs/{job1_id}/cancel/")
    assert jc.status_code == 200
    post1 = ScheduledPost.objects.get(id=post1_id)
    assert post1.status == ScheduledPost.Status.SKIPPED
    assert "cancel" in post1.skip_reason.lower()
    post2 = ScheduledPost.objects.get(id=post2_id)
    job2 = AutomationJob.objects.get(id=job2_id)
    assert post2.status != ScheduledPost.Status.SKIPPED
    assert job2.status == AutomationJob.Status.QUEUED
    assert check_daily_quota(workspace_a, "reel", target_dt=t1) == (True, 1, 2)

    # Verify viewer/other workspace cannot cancel post2
    assert viewer_client.post(f"/api/v1/automation/scheduled-posts/{post2_id}/cancel/").status_code == 403
    assert other_client.post(f"/api/v1/automation/scheduled-posts/{post2_id}/cancel/").status_code == 404

    # Cancelling ScheduledPost cancels linked queued job and frees remaining quota
    pc = owner_client.post(f"/api/v1/automation/scheduled-posts/{post2_id}/cancel/")
    assert pc.status_code == 200
    assert pc.data["cancelled_jobs"] == 1
    assert pc.data["scheduled_post"]["execution_summary"]["mode"] == "cancelled"
    assert pc.data["scheduled_post"]["execution_summary"]["counts_toward_quota"] is False
    job2 = AutomationJob.objects.get(id=job2_id)
    assert job2.status == AutomationJob.Status.CANCELLED
    assert check_daily_quota(workspace_a, "reel", target_dt=t2) == (True, 0, 2)

    # Published posts cannot be cancelled and still count toward quota even with a cancelled stray job
    pub_post = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=product,
        draft=draft,
        media_asset=reel,
        channel="instagram",
        content_kind="reel",
        scheduled_for=t2 + timedelta(minutes=20),
        idempotency_key=f"pub-reel-guard-{t2.timestamp()}",
        status=ScheduledPost.Status.PUBLISHED,
        is_dry_run=False,
    )
    AutomationJob.objects.create(
        workspace=workspace_a,
        job_type=AutomationJob.JobType.PUBLISH_POST,
        status=AutomationJob.Status.CANCELLED,
        idempotency_key=f"publish_post:{pub_post.id}",
        payload={"scheduled_post_id": str(pub_post.id), "is_dry_run": False},
        scheduled_for=pub_post.scheduled_for,
    )
    assert owner_client.post(f"/api/v1/automation/scheduled-posts/{pub_post.id}/cancel/").status_code == 409
    assert check_daily_quota(workspace_a, "reel", target_dt=t2) == (True, 1, 2)

