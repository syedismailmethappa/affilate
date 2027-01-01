from decimal import Decimal
import io
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User, WorkspaceMember
from apps.commerce.models import AffiliateAccount, AffiliateNetwork, Product


def _auth_client(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _valid_payload(workspace_id: str, **overrides) -> dict:
    payload = {
        "workspace": str(workspace_id),
        "title": "Wireless Earbuds Pro",
        "merchant": "Flipkart",
        "category": "electronics",
        "description": "Bluetooth 5.3 with charging case",
        "current_price": "1999.00",
        "original_price": "2499.00",
        "currency": "INR",
        "availability": "in_stock",
        "source_url": "https://example.com/products/earbuds-pro",
        "affiliate_url": "https://example.com/aff/earbuds-pro?tag=demo",
        "status": "draft",
        "network_slug": "flipkart",
    }
    payload.update(overrides)
    return payload


@pytest.mark.django_db
def test_create_draft_product_persists_and_defaults_network(user_a, workspace_a):
    client = _auth_client(user_a)

    # Omit network and network_slug -> falls back to "custom" (Manual Entry)
    payload = _valid_payload(str(workspace_a.id))
    payload.pop("network_slug", None)
    payload["is_preview_fixture"] = True  # Must be ignored/forced False
    payload["original_price_verified"] = True  # Must be forced False on create

    res = client.post("/api/v1/commerce/products/", payload, format="json")
    assert res.status_code == 201, res.data
    body = res.data
    assert body["status"] == Product.Status.DRAFT
    assert body["is_preview_fixture"] is False
    assert body["original_price_verified"] is False
    assert body["network_slug_display"] == "custom"

    # Confirm persisted in DB and returned via paginated list endpoint
    list_res = client.get(f"/api/v1/commerce/products/?workspace={workspace_a.id}")
    assert list_res.status_code == 200
    assert "results" in list_res.data
    assert len(list_res.data["results"]) == 1
    assert list_res.data["results"][0]["id"] == body["id"]
    assert list_res.data["results"][0]["status"] == "draft"


@pytest.mark.django_db
def test_create_product_allowed_under_dry_run_and_global_pause(settings, user_a, workspace_a):
    settings.DRY_RUN = True
    settings.ALLOW_LIVE_PUBLISHING = False
    settings.ENABLE_SCHEDULED_LIVE_PUBLISHING = False
    settings.AUTOMATION_ENABLED = False
    workspace_a.global_pause = True
    workspace_a.save(update_fields=["global_pause"])

    client = _auth_client(user_a)
    res = client.post(
        "/api/v1/commerce/products/",
        _valid_payload(str(workspace_a.id), title="Paused Mode Draft"),
        format="json",
    )
    assert res.status_code == 201, res.data
    assert Product.objects.filter(workspace=workspace_a, title="Paused Mode Draft").exists()


@pytest.mark.django_db
def test_create_product_with_network_slug_resolves_and_preserves_amazon_price_restriction(
    user_a, workspace_a
):
    client = _auth_client(user_a)
    res = client.post(
        "/api/v1/commerce/products/",
        _valid_payload(
            str(workspace_a.id),
            merchant="Amazon India",
            network_slug="amazon",
            source_url="https://www.amazon.in/dp/B0EXAMPLE",
            affiliate_url="https://www.amazon.in/dp/B0EXAMPLE?tag=test-21",
        ),
        format="json",
    )
    assert res.status_code == 201, res.data
    assert res.data["network_slug_display"] == "amazon"
    assert res.data["is_amazon_product"] is True
    assert res.data["is_price_authorized"] is False
    assert res.data["public_price_display"] == "Check price on Amazon"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "bad_override,expected_field",
    [
        ({"title": "   "}, "title"),
        ({"merchant": "   "}, "merchant"),
        ({"current_price": "0.00"}, "current_price"),
        ({"current_price": "-10.00"}, "current_price"),
        ({"current_price": "2000.00", "original_price": "1500.00"}, "original_price"),
        ({"source_url": "javascript:alert(1)"}, "source_url"),
        ({"affiliate_url": "http://127.0.0.1/internal"}, "affiliate_url"),
    ],
)
def test_product_validation_errors(user_a, workspace_a, bad_override, expected_field):
    client = _auth_client(user_a)
    res = client.post(
        "/api/v1/commerce/products/",
        _valid_payload(str(workspace_a.id), **bad_override),
        format="json",
    )
    assert res.status_code == 400
    assert expected_field in res.data


@pytest.mark.django_db
def test_cross_workspace_account_rejected(user_a, workspace_a, workspace_b):
    net, _ = AffiliateNetwork.objects.get_or_create(
        slug="cuelinks",
        defaults={"name": "Cuelinks"},
    )
    foreign_account = AffiliateAccount.objects.create(
        workspace=workspace_b, network=net, account_label="Beta Account"
    )

    client = _auth_client(user_a)
    res = client.post(
        "/api/v1/commerce/products/",
        _valid_payload(str(workspace_a.id), account=str(foreign_account.id)),
        format="json",
    )
    assert res.status_code == 400
    assert "account" in res.data


