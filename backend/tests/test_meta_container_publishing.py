"""Regression tests for async Meta container readiness polling, diagnostics, and publishing safety.

All Meta Graph API calls are strictly mocked; zero real network/Instagram publishing requests are made.
"""
from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.utils import timezone

from apps.accounts.models import AuditLog, Workspace
from apps.analytics.models import Notification, NotificationChannel
from apps.automation.models import AutomationJob, PublishedPost, ScheduledPost
from apps.automation.publisher import (
    CONTAINER_PROCESSING_TIMEOUT_SECONDS,
    META_GRAPH_HOST,
    execute_publish_post_job,
    parse_meta_error_response,
    validate_scheduled_post_for_execution,
)
from apps.automation.queue import claim_job_by_id, enqueue_job
from apps.automation.serializers import ScheduledPostSerializer
from apps.commerce.models import Product
from apps.content.models import ContentDraft, MediaAsset
from apps.publishing.models import SocialAccountConnection


RAW_TEST_TOKEN = "EAAG_TEST_SUPER_SECRET_TOKEN_987654321"


def _make_response(status_code: int, body: dict | None = None, text: str = "") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    payload = body if body is not None else {}
    resp.content = b"{}" if body is not None else (text.encode("utf-8") if text else b"")
    resp.text = text or (str(payload) if payload else "")
    resp.json.return_value = payload
    return resp


def _make_post_router(
    meta_handler,
    telegram_handler=None,
):
    """Return a single URL-aware requests.post side_effect routing Meta and Telegram cleanly."""

    def _route(url, data=None, json=None, timeout=None):
        if "api.telegram.org" in url:
            if telegram_handler is not None:
                return telegram_handler(url, data=data, json=json, timeout=timeout)
            return _make_response(200, {"ok": True})
        if META_GRAPH_HOST in url:
            return meta_handler(url, data=data, json=json, timeout=timeout)
        raise AssertionError(f"Unexpected unmocked POST request to {url}")

    return _route


def _enable_live_gates(ws: Workspace, settings) -> None:
    settings.DRY_RUN = False
    settings.ALLOW_LIVE_PUBLISHING = True
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = True
    settings.AUTOMATION_ENABLED = True
    settings.TELEGRAM_BOT_TOKEN = "tg-test-token"
    ws.preview_mode = False
    ws.automation_enabled = True
    ws.global_pause = False
    ws.save(update_fields=["preview_mode", "automation_enabled", "global_pause"])


def _seed_live_bundle(
    ws: Workspace,
    network,
    *,
    content_kind: str = "reel",
    is_dry_run: bool = False,
    storage_url: str | None = None,
    width: int | None = None,
    height: int | None = None,
    codec_info: dict | None = None,
    token_type: str = "USER",
    access_token: str = RAW_TEST_TOKEN,
):
    product = Product.objects.create(
        workspace=ws,
        network=network,
        title="Studio Monitor Headphones",
        merchant="Flipkart",
        category="electronics",
        description="Studio reference closed-back headphones with detachable cable.",
        current_price="2499.00",
        original_price="2999.00",
        source_url="https://example.com/headphones",
        affiliate_url="https://example.com/headphones?tag=demo",
        status=Product.Status.APPROVED,
    )
    draft = ContentDraft.objects.create(
        workspace=ws,
        product=product,
        language="en",
        short_caption="Studio Monitor Headphones — crisp studio monitoring sound.",
        affiliate_disclosure="Affiliate link: we may earn a commission.",
        approval_status=ContentDraft.ApprovalStatus.APPROVED,
        script_validation_passed=True,
    )
    is_reel = content_kind == "reel"
    asset = MediaAsset.objects.create(
        workspace=ws,
        product=product,
        asset_type=MediaAsset.AssetType.VIDEO if is_reel else MediaAsset.AssetType.IMAGE,
        storage_url=storage_url
        or (
            "https://res.cloudinary.com/demo/video/upload/v1/reel.mp4"
            if is_reel
            else "https://res.cloudinary.com/demo/image/upload/v1/promo.png"
        ),
        cloudinary_public_id=f"demo/{product.id}-{content_kind}",
        width=width if width is not None else 1080,
        height=height if height is not None else (1920 if is_reel else 1080),
        duration_seconds=18.0 if is_reel else None,
        codec_info=codec_info
        if codec_info is not None
        else (
            {
                "kind": "rendered_reel",
                "video_codec": "h264",
                "audio_codec": "aac",
                "rights_verified": True,
            }
            if is_reel
            else {"kind": "rendered_promo", "rights_verified": True}
        ),
    )
    SocialAccountConnection.objects.filter(
        workspace=ws, provider=SocialAccountConnection.Provider.INSTAGRAM
    ).delete()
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
        metadata={"token_type": token_type},
    )
    ig.set_access_token(access_token)
    ig.save()
    NotificationChannel.objects.get_or_create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        defaults={"destination_id": "123456789", "is_enabled": True},
    )
    post = ScheduledPost.objects.create(
        workspace=ws,
        product=product,
        draft=draft,
        media_asset=asset,
        channel="instagram",
        content_kind=content_kind,
        scheduled_for=timezone.now() - timedelta(minutes=1),
        idempotency_key=f"meta-container-{product.id}-{content_kind}",
        status=ScheduledPost.Status.READY,
        is_dry_run=is_dry_run,
    )
    job, _ = enqueue_job(
        ws,
        AutomationJob.JobType.PUBLISH_POST,
        idempotency_key=f"publish_post:{post.id}",
        scheduled_for=timezone.now() - timedelta(seconds=10),
        payload={"scheduled_post_id": str(post.id), "is_dry_run": is_dry_run},
    )
    return product, draft, asset, ig, post, job


