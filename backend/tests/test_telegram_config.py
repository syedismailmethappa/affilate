"""Regression tests for Telegram NotificationChannel configuration, RBAC, workspace isolation,
deduplication, encrypted token override preservation, and test-message readiness.
"""
from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog, User, WorkspaceMember
from apps.analytics.models import NotificationChannel
from apps.analytics.services import get_telegram_workspace_status


def _make_member(workspace, email: str, role: str):
    user = User.objects.create_user(email=email, password="StrongPassword!123")
    WorkspaceMember.objects.create(workspace=workspace, user=user, role=role, is_active=True)
    return user


@pytest.mark.django_db
def test_telegram_channel_requires_auth_and_admin_or_owner(settings, user_a, workspace_a):
    settings.TELEGRAM_BOT_TOKEN = "123456:SERVER_SECRET_TOKEN"
    viewer = _make_member(workspace_a, "viewer@alpha.example", WorkspaceMember.Role.VIEWER)
    editor = _make_member(workspace_a, "editor@alpha.example", WorkspaceMember.Role.EDITOR)
    admin = _make_member(workspace_a, "admin@alpha.example", WorkspaceMember.Role.ADMIN)

    existing = NotificationChannel.objects.create(
        workspace=workspace_a,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="-1001234567890",
        is_enabled=True,
        daily_report_time_ist="22:00",
    )

    client = APIClient()
    # Unauthenticated requests rejected
    assert client.get(f"/api/v1/analytics/notification-channels/?workspace={workspace_a.id}").status_code == 401
    assert (
        client.post(
            "/api/v1/analytics/notification-channels/",
            {
                "workspace": str(workspace_a.id),
                "channel_type": "telegram",
                "destination_id": "-1009999999999",
                "is_enabled": True,
                "daily_report_time_ist": "22:00",
            },
            format="json",
        ).status_code
        == 401
    )

    # Viewer and editor cannot list, create, update, or test
    for restricted in (viewer, editor):
        client.force_authenticate(user=restricted)
        response = client.get("/api/v1/analytics/notification-channels/")
        assert response.status_code == 200
        assert response.data["count"] == 0
        assert response.data["results"] == []
        assert client.get(f"/api/v1/analytics/notification-channels/?workspace={workspace_a.id}").status_code == 403
        assert (
            client.post(
                "/api/v1/analytics/notification-channels/",
                {
                    "workspace": str(workspace_a.id),
                    "channel_type": "telegram",
                    "destination_id": "-1009999999999",
                    "is_enabled": True,
                    "daily_report_time_ist": "21:30",
                },
                format="json",
            ).status_code
            == 403
        )
        original_destination = existing.destination_id
        assert (
            client.patch(
                f"/api/v1/analytics/notification-channels/{existing.id}/",
                {"destination_id": "-1008888888888"},
                format="json",
            ).status_code
            == 404
        )
        existing.refresh_from_db()
        assert existing.destination_id == original_destination
        assert (
            client.post(
                "/api/v1/publishing/telegram/test/",
                {"workspace": str(workspace_a.id), "confirm": True},
                format="json",
            ).status_code
            == 403
        )

    # Admin can read and update
    client.force_authenticate(user=admin)
    resp = client.patch(
        f"/api/v1/analytics/notification-channels/{existing.id}/",
        {"daily_report_time_ist": "21:45"},
        format="json",
    )
    assert resp.status_code == 200
    assert resp.data["daily_report_time_ist"] == "21:45"
    assert "SERVER_SECRET_TOKEN" not in str(resp.data)


