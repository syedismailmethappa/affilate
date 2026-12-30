from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, WorkspaceMember
from apps.analytics.models import Notification, NotificationChannel
from apps.automation.models import AutomationJob, PublishedPost, ScheduledPost
from apps.automation.queue import enqueue_job
from apps.commerce.models import Product
from apps.content.models import ContentDraft, MediaAsset
from apps.publishing.models import SocialAccountConnection


def _make_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _make_worker_client(token="test-worker-token-value"):
    client = APIClient()
    client.credentials(HTTP_X_WORKER_TOKEN=token)
    return client


def _make_product(workspace, network, title="Studio Monitor Headphones"):
    """Reuse valid Product creation fields matching test_content_review_workflow.py."""
    return Product.objects.create(
        workspace=workspace,
        network=network,
        title=title,
        merchant="Flipkart",
        category="electronics",
        description="Studio reference closed-back headphones with detachable cable.",
        current_price="2499.00",
        original_price="2999.00",
        source_url="https://example.com/headphones",
        affiliate_url="https://example.com/headphones?tag=demo",
        status=Product.Status.APPROVED,
    )


def _seed_ready_bundle(
    ws,
    network,
    *,
    approved=True,
    disclosure="Affiliate disclosure text.",
    with_ig=True,
    with_media=True,
):
    product = _make_product(ws, network)
    draft = ContentDraft.objects.create(
        workspace=ws,
        product=product,
        language="en",
        short_caption="Studio Monitor Headphones — crisp monitoring sound.",
        affiliate_disclosure=disclosure,
        approval_status=(
            ContentDraft.ApprovalStatus.APPROVED if approved else ContentDraft.ApprovalStatus.AWAITING_REVIEW
        ),
        script_validation_passed=True,
    )
    asset = None
    if with_media:
        asset = MediaAsset.objects.create(
            workspace=ws,
            product=product,
            asset_type=MediaAsset.AssetType.IMAGE,
            storage_url="https://res.cloudinary.com/demo/image/upload/v1/promo.png",
            cloudinary_public_id=f"demo/{product.id}-image",
            width=1080,
            height=1080,
            codec_info={"kind": "rendered_promo", "rights_verified": True},
        )
    ig = None
    if with_ig:
        ig = SocialAccountConnection.objects.create(
            workspace=ws,
            provider=SocialAccountConnection.Provider.INSTAGRAM,
            external_account_id="17841400000000001",
            account_name="Alpha Deals",
            username="alpha_deals",
            status=SocialAccountConnection.Status.CONNECTED,
            can_publish=True,
            is_selected=True,
            token_expires_at=timezone.now() + timedelta(days=30),
        )
        ig.set_access_token("valid-ig-token-for-test")
        ig.save()
    NotificationChannel.objects.create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="123456789",
        is_enabled=True,
    )
    return product, draft, asset, ig