@pytest.mark.django_db
def test_reel_polls_in_progress_then_finished_before_media_publish(
    workspace_a, amazon_network, settings
):
    _enable_live_gates(workspace_a, settings)
    _, _, _, _, post, job = _seed_live_bundle(workspace_a, amazon_network, content_kind="reel")
    claimed = claim_job_by_id(str(job.id), worker_id="meta-worker-1", lease_seconds=180)
    assert claimed is not None

    call_log: list[tuple[str, str]] = []

    def fake_meta_post(url, data=None, json=None, timeout=None):
        call_log.append(("POST", url))
        if url.endswith("/media"):
            assert f"https://{META_GRAPH_HOST}/" in url
            assert data["media_type"] == "REELS"
            assert data["video_url"].startswith("https://res.cloudinary.com/")
            return _make_response(200, {"id": "178999000111222"})
        if url.endswith("/media_publish"):
            assert data["creation_id"] == "178999000111222"
            return _make_response(200, {"id": "180111222333444"})
        raise AssertionError(f"Unexpected Meta POST: {url}")

    status_seq = iter(
        [
            _make_response(200, {"status_code": "IN_PROGRESS", "status": "Uploading"}),
            _make_response(200, {"status_code": "FINISHED", "status": "Ready"}),
            _make_response(200, {"permalink": "https://www.instagram.com/reel/TEST123/"}),
        ]
    )

    def fake_get(url, params=None, timeout=None):
        call_log.append(("GET", url))
        if "178999000111222" in url:
            assert params["fields"] == "status_code,status"
        return next(status_seq)

    tg_calls: list[str] = []

    def fake_tg_post(url, data=None, json=None, timeout=None):
        tg_calls.append(url)
        return _make_response(200, {"ok": True})

    with patch(
        "requests.post",
        side_effect=_make_post_router(fake_meta_post, fake_tg_post),
    ), patch(
        "apps.automation.publisher.requests.get", side_effect=fake_get
    ), patch("apps.automation.publisher.time.sleep") as mock_sleep:
        res = execute_publish_post_job(claimed, worker_id="meta-worker-1")

    assert res["ok"] is True
    assert res["published_to_meta"] is True
    assert mock_sleep.call_count >= 1

    # Strict call ordering: create -> poll (IN_PROGRESS) -> poll (FINISHED) -> publish -> permalink
    meta_calls = [(m, u) for m, u in call_log if META_GRAPH_HOST in u]
    assert meta_calls[0][0] == "POST" and meta_calls[0][1].endswith("/media")
    assert meta_calls[1][0] == "GET" and "178999000111222" in meta_calls[1][1]
    assert meta_calls[2][0] == "GET" and "178999000111222" in meta_calls[2][1]
    assert meta_calls[3][0] == "POST" and meta_calls[3][1].endswith("/media_publish")

    job.refresh_from_db()
    post.refresh_from_db()
    assert job.status == AutomationJob.Status.COMPLETED
    assert job.payload["meta_creation_id"] == "178999000111222"
    assert job.payload["meta_container_status"] == "FINISHED"
    assert job.payload["meta_container_poll_count"] == 2
    assert post.status == ScheduledPost.Status.PUBLISHED

    pub = PublishedPost.objects.get(scheduled_post=post)
    assert pub.platform_post_id == "180111222333444"
    assert pub.published_url == "https://www.instagram.com/reel/TEST123/"
    assert pub.is_dry_run is False