@pytest.mark.django_db
def test_telegram_workspace_isolation_and_no_cross_workspace_reassignment(settings, user_a, user_b, workspace_a, workspace_b):
    settings.TELEGRAM_BOT_TOKEN = "123456:SERVER_SECRET_TOKEN"
    ch_a = NotificationChannel.objects.create(
        workspace=workspace_a,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="-1001111111111",
        is_enabled=True,
        daily_report_time_ist="22:00",
    )

    client = APIClient()
    client.force_authenticate(user=user_b)

    # User B cannot see, modify, create into, or test Workspace A
    response = client.get("/api/v1/analytics/notification-channels/")
    assert response.status_code == 200
    assert response.data["count"] == 0
    assert response.data["results"] == []
    assert client.get(f"/api/v1/analytics/notification-channels/?workspace={workspace_a.id}").status_code == 403
    assert (
        client.patch(
            f"/api/v1/analytics/notification-channels/{ch_a.id}/",
            {"destination_id": "-1002222222222"},
            format="json",
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/analytics/notification-channels/",
            {
                "workspace": str(workspace_a.id),
                "channel_type": "telegram",
                "destination_id": "-1002222222222",
                "is_enabled": True,
                "daily_report_time_ist": "22:00",
            },
            format="json",
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/publishing/telegram/test/",
            {"workspace": str(workspace_a.id), "confirm": True},
            format="json",
        ).status_code
        == 403
    )

    # Even a dual-workspace admin cannot move an existing channel across workspaces
    WorkspaceMember.objects.create(
        workspace=workspace_b, user=user_a, role=WorkspaceMember.Role.ADMIN, is_active=True
    )
    client.force_authenticate(user=user_a)
    move_resp = client.patch(
        f"/api/v1/analytics/notification-channels/{ch_a.id}/",
        {"workspace": str(workspace_b.id)},
        format="json",
    )
    assert move_resp.status_code == 400
    ch_a.refresh_from_db()
    assert str(ch_a.workspace_id) == str(workspace_a.id)


@pytest.mark.django_db
def test_telegram_create_update_avoids_duplicates_preserves_override_and_never_auto_sends(
    settings, user_a, workspace_a
):
    server_token = "111222:SERVER_BOT_TOKEN_SECRET"
    override_token = "333444:WORKSPACE_OVERRIDE_SECRET"
    settings.TELEGRAM_BOT_TOKEN = server_token

    client = APIClient()
    client.force_authenticate(user=user_a)

    with patch("apps.analytics.services.requests.post") as mock_post:
        # 1. Create using server default token (no bot_token supplied)
        create_resp = client.post(
            "/api/v1/analytics/notification-channels/",
            {
                "workspace": str(workspace_a.id),
                "channel_type": "telegram",
                "destination_id": " -1005555555555 ",
                "is_enabled": True,
                "daily_report_time_ist": "22:00",
            },
            format="json",
        )
        assert create_resp.status_code == 201
        assert create_resp.data["destination_id"] == "-1005555555555"
        assert create_resp.data["daily_report_time_ist"] == "22:00"
        assert create_resp.data["has_token_override"] is False
        assert server_token not in str(create_resp.data)
        assert mock_post.call_count == 0

        # 2. Seed an encrypted workspace token override
        channel = NotificationChannel.objects.get(
            workspace=workspace_a, channel_type=NotificationChannel.ChannelType.TELEGRAM
        )
        channel.set_token(override_token)
        channel.save(update_fields=["encrypted_token"])

        # 3. Duplicate POST updates existing record in place and preserves encrypted override
        dup_resp = client.post(
            "/api/v1/analytics/notification-channels/",
            {
                "workspace": str(workspace_a.id),
                "channel_type": "telegram",
                "destination_id": "@my_affiliate_alerts",
                "is_enabled": True,
                "daily_report_time_ist": "20:30",
            },
            format="json",
        )
        assert dup_resp.status_code == 200
        assert dup_resp.data["id"] == str(channel.id)
        assert dup_resp.data["destination_id"] == "@my_affiliate_alerts"
        assert dup_resp.data["daily_report_time_ist"] == "20:30"
        assert dup_resp.data["has_token_override"] is True
        assert override_token not in str(dup_resp.data)
        assert NotificationChannel.objects.filter(
            workspace=workspace_a, channel_type=NotificationChannel.ChannelType.TELEGRAM
        ).count() == 1
        assert mock_post.call_count == 0

        # 4. PATCH with blank bot_token still preserves existing encrypted override
        patch_resp = client.patch(
            f"/api/v1/analytics/notification-channels/{channel.id}/",
            {"is_enabled": False, "bot_token": "   "},
            format="json",
        )
        assert patch_resp.status_code == 200
        assert patch_resp.data["is_enabled"] is False
        assert patch_resp.data["has_token_override"] is True
        assert mock_post.call_count == 0

    channel.refresh_from_db()
    assert channel.get_token() == override_token

    # Audit logs must never contain raw tokens or full destination IDs
    logs_text = " ".join(
        AuditLog.objects.filter(workspace=workspace_a).values_list("summary", flat=True)
    )
    assert server_token not in logs_text
    assert override_token not in logs_text
    assert "-1005555555555" not in logs_text