@pytest.mark.django_db
def test_workspace_isolation_list_search_and_move_blocked(
    user_a, user_b, workspace_a, workspace_b
):
    client_a = _auth_client(user_a)
    client_b = _auth_client(user_b)

    res_a = client_a.post(
        "/api/v1/commerce/products/",
        _valid_payload(str(workspace_a.id), title="Alpha Secret Gadget", merchant="AlphaShop"),
        format="json",
    )
    assert res_a.status_code == 201
    prod_a_id = res_a.data["id"]

    res_b = client_b.post(
        "/api/v1/commerce/products/",
        _valid_payload(str(workspace_b.id), title="Beta Other Gadget", merchant="BetaShop"),
        format="json",
    )
    assert res_b.status_code == 201

    # User B searching by merchant or title must never see Workspace A products
    search_res = client_b.get("/api/v1/commerce/products/?q=AlphaShop")
    assert search_res.status_code == 200
    assert search_res.data["results"] == []

    # User B requesting Workspace A explicitly is denied
    forbidden_list = client_b.get(f"/api/v1/commerce/products/?workspace={workspace_a.id}")
    assert forbidden_list.status_code in (403, 404) or forbidden_list.data.get("results") == []

    # User A cannot move product into Workspace B (not a member / cross-workspace move blocked)
    WorkspaceMember.objects.create(workspace=workspace_b, user=user_a, role=WorkspaceMember.Role.EDITOR)
    move_res = client_a.patch(
        f"/api/v1/commerce/products/{prod_a_id}/",
        {"workspace": str(workspace_b.id)},
        format="json",
    )
    assert move_res.status_code == 403
    assert Product.objects.get(id=prod_a_id).workspace_id == workspace_a.id


@pytest.mark.django_db
def test_rbac_viewer_blocked_editor_allowed_and_lifecycle_actions(user_a, workspace_a):
    viewer = User.objects.create_user(email="viewer@alpha.example", password="StrongPassword!123")
    editor = User.objects.create_user(email="editor@alpha.example", password="StrongPassword!123")
    WorkspaceMember.objects.create(workspace=workspace_a, user=viewer, role=WorkspaceMember.Role.VIEWER)
    WorkspaceMember.objects.create(workspace=workspace_a, user=editor, role=WorkspaceMember.Role.EDITOR)

    owner_client = _auth_client(user_a)
    viewer_client = _auth_client(viewer)
    editor_client = _auth_client(editor)

    # Viewer cannot create
    assert (
        viewer_client.post(
            "/api/v1/commerce/products/",
            _valid_payload(str(workspace_a.id)),
            format="json",
        ).status_code
        == 403
    )

    # Viewer cannot import CSV
    csv_buf = io.BytesIO(b"title,merchant,current_price,source_url,affiliate_url\nItem,Shop,100,https://example.com,https://example.com/a\n")
    csv_buf.name = "items.csv"
    assert (
        viewer_client.post(
            "/api/v1/commerce/products/import-csv/",
            {"workspace": str(workspace_a.id), "file": csv_buf},
            format="multipart",
        ).status_code
        == 403
    )

    # Editor creates draft product
    create_res = editor_client.post(
        "/api/v1/commerce/products/",
        _valid_payload(str(workspace_a.id), title="Editor Draft Item"),
        format="json",
    )
    assert create_res.status_code == 201
    prod_id = create_res.data["id"]

    # Viewer can read, but cannot mutate/verify/approve/delete
    assert viewer_client.get(f"/api/v1/commerce/products/?workspace={workspace_a.id}").status_code == 200
    assert viewer_client.patch(f"/api/v1/commerce/products/{prod_id}/", {"is_favorite": True}, format="json").status_code == 403
    assert viewer_client.post(f"/api/v1/commerce/products/{prod_id}/verify/").status_code == 403
    assert viewer_client.post(f"/api/v1/commerce/products/{prod_id}/approve/").status_code == 403
    assert viewer_client.delete(f"/api/v1/commerce/products/{prod_id}/").status_code == 403

    # Editor updates favorite, verifies, approves
    patch_res = editor_client.patch(
        f"/api/v1/commerce/products/{prod_id}/",
        {"is_favorite": True, "current_price": "1799.00"},
        format="json",
    )
    assert patch_res.status_code == 200
    assert patch_res.data["is_favorite"] is True
    assert Decimal(str(patch_res.data["current_price"])) == Decimal("1799.00")

    verify_res = editor_client.post(f"/api/v1/commerce/products/{prod_id}/verify/")
    assert verify_res.status_code == 200
    assert verify_res.data["verified_at"] is not None

    approve_res = editor_client.post(f"/api/v1/commerce/products/{prod_id}/approve/")
    assert approve_res.status_code == 200
    assert approve_res.data["status"] == "approved"

    # Owner deletes product
    del_res = owner_client.delete(f"/api/v1/commerce/products/{prod_id}/")
    assert del_res.status_code == 204
    assert not Product.objects.filter(id=prod_id).exists()