@pytest.mark.django_db
@pytest.mark.parametrize("terminal_status", ["ERROR", "EXPIRED"])
def test_container_error_and_expired_never_call_media_publish(
    workspace_a, amazon_network, settings, terminal_status
):
    _enable_live_gates(workspace_a, settings)
    _, _, _, _, post, job = _seed_live_bundle(workspace_a, amazon_network, content_kind="reel")
    claimed = claim_job_by_id(str(job.id), worker_id="meta-worker-err", lease_seconds=180)

    def fake_meta_post(url, data=None, json=None, timeout=None):
        if url.endswith("/media"):
            return _make_response(200, {"id": "178999000333444"})
        raise AssertionError(f"media_publish must NOT be called when container is {terminal_status}: {url}")

    def fake_get(url, params=None, timeout=None):
        return _make_response(
            200,
            {"status_code": terminal_status, "status": f"Media rejected ({terminal_status})"},
        )

    tg_calls: list[str] = []

    def fake_tg_post(url, data=None, json=None, timeout=None):
        tg_calls.append(url)
        return _make_response(200, {"ok": True})

    with patch(
        "requests.post",
        side_effect=_make_post_router(fake_meta_post, fake_tg_post),
    ), patch("apps.automation.publisher.requests.get", side_effect=fake_get):
        res = execute_publish_post_job(claimed, worker_id="meta-worker-err")

    assert res["ok"] is False
    assert res["status"] == "failed"
    assert PublishedPost.objects.filter(scheduled_post=post).count() == 0

    job.refresh_from_db()
    post.refresh_from_db()
    assert job.status == AutomationJob.Status.FAILED
    assert job.requires_reconciliation is False
    assert job.payload["meta_creation_id"] == "178999000333444"
    assert job.payload["meta_container_status"] == terminal_status
    assert job.payload["meta_error"]["type"] == f"Container{terminal_status.title()}"
    assert post.status == ScheduledPost.Status.FAILED
    assert len(tg_calls) == 1