@pytest.mark.django_db
def test_telegram_validation_rejects_bad_chat_id_and_time(user_a, workspace_a):
    client = APIClient()
    client.force_authenticate(user=user_a)

    bad_chat = client.post(
        "/api/v1/analytics/notification-channels/",
        {
            "workspace": str(workspace_a.id),
            "channel_type": "telegram",
            "destination_id": "not-a-chat-id!",
            "is_enabled": True,
            "daily_report_time_ist": "22:00",
        },
        format="json",
    )
    assert bad_chat.status_code == 400

    bad_time = client.post(
        "/api/v1/analytics/notification-channels/",
        {
            "workspace": str(workspace_a.id),
            "channel_type": "telegram",
            "destination_id": "-1001234567890",
            "is_enabled": True,
            "daily_report_time_ist": "25:99",
        },
        format="json",
    )
    assert bad_time.status_code == 400


@pytest.mark.django_db
def test_telegram_status_and_test_message_require_readiness_and_confirmation(settings, user_a, workspace_a):
    settings.TELEGRAM_BOT_TOKEN = ""
    status_missing = get_telegram_workspace_status(workspace_a)
    assert status_missing["ready"] is False
    assert status_missing["token_source"] == "missing"
    assert status_missing["destination_configured"] is False
    assert status_missing["daily_report_time_ist"] == "22:00"

    settings.TELEGRAM_BOT_TOKEN = "999888:TEST_SERVER_TOKEN"
    ch = NotificationChannel.objects.create(
        workspace=workspace_a,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="-1007777777777",
        is_enabled=False,
        daily_report_time_ist="22:00",
    )
    status_disabled = get_telegram_workspace_status(workspace_a)
    assert status_disabled["ready"] is False
    assert status_disabled["destination_configured"] is True
    assert status_disabled["token_source"] == "server_default"
    assert "TEST_SERVER_TOKEN" not in str(status_disabled)

    ch.is_enabled = True
    ch.save(update_fields=["is_enabled"])
    status_ready = get_telegram_workspace_status(workspace_a)
    assert status_ready["ready"] is True
    assert status_ready["channel_id"] == str(ch.id)
    assert status_ready["masked_destination"] == "•••7777"

    client = APIClient()
    client.force_authenticate(user=user_a)

    # Without explicit confirm=true, test message is refused
    with patch("apps.analytics.services.requests.post") as mock_post:
        no_confirm = client.post(
            "/api/v1/publishing/telegram/test/",
            {"workspace": str(workspace_a.id)},
            format="json",
        )
        assert no_confirm.status_code == 400
        assert mock_post.call_count == 0

        # With confirm=true, sends strictly to workspace_a destination without exposing token
        mock_post.return_value.status_code = 200
        ok_resp = client.post(
            "/api/v1/publishing/telegram/test/",
            {"workspace": str(workspace_a.id), "confirm": True},
            format="json",
        )
        assert ok_resp.status_code == 200
        assert ok_resp.data["ok"] is True
        assert mock_post.call_count == 1
        sent_json = mock_post.call_args.kwargs["json"]
        assert sent_json["chat_id"] == "-1007777777777"
        assert "TEST_SERVER_TOKEN" not in str(ok_resp.data)
