import io
from unittest.mock import patch
import pytest

from apps.analytics.models import CommissionRecord, NotificationChannel
from apps.analytics.services import (
    export_commissions_csv_safe,
    import_commissions_csv,
    send_workspace_telegram_message,
)
from apps.publishing.oauth import consume_oauth_state, create_oauth_state, replace_token_safely


@pytest.mark.django_db
def test_oauth_state_is_single_use(workspace_a, user_a):
    state = create_oauth_state(str(workspace_a.id), str(user_a.id), provider="instagram")
    rec = consume_oauth_state(state, expected_provider="instagram")
    assert rec["workspace_id"] == str(workspace_a.id)
    assert rec["user_id"] == str(user_a.id)
    with pytest.raises(ValueError):
        consume_oauth_state(state, expected_provider="instagram")


def test_safe_token_replacement_preserves_existing_on_failure():
    existing = "encrypted-existing-token"
    assert replace_token_safely(existing, "new-bad", verified_ok=False) == existing
    replaced = replace_token_safely(existing, "new-good-token", verified_ok=True)
    assert replaced != existing


@pytest.mark.django_db
def test_commission_import_and_safe_csv_export(workspace_a, amazon_network):
    csv_body = (
        "transaction_id,order_value,commission_amount,status\n"
        "=TX100,5000,250.50,approved\n"
        "TX101,1200,48.00,pending\n"
    )
    res = import_commissions_csv(workspace_a, amazon_network, io.StringIO(csv_body))
    assert res["imported"] == 2
    assert CommissionRecord.objects.filter(workspace=workspace_a, status="approved").count() == 1
    exported = export_commissions_csv_safe(CommissionRecord.objects.filter(workspace=workspace_a))
    assert "'=TX100" in exported


@pytest.mark.django_db
def test_telegram_routing_is_workspace_scoped(workspace_a, workspace_b):
    NotificationChannel.objects.create(
        workspace=workspace_a,
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        destination_id="111111",
        is_enabled=True,
    )
    with patch("apps.analytics.services.requests.post") as mock_post:
        mock_post.return_value.status_code = 200
        # Workspace B has no channel, must not leak to Workspace A
        assert send_workspace_telegram_message(workspace_b, "Private report") is False
        assert mock_post.call_count == 0