@pytest.mark.django_db
def test_container_deferral_reuses_existing_creation_id_on_resume(
    workspace_a, amazon_network, settings
):
    _enable_live_gates(workspace_a, settings)
    _, _, _, _, post, job = _seed_live_bundle(workspace_a, amazon_network, content_kind="reel")

    # Tick 1: Container stays IN_PROGRESS -> safely deferred to future tick with creation_id saved.
    claimed_1 = claim_job_by_id(str(job.id), worker_id="worker-tick-1", lease_seconds=180)
    create_calls = 0
    publish_calls = 0

    def fake_post_tick_1(url, data=None, json=None, timeout=None):
        nonlocal create_calls, publish_calls
        if url.endswith("/media"):
            create_calls += 1
            return _make_response(200, {"id": "178999000555666"})
        if url.endswith("/media_publish"):
            publish_calls += 1
            return _make_response(200, {"id": "SHOULD_NOT_PUBLISH"})
        raise AssertionError(f"Unexpected Meta POST: {url}")

    def fake_get_in_progress(url, params=None, timeout=None):
        return _make_response(200, {"status_code": "IN_PROGRESS", "status": "Encoding"})

    with patch("apps.automation.publisher.CONTAINER_MAX_POLL_ATTEMPTS", 2), patch(
        "apps.automation.publisher.CONTAINER_POLL_INTERVAL_SECONDS", 0
    ), patch("requests.post", side_effect=_make_post_router(fake_post_tick_1)), patch(
        "apps.automation.publisher.requests.get", side_effect=fake_get_in_progress
    ):
        res_1 = execute_publish_post_job(claimed_1, worker_id="worker-tick-1")

    assert res_1["ok"] is True
    assert res_1["deferred"] is True
    assert res_1["status"] == "queued"
    assert res_1["creation_id"] == "178999000555666"
    assert create_calls == 1
    assert publish_calls == 0

    job.refresh_from_db()
    post.refresh_from_db()
    assert job.status == AutomationJob.Status.QUEUED
    assert job.payload["meta_creation_id"] == "178999000555666"
    assert job.payload["stage"] == "awaiting_container_ready"
    assert job.payload["meta_container_defer_count"] == 1
    assert job.requires_reconciliation is False
    assert post.status == ScheduledPost.Status.PREPARING

    # Serializer exposes processing_container state for the UI.
    summary = ScheduledPostSerializer(post).data["execution_summary"]
    assert summary["mode"] == "processing_container"
    assert summary["meta_creation_id"] == "178999000555666"
    assert summary["meta_container_status"] == "IN_PROGRESS"

    # Tick 2: Resumes with EXACT same creation_id (zero calls to /media!) and publishes when FINISHED.
    claimed_2 = claim_job_by_id(str(job.id), worker_id="worker-tick-2", lease_seconds=180)
    assert claimed_2 is not None

    def fake_post_tick_2(url, data=None, json=None, timeout=None):
        nonlocal create_calls, publish_calls
        if url.endswith("/media"):
            create_calls += 1
            raise AssertionError("Must reuse existing meta_creation_id instead of creating a new container!")
        if url.endswith("/media_publish"):
            publish_calls += 1
            assert data["creation_id"] == "178999000555666"
            return _make_response(200, {"id": "180999888777666"})
        raise AssertionError(f"Unexpected Meta POST: {url}")

    def fake_get_finished(url, params=None, timeout=None):
        if "180999888777666" in url:
            return _make_response(200, {"permalink": "https://www.instagram.com/reel/RESUMED/"})
        return _make_response(200, {"status_code": "FINISHED", "status": "Ready"})

    with patch("requests.post", side_effect=_make_post_router(fake_post_tick_2)), patch(
        "apps.automation.publisher.requests.get", side_effect=fake_get_finished
    ):
        res_2 = execute_publish_post_job(claimed_2, worker_id="worker-tick-2")

    assert res_2["ok"] is True
    assert res_2["published_to_meta"] is True
    assert create_calls == 1
    assert publish_calls == 1
    assert PublishedPost.objects.get(scheduled_post=post).platform_post_id == "180999888777666"


@pytest.mark.django_db
def test_container_processing_timeout_stops_before_media_publish(
    workspace_a, amazon_network, settings
):
    _enable_live_gates(workspace_a, settings)
    _, _, _, _, post, job = _seed_live_bundle(workspace_a, amazon_network, content_kind="reel")
    job.payload = {
        **(job.payload or {}),
        "meta_creation_id": "178999000777888",
        "meta_container_created_at": (
            timezone.now() - timedelta(seconds=CONTAINER_PROCESSING_TIMEOUT_SECONDS + 30)
        ).isoformat(),
    }
    job.save(update_fields=["payload"])
    claimed = claim_job_by_id(str(job.id), worker_id="worker-timeout", lease_seconds=180)

    def forbid_meta_post(url, data=None, json=None, timeout=None):
        raise AssertionError("Must not call /media or /media_publish on container timeout!")

    with patch("requests.post", side_effect=_make_post_router(forbid_meta_post)), patch(
        "apps.automation.publisher.requests.get",
        return_value=_make_response(200, {"status_code": "IN_PROGRESS", "status": "Still processing"}),
    ):
        res = execute_publish_post_job(claimed, worker_id="worker-timeout")

    assert res["ok"] is False
    assert res["status"] == "failed"
    assert PublishedPost.objects.filter(scheduled_post=post).count() == 0
    job.refresh_from_db()
    assert job.status == AutomationJob.Status.FAILED
    assert job.payload["meta_error"]["type"] == "ContainerProcessingTimeout"


