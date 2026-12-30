# Generated manually for Django 5.2 (additive table only; run `python manage.py makemigrations --check --dry-run` locally to confirm).

import uuid
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("accounts", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="SocialAccountConnection",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("provider", models.CharField(choices=[("instagram", "Instagram Professional"), ("facebook_page", "Facebook Page")], db_index=True, max_length=24)),
                ("external_account_id", models.CharField(blank=True, db_index=True, max_length=120)),
                ("account_name", models.CharField(blank=True, max_length=180)),
                ("username", models.CharField(blank=True, max_length=120)),
                ("linked_page_id", models.CharField(blank=True, max_length=120)),
                ("category", models.CharField(blank=True, max_length=120)),
                ("encrypted_access_token", models.TextField(blank=True)),
                ("encrypted_user_token", models.TextField(blank=True)),
                ("token_expires_at", models.DateTimeField(blank=True, null=True)),
                ("token_app_id", models.CharField(blank=True, max_length=120)),
                ("granted_scopes", models.JSONField(blank=True, default=list)),
                ("missing_permissions", models.JSONField(blank=True, default=list)),
                ("asset_permissions", models.JSONField(blank=True, default=list)),
                ("status", models.CharField(choices=[("not_configured", "Not Configured"), ("authorization_required", "Authorization Required"), ("connected", "Connected"), ("permission_missing", "Permissions Missing"), ("token_expired", "Token Expired"), ("error", "Error"), ("disconnected", "Disconnected")], db_index=True, default="authorization_required", max_length=32)),
                ("can_publish", models.BooleanField(default=False)),
                ("is_selected", models.BooleanField(default=False)),
                ("last_verified_at", models.DateTimeField(blank=True, null=True)),
                ("last_error", models.CharField(blank=True, max_length=400)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("workspace", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="social_connections", to="accounts.workspace")),
            ],
            options={
                "ordering": ["-is_selected", "provider", "account_name"],
                "indexes": [
                    models.Index(fields=["workspace", "provider", "status"], name="publishing__workspa_social_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("workspace", "provider", "external_account_id"), name="uniq_ws_social_provider_ext_id"),
                ],
            },
        ),
    ]
