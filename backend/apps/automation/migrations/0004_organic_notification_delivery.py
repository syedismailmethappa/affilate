# Additive migration for persistent Organic Telegram notification deduplication.

import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("automation", "0003_rename_automation__organic_ws_st_sc_automation__workspa_e2e939_idx_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="OrganicNotificationDelivery",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("event_type", models.CharField(db_index=True, max_length=48)),
                ("render_generation", models.CharField(blank=True, default="", max_length=80)),
                ("dedupe_key", models.CharField(max_length=200, unique=True)),
                ("title", models.CharField(max_length=180)),
                ("delivered_telegram", models.BooleanField(default=False)),
                ("suppressed", models.BooleanField(default=False)),
                (
                    "organic_post",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="notification_deliveries",
                        to="automation.organiccontentpost",
                    ),
                ),
                (
                    "workspace",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="organic_notification_deliveries",
                        to="accounts.workspace",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
                "indexes": [
                    models.Index(
                        fields=["workspace", "event_type", "created_at"],
                        name="automation__ws_ev_cr_orgnotif",
                    ),
                    models.Index(
                        fields=["organic_post", "event_type"],
                        name="automation__post_ev_orgnotif",
                    ),
                ],
            },
        ),
    ]