@pytest.mark.django_db
def test_successful_image_publishing_uses_image_url_and_graph_facebook_host(
    workspace_a, amazon_network, settings
):
    _enable_live_gates(workspace_a, settings)
    _, _, _, _, post, job = _seed_live_bundle(workspace_a, amazon_network, content_kind="image")
    claimed = claim_job_by_id(str(job.id), worker_id="worker-img", lease_seconds=180)

    def fake_meta_post(url, data=None, json=None, timeout=None):
        assert url.startswith(f"https://{META_GRAPH_HOST}/")
        if url.endswith("/media"):
            assert "image_url" in data and "video_url" not in data and "media_type" not in data
            return _make_response(200, {"id": "178999000999001"})
        if url.endswith("/media_publish"):
            assert data["creation_id"] == "178999000999001"
            return _make_response(200, {"id": "180999000999002"})
        raise AssertionError(f"Unexpected Meta POST: {url}")

    def fake_get(url, params=None, timeout=None):
        if "180999000999002" in url:
            return _make_response(200, {"permalink": "https://www.instagram.com/p/IMG123/"})
        return _make_response(200, {"status_code": "FINISHED", "status": "Ready"})

    with patch("requests.post", side_effect=_make_post_router(fake_meta_post)), patch(
        "apps.automation.publisher.requests.get", side_effect=fake_get
    ):
        res = execute_publish_post_job(claimed, worker_id="worker-img")

    assert res["ok"] is True
    assert res["published_to_meta"] is True
    pub = PublishedPost.objects.get(scheduled_post=post)
    assert pub.platform_post_id == "180999000999002"
    assert pub.published_url == "https://www.instagram.com/p/IMG123/"


@pytest.mark.django_db
def test_media_publish_http_400_records_sanitized_diagnostics_and_flags_reconciliation(
    workspace_a, amazon_network, settings
):
    _enable_live_gates(workspace_a, settings)
    _, _, _, _, post, job = _seed_live_bundle(workspace_a, amazon_network, content_kind="reel")
    claimed = claim_job_by_id(str(job.id), worker_id="worker-400", lease_seconds=180)

    error_body = {
        "error": {
            "message": f"Media ID is not available (token={RAW_TEST_TOKEN}, code=OAUTH_SECRET_CODE_777)",
            "type": "OAuthException",
            "code": 9007,
            "error_subcode": 2207027,
            "fbtrace_id": "AZtrace_12345_XYZ",
            "error_user_title": "Cannot Publish",
            "error_user_msg": "The media is not ready for publishing.",
        }
    }

    def fake_meta_post(url, data=None, json=None, timeout=None):
        if url.endswith("/media"):
            return _make_response(200, {"id": "178999000400400"})
        if url.endswith("/media_publish"):
            return _make_response(400, error_body)
        raise AssertionError(f"Unexpected Meta POST: {url}")

    telegram_texts: list[str] = []

    def fake_tg_post(url, json=None, data=None, timeout=None):
        telegram_texts.append(str((json or data or {}).get("text", "")))
        return _make_response(200, {"ok": True})

    with patch(
        "requests.post",
        side_effect=_make_post_router(fake_meta_post, fake_tg_post),
    ), patch(
        "apps.automation.publisher.requests.get",
        return_value=_make_response(200, {"status_code": "FINISHED", "status": "Ready"}),
    ):
        res = execute_publish_post_job(claimed, worker_id="worker-400")

    assert res["ok"] is False
    assert res["status"] == "awaiting_review"
    assert res["requires_reconciliation"] is True
    assert PublishedPost.objects.filter(scheduled_post=post).count() == 0

    job.refresh_from_db()
    post.refresh_from_db()
    assert job.status == AutomationJob.Status.AWAITING_REVIEW
    assert job.requires_reconciliation is True
    assert post.status == ScheduledPost.Status.RECONCILING

    diag = job.payload["meta_error"]
    assert diag["stage"] == "media_publish"
    assert diag["http_status"] == 400
    assert diag["code"] == 9007
    assert diag["error_subcode"] == 2207027
    assert diag["type"] == "OAuthException"
    assert diag["fbtrace_id"] == "AZtrace_12345_XYZ"

    # Strict credential leakage protection across DB payload, job error, post, AuditLog, and Telegram.
    assert RAW_TEST_TOKEN not in str(diag)
    assert "OAUTH_SECRET_CODE_777" not in str(diag)
    assert RAW_TEST_TOKEN not in job.failure_reason
    assert "OAUTH_SECRET_CODE_777" not in job.failure_reason
    assert RAW_TEST_TOKEN not in post.skip_reason
    assert "OAUTH_SECRET_CODE_777" not in post.skip_reason
    assert telegram_texts
    tg_msg = telegram_texts[0]
    assert "Meta error 9007" in tg_msg and "9007" in tg_msg
    assert "2207027" in tg_msg
    assert "OAuthException" in tg_msg
    assert "AZtrace_12345_XYZ" in tg_msg
    assert RAW_TEST_TOKEN not in tg_msg
    assert "OAUTH_SECRET_CODE_777" not in tg_msg
    audit = AuditLog.objects.filter(
        workspace=workspace_a, action="automation.publish.reconciliation_required"
    ).first()
    assert audit is not None
    assert RAW_TEST_TOKEN not in str(audit.metadata)

    # Serializer exposes structured meta_error to Publishing Queue UI.
    summary = ScheduledPostSerializer(post).data["execution_summary"]
    assert summary["mode"] == "reconciliation_required"
    assert summary["meta_error"]["code"] == 9007
    assert summary["meta_error"]["error_subcode"] == 2207027
    assert summary["meta_error"]["fbtrace_id"] == "AZtrace_12345_XYZ"


