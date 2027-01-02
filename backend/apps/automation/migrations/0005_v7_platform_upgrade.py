# Additive V7 migration: persistent provider rate limits, authorized media library,
# expanded Organic V3 categories/preferences/statuses, and AutomationJob error taxonomy.

import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0001_initial"),
        ("automation", "0004_organic_notification_delivery"),
    ]

    operations = [
        migrations.AddField(
            model_name="automationjob",
            name="failure_classification",
            field=models.CharField(blank=True, db_index=True, max_length=40),
        ),
        migrations.AddField(
            model_name="automationjob",
            name="next_eligible_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AlterField(
            model_name="automationjob",
            name="status",
            field=models.CharField(
                choices=[
                    ("queued", "Queued"),
                    ("running", "Running"),
                    ("waiting_for_provider", "Waiting for Provider"),
                    ("waiting_for_quota", "Waiting for Quota"),
                    ("completed", "Completed"),
                    ("failed", "Failed"),
                    ("skipped", "Skipped"),
                    ("cancelled", "Cancelled"),
                    ("awaiting_review", "Awaiting Review"),
                    ("needs_review", "Needs Review"),
                ],
                db_index=True,
                default="queued",
                max_length=24,
            ),
        ),
        migrations.AddField(
            model_name="organiccontentconfig",
            name="preferences",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="organiccontentpost",
            name="failure_classification",
            field=models.CharField(blank=True, db_index=True, max_length=40),
        ),
        migrations.AddField(
            model_name="organiccontentpost",
            name="next_eligible_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AlterField(
            model_name="organiccontentpost",
            name="category",
            field=models.CharField(
                choices=[
                    ("smartphone_tips", "Smartphone Tips"),
                    ("gadget_buying_guides", "Gadget Buying Guides"),
                    ("home_kitchen_tips", "Home & Kitchen Tips"),
                    ("shopping_mistakes", "Shopping Mistakes"),
                    ("money_saving_tips", "Money-Saving Tips"),
                    ("tech_facts", "Useful Tech Facts"),
                    ("product_selection_guides", "Product Selection Guides"),
                    ("tamil_english_education", "Tamil & English Educational"),
                    ("electronics_basics", "Electronics Basics"),
                    ("audio_accessories", "Audio & Accessories"),
                    ("mobile_camera_tips", "Mobile Camera Tips"),
                    ("digital_safety", "Digital Safety & Privacy"),
                    ("appliance_maintenance", "Appliance Maintenance"),
                    ("productivity_tools", "Productivity Tools"),
                    ("everyday_shortcuts", "Everyday Shortcuts"),
                    ("myth_vs_fact", "Myth vs Fact"),
                    ("smart_home_basics", "Smart Home Basics"),
                    ("student_tech_guides", "Student Tech Guides"),
                ],
                db_index=True,
                max_length=40,
            ),
        ),
        migrations.AlterField(
            model_name="organiccontentpost",
            name="status",
            field=models.CharField(
                choices=[
                    ("draft", "Draft"),
                    ("preview", "Preview"),
                    ("rendering", "Rendering"),
                    ("waiting_for_provider", "Waiting for Provider"),
                    ("waiting_for_quota", "Waiting for Quota"),
                    ("needs_review", "Needs Review"),
                    ("ready", "Ready"),
                    ("publishing", "Publishing"),
                    ("reconciling", "Needs Reconciliation"),
                    ("published", "Published"),
                    ("failed", "Failed"),
                    ("skipped", "Skipped"),
                    ("expired", "Expired"),
                ],
                db_index=True,
                default="draft",
                max_length=24,
            ),
        ),
        migrations.CreateModel(
            name="ProviderRateLimitState",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("provider", models.CharField(db_index=True, max_length=48)),
                ("host", models.CharField(blank=True, default="", max_length=160)),
                ("last_request_at", models.DateTimeField(blank=True, null=True)),
                ("last_http_status", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("retry_after_raw", models.CharField(blank=True, max_length=80)),
                ("cooldown_expires_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("consecutive_failures", models.PositiveSmallIntegerField(default=0)),
                ("next_eligible_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("diagnostics", models.JSONField(blank=True, default=dict)),
            ],
            options={
                "ordering": ["provider", "host"],
                "constraints": [
                    models.UniqueConstraint(fields=("provider", "host"), name="uniq_provider_host_ratelimit"),
                ],
            },
        ),
        migrations.CreateModel(
            name="AuthorizedMediaAsset",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("asset_key", models.CharField(max_length=180, unique=True)),
                ("provider", models.CharField(db_index=True, max_length=48)),
                ("media_kind", models.CharField(default="image", max_length=16)),
                ("source_url", models.URLField(max_length=1000)),
                ("source_page_url", models.URLField(blank=True, max_length=1000)),
                ("cloudinary_url", models.URLField(blank=True, max_length=1000)),
                ("cloudinary_public_id", models.CharField(blank=True, max_length=255)),
                ("creator", models.CharField(blank=True, max_length=160)),
                ("license_name", models.CharField(blank=True, max_length=160)),
                ("license_url", models.URLField(blank=True, max_length=500)),
                ("attribution", models.CharField(blank=True, max_length=320)),
                ("commercial_use_allowed", models.BooleanField(default=True)),
                ("modification_allowed", models.BooleanField(default=True)),
                ("width", models.PositiveIntegerField(blank=True, null=True)),
                ("height", models.PositiveIntegerField(blank=True, null=True)),
                ("duration_seconds", models.FloatField(blank=True, null=True)),
                ("sha256", models.CharField(blank=True, db_index=True, max_length=64)),
                ("phash", models.CharField(blank=True, max_length=32)),
                ("center_phash", models.CharField(blank=True, max_length=32)),
                ("title", models.CharField(blank=True, max_length=200)),
                ("subject_tags", models.JSONField(blank=True, default=list)),
                ("category", models.CharField(blank=True, db_index=True, max_length=48)),
                ("use_count", models.PositiveIntegerField(default=0)),
                ("last_used_at", models.DateTimeField(blank=True, null=True)),
                ("usage_history", models.JSONField(blank=True, default=list)),
                ("expires_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                (
                    "workspace",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="authorized_media_library",
                        to="accounts.workspace",
                    ),
                ),
            ],
            options={
                "ordering": ["-last_used_at", "-created_at"],
                "indexes": [
                    models.Index(fields=["workspace", "is_active", "category"], name="aut_authmedia_ws_act_cat"),
                    models.Index(fields=["provider", "is_active"], name="aut_authmedia_prov_act"),
                ],
            },
        ),
    ]
