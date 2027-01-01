"""Regression tests for independent Instagram Organic Content Mode & Meta HTTP 400 fixes."""
from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings

from apps.accounts.models import Workspace, WorkspaceMember
from apps.analytics.models import NotificationChannel
from apps.automation.models import OrganicContentConfig, OrganicContentPost
from apps.automation.organic_planner import (
    ORGANIC_CATEGORIES,
    ORGANIC_TOPIC_LIBRARY,
    build_organic_post_draft,
    evaluate_organic_quality_gate,
)
from apps.automation.organic_service import (
    configure_organic_mode,
    ensure_daily_organic_plan,
    generate_organic_post,
    get_organic_analytics,
)
from apps.automation.publisher import (
    check_media_url_accessibility,
    classify_meta_error,
    normalize_instagram_image_url,
    publish_organic_post_to_instagram,
    reconcile_uncertain_meta_publish,
    validate_meta_token_live,
)
from apps.commerce.intake_v4 import handle_telegram_v4_command
from apps.publishing.models import SocialAccountConnection

User = get_user_model()


def _make_workspace_with_owner(slug: str = "org-test", chat_id: str = "999888777"):
    owner = User.objects.create_user(email=f"{slug}@example.com", password="pw")
    ws = Workspace.objects.create(
        name=f"WS {slug}",
        slug=f"ws-{slug}",
        owner=owner,
        global_pause=False,
    )
    WorkspaceMember.objects.create(workspace=ws, user=owner, role=WorkspaceMember.Role.OWNER, is_active=True)
    NotificationChannel.objects.create(
        workspace=ws,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        is_enabled=True,
        destination_id=chat_id,
    )
    return ws, owner


def _make_ig_connection(ws: Workspace):
    conn = SocialAccountConnection.objects.create(
        workspace=ws,
        provider=SocialAccountConnection.Provider.INSTAGRAM,
        external_account_id="17841400000000001",
        username="ismaa_products24l7",
        status=SocialAccountConnection.Status.CONNECTED,
        can_publish=True,
        is_selected=True,
    )
    conn.set_access_token("EAA_TEST_TOKEN_VALUE")
    conn.save()
    return conn


def test_planner_covers_all_8_categories_and_blocks_fabricated_claims():
    categories_present = {t["category"] for t in ORGANIC_TOPIC_LIBRARY}
    assert set(ORGANIC_CATEGORIES).issubset(categories_present)

    draft_en = build_organic_post_draft(language="en", content_format="carousel")
    assert draft_en["quality_passed"] is True
    assert len(draft_en["script_slides"]) >= 4

    draft_ta = build_organic_post_draft(language="ta", content_format="reel")
    assert draft_ta["quality_passed"] is True
    assert any("\u0b80" <= ch <= "\u0bff" for ch in draft_ta["caption"])

    bad_payload = dict(draft_en)
    bad_payload["caption"] = "Amazing deal! Buy now for ₹999 flat 50% off with 4.8/5 stars!"
    gate = evaluate_organic_quality_gate(bad_payload)
    assert gate["passed"] is False
    assert len(gate["errors"]) >= 2


def test_cloudinary_png_normalization_and_meta_error_classification():
    png_url = "https://res.cloudinary.com/demo/image/upload/v123/affiliatepilot/slide_01.png"
    assert normalize_instagram_image_url(png_url) == (
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/v123/affiliatepilot/slide_01.jpg"
    )
    already_jpg = "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/v123/slide_01.jpg"
    assert normalize_instagram_image_url(already_jpg) == already_jpg

    assert classify_meta_error({"code": 9007, "error_subcode": 2207027})["category"] == "container_not_ready"
    assert classify_meta_error({"code": 190})["category"] == "token_invalid"
    assert classify_meta_error({"code": 200})["category"] == "permission_missing"
    assert classify_meta_error({"code": 9})["category"] == "rate_limit"
    assert classify_meta_error({"code": 36003, "error_subcode": 2207009})["category"] == "media_invalid"


@patch("apps.automation.publisher.requests.head")
def test_media_url_accessibility_rejects_png_and_accepts_jpeg(mock_head):
    png_resp = MagicMock(status_code=200, headers={"Content-Type": "image/png", "Content-Length": "4096"})
    mock_head.return_value = png_resp
    res_bad = check_media_url_accessibility("https://res.cloudinary.com/demo/image/upload/test.png", expected_kind="image")
    assert res_bad["ok"] is False

    jpg_resp = MagicMock(status_code=200, headers={"Content-Type": "image/jpeg", "Content-Length": "120000"})
    mock_head.return_value = jpg_resp
    res_ok = check_media_url_accessibility("https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/test.jpg", expected_kind="image")
    assert res_ok["ok"] is True


@pytest.mark.django_db
def test_independent_planning_with_zero_products_and_idempotency():
    ws, _ = _make_workspace_with_owner("zero-prod")
    plan1 = ensure_daily_organic_plan(ws, target_date_ist=date(2027, 1, 15), enqueue_render=False)
    assert plan1["planned_count"] == 3
    plan2 = ensure_daily_organic_plan(ws, target_date_ist=date(2027, 1, 15), enqueue_render=False)
    assert plan2["planned_count"] == 0
    assert OrganicContentPost.objects.filter(workspace=ws).count() == 3
    assert all(p.is_dry_run for p in OrganicContentPost.objects.filter(workspace=ws))