@pytest.mark.django_db
def test_worker_tick_executes_due_dry_run_publish_without_meta_or_fake_ids(
    workspace_a, user_a, amazon_network, settings
):
    settings.DRY_RUN = True
    settings.ALLOW_LIVE_PUBLISHING = False
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = False
    settings.TELEGRAM_BOT_TOKEN = "tg-test-token"

    product, draft, asset, _ = _seed_ready_bundle(workspace_a, amazon_network)
    post = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=product,
        draft=draft,
        media_asset=asset,
        channel="instagram",
        content_kind="image",
        scheduled_for=timezone.now() - timedelta(minutes=2),
        idempotency_key=f"sched-dry-{product.id}",
        status=ScheduledPost.Status.READY,
        is_dry_run=True,
    )
    job, _ = enqueue_job(
        workspace_a,
        AutomationJob.JobType.PUBLISH_POST,
        idempotency_key=f"publish_post:{post.id}",
        scheduled_for=timezone.now() - timedelta(minutes=1),
        payload={"scheduled_post_id": str(post.id), "is_dry_run": True},
    )

    mock_tg = MagicMock()
    mock_tg.status_code = 200
    with patch("apps.automation.publisher._publish_to_meta") as mock_meta, patch(
        "apps.analytics.services.requests.post", return_value=mock_tg
    ) as mock_tg_post:
        resp = _make_worker_client().post(
            "/api/v1/automation/worker/tick/",
            {"worker_id": "cf-cron-test", "dispatch_render_jobs": False},
            format="json",
        )

    assert resp.status_code == 200
    assert mock_meta.call_count == 0
    assert mock_tg_post.call_count == 1
    assert len(resp.data["executed_publishing_jobs"]) == 1
    exec_res = resp.data["executed_publishing_jobs"][0]
    assert exec_res["ok"] is True
    assert exec_res["dry_run"] is True
    assert exec_res["simulated"] is True
    assert exec_res["published_to_meta"] is False

    # No fake PublishedPost or Instagram ID/URL created
    assert PublishedPost.objects.filter(scheduled_post=post).count() == 0

    job.refresh_from_db()
    assert job.status == AutomationJob.Status.COMPLETED
    assert job.payload["simulated"] is True
    assert job.payload["platform_post_id"] is None
    assert job.payload["published_url"] is None
    assert job.payload["progress_pct"] == 100

    post.refresh_from_db()
    assert post.is_dry_run is True
    assert post.status == ScheduledPost.Status.READY
    assert post.skip_reason.startswith("DRY_RUN_SIMULATED:")

    assert Notification.objects.filter(workspace=workspace_a, event_type="publishing.dry_run", delivered_telegram=True).exists()

    # Dashboard analytics clearly distinguishes live published vs dry-run simulation
    dash = _make_client(user_a).get(f"/api/v1/analytics/summary/?workspace={workspace_a.id}")
    assert dash.status_code == 200
    assert dash.data["posts_published_today"] == 0
    assert dash.data["live_published_total"] == 0
    assert dash.data["dry_run_simulations_total"] == 1


@pytest.mark.django_db
def test_prepare_publishing_attaches_media_and_enqueues_publish_job(
    workspace_a, amazon_network, settings
):
    settings.DRY_RUN = True
    product, draft, asset, _ = _seed_ready_bundle(workspace_a, amazon_network, with_media=True)
    post = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=product,
        draft=draft,
        media_asset=None,
        channel="instagram",
        content_kind="image",
        scheduled_for=timezone.now() + timedelta(hours=2),
        prepare_after=timezone.now() - timedelta(minutes=1),
        idempotency_key=f"sched-prep-{product.id}",
        status=ScheduledPost.Status.PLANNED,
        is_dry_run=True,
    )
    prep_job, _ = enqueue_job(
        workspace_a,
        AutomationJob.JobType.PREPARE_PUBLISHING,
        idempotency_key=f"prepare_publishing:{post.id}",
        scheduled_for=timezone.now() - timedelta(minutes=1),
        payload={"scheduled_post_id": str(post.id), "is_dry_run": True},
    )

    resp = _make_worker_client().post(
        "/api/v1/automation/worker/tick/",
        {"worker_id": "cf-prep-worker", "dispatch_render_jobs": False},
        format="json",
    )
    assert resp.status_code == 200
    prep_job.refresh_from_db()
    post.refresh_from_db()
    assert prep_job.status == AutomationJob.Status.COMPLETED
    assert post.status == ScheduledPost.Status.READY
    assert post.media_asset_id == asset.id
    assert AutomationJob.objects.filter(
        workspace=workspace_a,
        job_type=AutomationJob.JobType.PUBLISH_POST,
        idempotency_key=f"publish_post:{post.id}",
    ).exists()