@pytest.mark.django_db
def test_already_published_container_and_reconciling_post_never_retry_or_duplicate(
    workspace_a, amazon_network, settings
):
    _enable_live_gates(workspace_a, settings)
    _, _, _, _, post, job = _seed_live_bundle(workspace_a, amazon_network, content_kind="reel")
    job.payload = {**(job.payload or {}), "meta_creation_id": "178999000888999"}
    job.save(update_fields=["payload"])
    claimed = claim_job_by_id(str(job.id), worker_id="worker-dup", lease_seconds=180)

    # Case 1: Container reports status_code=PUBLISHED -> NEVER call media_publish, flag reconciliation.
    def forbid_meta_post(url, data=None, json=None, timeout=None):
        raise AssertionError("media_publish must NOT be called when status_code=PUBLISHED")

    with patch("requests.post", side_effect=_make_post_router(forbid_meta_post)), patch(
        "apps.automation.publisher.requests.get",
        return_value=_make_response(200, {"status_code": "PUBLISHED", "status": "Already published"}),
    ):
        res = execute_publish_post_job(claimed, worker_id="worker-dup")

    assert res["ok"] is False
    assert res["requires_reconciliation"] is True
    assert PublishedPost.objects.filter(scheduled_post=post).count() == 0

    post.refresh_from_db()
    job.refresh_from_db()
    assert post.status == ScheduledPost.Status.RECONCILING
    assert job.requires_reconciliation is True

    # Case 2: Existing reconciling post/job must NEVER be retried or altered.
    prev_skip = post.skip_reason
    with patch(
        "apps.automation.publisher.requests.post",
        side_effect=AssertionError("Reconciling job must never hit Meta!"),
    ), patch(
        "apps.automation.publisher.requests.get",
        side_effect=AssertionError("Reconciling job must never hit Meta!"),
    ):
        res_2 = execute_publish_post_job(job, worker_id="worker-dup-2")

    assert res_2["ok"] is False
    assert res_2["status"] == "awaiting_review"
    assert res_2["requires_reconciliation"] is True
    post.refresh_from_db()
    assert post.status == ScheduledPost.Status.RECONCILING
    assert post.skip_reason == prev_skip


@pytest.mark.django_db
def test_dry_run_and_mid_flight_workspace_pause_block_media_publish(
    workspace_a, amazon_network, settings
):
    # Part A: DRY_RUN post never touches Meta even if global server flags are open.
    _enable_live_gates(workspace_a, settings)
    _, _, _, _, dry_post, dry_job = _seed_live_bundle(
        workspace_a, amazon_network, content_kind="reel", is_dry_run=True
    )
    claimed_dry = claim_job_by_id(str(dry_job.id), worker_id="worker-dry", lease_seconds=180)
    def forbid_dry_meta_post(url, data=None, json=None, timeout=None):
        raise AssertionError("DRY_RUN must never call Meta POST")

    with patch("requests.post", side_effect=_make_post_router(forbid_dry_meta_post)), patch(
        "apps.automation.publisher.requests.get",
        side_effect=AssertionError("DRY_RUN must never call Meta GET"),
    ):
        dry_res = execute_publish_post_job(claimed_dry, worker_id="worker-dry")

    assert dry_res["ok"] is True
    assert dry_res["dry_run"] is True
    assert dry_res["published_to_meta"] is False
    assert PublishedPost.objects.filter(scheduled_post=dry_post).count() == 0

    # Part B: Workspace paused RIGHT before media_publish (after container returns FINISHED).
    _, _, _, _, live_post, live_job = _seed_live_bundle(
        workspace_a, amazon_network, content_kind="image", is_dry_run=False
    )
    claimed_live = claim_job_by_id(str(live_job.id), worker_id="worker-pause", lease_seconds=180)

    def fake_meta_post(url, data=None, json=None, timeout=None):
        if url.endswith("/media"):
            return _make_response(200, {"id": "178999000123123"})
        raise AssertionError("media_publish must NOT be called after workspace is paused!")

    def fake_get_and_pause(url, params=None, timeout=None):
        Workspace.objects.filter(id=workspace_a.id).update(global_pause=True)
        return _make_response(200, {"status_code": "FINISHED", "status": "Ready"})

    with patch("requests.post", side_effect=_make_post_router(fake_meta_post)), patch(
        "apps.automation.publisher.requests.get", side_effect=fake_get_and_pause
    ):
        pause_res = execute_publish_post_job(claimed_live, worker_id="worker-pause")

    assert pause_res["ok"] is False
    assert pause_res["dry_run"] is True
    assert PublishedPost.objects.filter(scheduled_post=live_post).count() == 0
    live_job.refresh_from_db()
    assert live_job.error_class == "LivePublishingBlocked"