@pytest.mark.django_db
def test_owner_only_live_authorization_and_dry_run_never_published():
    ws, owner = _make_workspace_with_owner("owner-gate")
    _make_ig_connection(ws)

    # Admin without owner role cannot authorize live
    denied = configure_organic_mode(
        ws,
        {"enabled": True, "live_publishing_enabled": True, "confirmation_phrase": OrganicContentConfig.LIVE_CONFIRMATION_PHRASE},
        actor_user=owner,
        actor_role="admin",
    )
    assert denied["ok"] is False

    # Owner without exact phrase cannot authorize live
    denied_phrase = configure_organic_mode(
        ws,
        {"enabled": True, "live_publishing_enabled": True, "confirmation_phrase": "yes"},
        actor_user=owner,
        actor_role="owner",
    )
    assert denied_phrase["ok"] is False

    # Dry-run must NEVER mark post as published
    gen = generate_organic_post(ws, content_format="carousel", language="en", enqueue_render=False)
    post = gen["post"]
    post.media_urls = [
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/s1.jpg",
        "https://res.cloudinary.com/demo/image/upload/f_jpg,q_90/s2.jpg",
    ]
    post.save(update_fields=["media_urls"])
    dry = publish_organic_post_to_instagram(post, dry_run_override=True)
    assert dry["ok"] is True
    assert dry["published_to_meta"] is False
    post.refresh_from_db()
    assert post.status != OrganicContentPost.Status.PUBLISHED
    assert post.platform_post_id == ""


@pytest.mark.django_db
@override_settings(
    DRY_RUN=False,
    ALLOW_LIVE_PUBLISHING=True,
    ENABLE_SCHEDULED_LIVE_PUBLISHING=True,
    AUTOMATION_ENABLED=True,
)
@patch("apps.automation.publisher.requests.get")
@patch("apps.automation.publisher.requests.post")
@patch("apps.automation.publisher.requests.head")
def test_live_carousel_publish_and_reconciliation(mock_head, mock_post, mock_get):
    ws, owner = _make_workspace_with_owner("live-carousel")
    conn = _make_ig_connection(ws)
    configure_organic_mode(
        ws,
        {"enabled": True, "live_publishing_enabled": True, "confirmation_phrase": OrganicContentConfig.LIVE_CONFIRMATION_PHRASE},
        actor_user=owner,
        actor_role="owner",
    )
    post = generate_organic_post(ws, content_format="carousel", language="en", enqueue_render=False)["post"]
    post.is_dry_run = False
    post.media_urls = [
        "https://res.cloudinary.com/demo/image/upload/v1/s1.png",
        "https://res.cloudinary.com/demo/image/upload/v1/s2.png",
    ]
    post.save(update_fields=["is_dry_run", "media_urls"])

    mock_head.return_value = MagicMock(status_code=200, headers={"Content-Type": "image/jpeg", "Content-Length": "90000"})
    mock_get.side_effect = [
        MagicMock(status_code=200, content=b"{}", json=lambda: {"id": "17841400000000001", "username": "ismaa_products24l7"}),
        MagicMock(status_code=200, content=b"{}", json=lambda: {"data": [{"quota_usage": 2, "config": {"quota_total": 50}}]}),
        MagicMock(status_code=200, content=b"{}", json=lambda: {"status_code": "FINISHED", "status": "ok"}),
        MagicMock(status_code=200, content=b"{}", json=lambda: {"permalink": "https://www.instagram.com/p/ABC123/"}),
    ]
    mock_post.side_effect = [
        MagicMock(status_code=200, json=lambda: {"id": "child_1"}),
        MagicMock(status_code=200, json=lambda: {"id": "child_2"}),
        MagicMock(status_code=200, json=lambda: {"id": "parent_99"}),
        MagicMock(status_code=200, json=lambda: {"id": "ig_media_777"}),
    ]

    res = publish_organic_post_to_instagram(post, poll_interval_seconds=0, max_poll_attempts=2)
    assert res["ok"] is True
    assert res["platform_post_id"] == "ig_media_777"
    assert res["published_url"] == "https://www.instagram.com/p/ABC123/"

    # Verify reconciliation matches caption cleanly
    mock_get.side_effect = [
        MagicMock(status_code=200, content=b"{}", json=lambda: {"status_code": "PUBLISHED", "status": "ok"}),
        MagicMock(status_code=200, content=b"{}", json=lambda: {"data": [{"id": "ig_media_777", "caption": post.caption, "permalink": "https://www.instagram.com/p/ABC123/"}]}),
    ]
    rec = reconcile_uncertain_meta_publish(conn, "parent_99", post.caption)
    assert rec["published"] is True
    assert rec["platform_post_id"] == "ig_media_777"

    an = get_organic_analytics(ws)
    assert an["live_published_count"] == 1
    assert an["reach"] is None  # never fabricated


@pytest.mark.django_db
def test_telegram_organic_commands_and_rbac():
    ws, owner = _make_workspace_with_owner("tg-org", chat_id="555444333")
    r_on = handle_telegram_v4_command("555444333", "/autopilot_on", actor_user=owner)
    assert r_on["ok"] is True and "DRY_RUN" in r_on["reply"]

    r_gen = handle_telegram_v4_command("555444333", "/generate reel ta", actor_user=owner)
    assert r_gen["ok"] is True

    r_q = handle_telegram_v4_command("555444333", "/queue", actor_user=owner)
    assert r_q["ok"] is True and r_q["count"] >= 1

    r_an = handle_telegram_v4_command("555444333", "/analytics", actor_user=owner)
    assert r_an["ok"] is True and "Unavailable" in r_an["reply"]

    r_status = handle_telegram_v4_command("555444333", "/status", actor_user=owner)
    assert r_status["ok"] is True and "Organic Content Mode: ON" in r_status["reply"]

    r_off = handle_telegram_v4_command("555444333", "/autopilot_off", actor_user=owner)
    assert r_off["ok"] is True
    assert OrganicContentConfig.objects.get(workspace=ws).enabled is False
