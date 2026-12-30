from cryptography.fernet import Fernet
import pytest

from apps.accounts.models import BrandKit, User, Workspace, WorkspaceMember
from apps.commerce.models import AffiliateNetwork


@pytest.fixture(autouse=True)
def _test_env(settings):
    settings.FIELD_ENCRYPTION_KEY = Fernet.generate_key().decode("utf-8")
    settings.DRY_RUN = True
    settings.ALLOW_LIVE_PUBLISHING = False
    settings.AUTOMATION_ENABLED = False
    settings.WORKER_SERVICE_TOKEN = "test-worker-token-value"


@pytest.fixture
def user_a(db):
    return User.objects.create_user(email="owner@alpha.example", password="StrongPassword!123")


@pytest.fixture
def user_b(db):
    return User.objects.create_user(email="owner@beta.example", password="StrongPassword!123")


@pytest.fixture
def workspace_a(user_a):
    ws = Workspace.objects.create(name="Alpha Studio", slug="alpha-studio", owner=user_a, global_pause=False)
    WorkspaceMember.objects.create(workspace=ws, user=user_a, role=WorkspaceMember.Role.OWNER)
    BrandKit.objects.create(workspace=ws, store_name="Alpha Studio")
    return ws


@pytest.fixture
def workspace_b(user_b):
    ws = Workspace.objects.create(name="Beta Studio", slug="beta-studio", owner=user_b, global_pause=False)
    WorkspaceMember.objects.create(workspace=ws, user=user_b, role=WorkspaceMember.Role.OWNER)
    BrandKit.objects.create(workspace=ws, store_name="Beta Studio")
    return ws


@pytest.fixture
def amazon_network(db):
    return AffiliateNetwork.objects.create(
        slug="amazon-india", name="Amazon Associates India", supports_api=True
    )