@pytest.mark.django_db
def test_media_and_token_validation_guards(workspace_a, amazon_network, settings):
    _enable_live_gates(workspace_a, settings)

    # Rejects http:// non-HTTPS URL for live Reel
    _, _, _, _, http_post, _ = _seed_live_bundle(
        workspace_a,
        amazon_network,
        content_kind="reel",
        storage_url="http://res.cloudinary.com/demo/video/upload/v1/reel.mp4",
    )
    res_http = validate_scheduled_post_for_execution(http_post)
    assert res_http["valid"] is False
    assert any("https" in e.lower() for e in res_http["errors"])

    # Rejects non-Cloudinary host for live post
    _, _, _, _, non_cld_post, _ = _seed_live_bundle(
        workspace_a,
        amazon_network,
        content_kind="image",
        storage_url="https://example.org/promo.png",
    )
    res_cld = validate_scheduled_post_for_execution(non_cld_post)
    assert res_cld["valid"] is False
    assert any("cloudinary" in e.lower() for e in res_cld["errors"])

    # Rejects non-1080x1920 or non-H.264/AAC Reel
    _, _, _, _, bad_reel_post, _ = _seed_live_bundle(
        workspace_a,
        amazon_network,
        content_kind="reel",
        width=720,
        height=1280,
        codec_info={
            "kind": "rendered_reel",
            "video_codec": "vp9",
            "audio_codec": "opus",
            "rights_verified": True,
        },
    )
    res_reel = validate_scheduled_post_for_execution(bad_reel_post)
    assert res_reel["valid"] is False
    joined = " ".join(res_reel["errors"]).lower()
    assert "1080x1920" in joined and "h.264" in joined and "aac" in joined

    # Standalone parser redacts access tokens embedded anywhere in Meta JSON
    diag = parse_meta_error_response(
        _make_response(
            400,
            {
                "error": {
                    "message": f"Invalid parameter access_token={RAW_TEST_TOKEN}",
                    "code": 100,
                    "error_subcode": 33,
                    "type": "GraphMethodException",
                    "fbtrace_id": "TRACE_ABC",
                    "error_user_msg": f"Bad token {RAW_TEST_TOKEN}",
                }
            },
        ),
        "media_publish",
        access_token=RAW_TEST_TOKEN,
    )
    assert RAW_TEST_TOKEN not in str(diag)
    assert diag["code"] == 100
    assert diag["error_subcode"] == 33
    assert diag["fbtrace_id"] == "TRACE_ABC"


@pytest.mark.django_db
def test_incompatible_token_type_rejected_before_meta_call(
    workspace_a, amazon_network, settings
):
    _enable_live_gates(workspace_a, settings)
    _, _, _, _, _, bad_tok_job = _seed_live_bundle(
        workspace_a,
        amazon_network,
        content_kind="image",
        token_type="IG_USER",
    )
    claimed_tok = claim_job_by_id(str(bad_tok_job.id), worker_id="worker-tok", lease_seconds=180)
    meta_calls: list[str] = []

    def fake_meta_post(url, data=None, json=None, timeout=None):
        meta_calls.append(url)
        raise AssertionError(f"Meta POST must not be called for incompatible token_type: {url}")

    with patch("requests.post", side_effect=_make_post_router(fake_meta_post)):
        res_tok = execute_publish_post_job(claimed_tok, worker_id="worker-tok")
    assert res_tok["ok"] is False
    assert len(meta_calls) == 0
    bad_tok_job.refresh_from_db()
    assert "token_type" in bad_tok_job.failure_reason.lower()
