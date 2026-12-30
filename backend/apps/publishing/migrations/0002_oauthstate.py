# Generated manually for Django 5.2 (additive table only; run `python manage.py makemigrations --check --dry-run` locally to confirm).

import uuid
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0001_initial"),
        ("publishing", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="OAuthState",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("token_hash", models.CharField(db_index=True, max_length=64, unique=True)),
                ("provider", models.CharField(choices=[("instagram", "Instagram Professional"), ("facebook_page", "Facebook Page")], db_index=True, max_length=24)),
                ("mode", models.CharField(default="connect", max_length=24)),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("consumed_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="oauth_states", to=settings.AUTH_USER_MODEL)),
                ("workspace", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="oauth_states", to="accounts.workspace")),
            ],
            options={
                "ordering": ["-created_at"],
                "indexes": [
                    models.Index(fields=["expires_at", "consumed_at"], name="publishing_oauth_exp_idx"),
                    models.Index(fields=["workspace", "provider", "created_at"], name="publishing_oauth_ws_idx"),
                ],
            },
        ),
    ]