@pytest.mark.django_db
def test_manual_dry_run_works_while_paused_and_enforces_rbac_and_isolation(
    workspace_a, user_a, workspace_b, user_b, amazon_network, settings
):
    settings.DRY_RUN = True
    settings.ALLOW_LIVE_PUBLISHING = False
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = False
    workspace_a.global_pause = True
    workspace_a.automation_enabled = False
    workspace_a.save()

    product, draft, asset, _ = _seed_ready_bundle(workspace_a, amazon_network)
    post = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=product,
        draft=draft,
        media_asset=asset,
        channel="instagram",
        content_kind="image",
        scheduled_for=timezone.now() + timedelta(hours=3),
        idempotency_key=f"sched-manual-{product.id}",
        status=ScheduledPost.Status.READY,
        is_dry_run=True,
    )

    editor = User.objects.create_user(email="editor@alpha.example", password="StrongPassword!123")
    WorkspaceMember.objects.create(workspace=workspace_a, user=editor, role=WorkspaceMember.Role.EDITOR)

    # Editor cannot trigger manual dry-run
    denied = _make_client(editor).post(f"/api/v1/automation/scheduled-posts/{post.id}/dry-run/")
    assert denied.status_code == 403

    # Cross-workspace user cannot access post
    isolated = _make_client(user_b).post(f"/api/v1/automation/scheduled-posts/{post.id}/dry-run/")
    assert isolated.status_code == 404

    # Owner executes manual dry-run while global pause stays ON
    with patch("apps.automation.publisher._publish_to_meta") as mock_meta, patch(
        "apps.automation.publisher.send_workspace_telegram_message", return_value=True
    ):
        ok_resp = _make_client(user_a).post(f"/api/v1/automation/scheduled-posts/{post.id}/dry-run/")

    assert ok_resp.status_code == 200
    assert ok_resp.data["ok"] is True
    assert ok_resp.data["dry_run"] is True
    assert ok_resp.data["simulated"] is True
    assert ok_resp.data["published_to_meta"] is False
    assert ok_resp.data["global_pause_unchanged"] is True
    assert mock_meta.call_count == 0

    workspace_a.refresh_from_db()
    assert workspace_a.global_pause is True
    assert workspace_a.automation_enabled is False


@pytest.mark.django_db
def test_validation_blocks_incomplete_or_unauthorized_schedules(workspace_a, user_a, amazon_network):
    # Case 1: unapproved draft + missing disclosure + no IG connection
    product, draft, asset, _ = _seed_ready_bundle(
        workspace_a, amazon_network, approved=False, disclosure="", with_ig=False
    )
    post = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=product,
        draft=draft,
        media_asset=asset,
        channel="instagram",
        content_kind="image",
        scheduled_for=timezone.now() - timedelta(minutes=1),
        idempotency_key=f"sched-bad-{product.id}",
        status=ScheduledPost.Status.READY,
        is_dry_run=True,
    )
    job, _ = enqueue_job(
        workspace_a,
        AutomationJob.JobType.PUBLISH_POST,
        idempotency_key=f"publish_post:{post.id}",
        scheduled_for=timezone.now() - timedelta(minutes=1),
        payload={"scheduled_post_id": str(post.id), "is_dry_run": True},
    )

    with patch("apps.automation.publisher._publish_to_meta") as mock_meta, patch(
        "apps.automation.publisher.send_workspace_telegram_message", return_value=True
    ):
        resp = _make_worker_client().post(
            "/api/v1/automation/worker/tick/",
            {"worker_id": "cf-val-worker", "dispatch_render_jobs": False},
            format="json",
        )
    assert resp.status_code == 200
    assert mock_meta.call_count == 0
    job.refresh_from_db()
    post.refresh_from_db()
    assert job.status == AutomationJob.Status.FAILED
    assert job.error_class == "ValidationFailed"
    assert post.status == ScheduledPost.Status.FAILED
    assert PublishedPost.objects.filter(scheduled_post=post).count() == 0

    # Case 2: unverified media rights blocked by workspace policy
    workspace_a.block_render_without_media_rights = True
    workspace_a.save()
    draft.approval_status = ContentDraft.ApprovalStatus.APPROVED
    draft.affiliate_disclosure = "Disclosure included."
    draft.save()
    asset.codec_info = {"kind": "rendered_promo", "rights_verified": False}
    asset.save()
    ig = SocialAccountConnection.objects.create(
        workspace=workspace_a,
        provider=SocialAccountConnection.Provider.INSTAGRAM,
        external_account_id="17841400000000099",
        account_name="Alpha Deals",
        username="alpha_deals",
        status=SocialAccountConnection.Status.CONNECTED,
        can_publish=True,
        is_selected=True,
        token_expires_at=timezone.now() + timedelta(days=10),
    )
    ig.set_access_token("valid-token")
    ig.save()

    with patch("apps.automation.publisher._publish_to_meta") as mock_meta, patch(
        "apps.automation.publisher.send_workspace_telegram_message", return_value=True
    ):
        rights_resp = _make_client(user_a).post(f"/api/v1/automation/scheduled-posts/{post.id}/dry-run/")
    assert rights_resp.status_code == 200
    assert mock_meta.call_count == 0
    assert rights_resp.data["ok"] is False
    assert any("rights" in err.lower() for err in rights_resp.data["errors"])


@pytest.mark.django_db
def test_duplicate_prevention_and_live_gate_enforcement(workspace_a, amazon_network, settings):
    # Even if post.is_dry_run=False, global ALLOW_LIVE_PUBLISHING=False keeps execution dry-run.
    settings.DRY_RUN = False
    settings.ALLOW_LIVE_PUBLISHING = False
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = False
    settings.AUTOMATION_ENABLED = True
    workspace_a.automation_enabled = True
    workspace_a.save()

    product, draft, asset, _ = _seed_ready_bundle(workspace_a, amazon_network)
    post = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=product,
        draft=draft,
        media_asset=asset,
        channel="instagram",
        content_kind="image",
        scheduled_for=timezone.now() - timedelta(minutes=2),
        idempotency_key=f"sched-gate-{product.id}",
        status=ScheduledPost.Status.READY,
        is_dry_run=False,
    )
    enqueue_job(
        workspace_a,
        AutomationJob.JobType.PUBLISH_POST,
        idempotency_key=f"publish_post:{post.id}",
        scheduled_for=timezone.now() - timedelta(minutes=1),
        payload={"scheduled_post_id": str(post.id)},
    )
    with patch("apps.automation.publisher._publish_to_meta") as mock_meta, patch(
        "apps.automation.publisher.send_workspace_telegram_message", return_value=True
    ) as mock_tg:
        _make_worker_client().post(
            "/api/v1/automation/worker/tick/",
            {"worker_id": "cf-gate-1", "dispatch_render_jobs": False},
            format="json",
        )
        # Re-queue same post & tick again — must prevent duplicate dry-run notification/post
        enqueue_job(
            workspace_a,
            AutomationJob.JobType.PUBLISH_POST,
            idempotency_key=f"publish_post_dup:{post.id}",
            scheduled_for=timezone.now() - timedelta(seconds=10),
            payload={"scheduled_post_id": str(post.id)},
        )
        _make_worker_client().post(
            "/api/v1/automation/worker/tick/",
            {"worker_id": "cf-gate-2", "dispatch_render_jobs": False},
            format="json",
        )

    assert mock_meta.call_count == 0
    assert mock_tg.call_count == 1
    assert PublishedPost.objects.filter(scheduled_post=post).count() == 0


@pytest.mark.django_db
def test_uncertain_live_publish_flags_reconciliation_and_blocks_retry(
    workspace_a, user_a, amazon_network, settings
):
    settings.DRY_RUN = False
    settings.ALLOW_LIVE_PUBLISHING = True
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = True
    settings.AUTOMATION_ENABLED = True
    workspace_a.preview_mode = False
    workspace_a.automation_enabled = True
    workspace_a.global_pause = False
    workspace_a.save()

    product, draft, asset, _ = _seed_ready_bundle(workspace_a, amazon_network)
    post = ScheduledPost.objects.create(
        workspace=workspace_a,
        product=product,
        draft=draft,
        media_asset=asset,
        channel="instagram",
        content_kind="image",
        scheduled_for=timezone.now() - timedelta(minutes=2),
        idempotency_key=f"sched-recon-{product.id}",
        status=ScheduledPost.Status.READY,
        is_dry_run=False,
    )
    job, _ = enqueue_job(
        workspace_a,
        AutomationJob.JobType.PUBLISH_POST,
        idempotency_key=f"publish_post:{post.id}",
        scheduled_for=timezone.now() - timedelta(minutes=1),
        payload={"scheduled_post_id": str(post.id)},
    )

    with patch(
        "apps.automation.publisher._publish_to_meta",
        side_effect=ConnectionError("Meta media_publish timed out"),
    ), patch("apps.automation.publisher.send_workspace_telegram_message", return_value=True):
        resp = _make_worker_client().post(
            "/api/v1/automation/worker/tick/",
            {"worker_id": "cf-live-uncertain", "dispatch_render_jobs": False},
            format="json",
        )

    assert resp.status_code == 200
    job.refresh_from_db()
    post.refresh_from_db()
    assert job.status == AutomationJob.Status.AWAITING_REVIEW
    assert job.requires_reconciliation is True
    assert post.status == ScheduledPost.Status.RECONCILING

    # Retry and manual dry-run are blocked until reconciled
    owner_client = _make_client(user_a)
    assert owner_client.post(f"/api/v1/automation/jobs/{job.id}/retry/").status_code == 409
    assert owner_client.post(f"/api/v1/automation/scheduled-posts/{post.id}/dry-run/").status_code == 409
