# Additive migration for Organic Content Mode (zero changes to existing affiliate tables).

import apps.automation.models
import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("automation", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="OrganicContentConfig",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("enabled", models.BooleanField(default=False)),
                ("live_publishing_enabled", models.BooleanField(default=False)),
                ("live_authorized_by", models.CharField(blank=True, max_length=160)),
                ("live_authorized_at", models.DateTimeField(blank=True, null=True)),
                ("timezone", models.CharField(default="Asia/Kolkata", max_length=64)),
                ("brand_name", models.CharField(default="ISMAA", max_length=60)),
                ("instagram_handle", models.CharField(default="ismaa_products24l7", max_length=80)),
                ("schedule_slots", models.JSONField(default=apps.automation.models._default_organic_schedule_slots)),
                ("languages", models.JSONField(default=apps.automation.models._default_organic_languages)),
                ("max_posts_per_day", models.PositiveSmallIntegerField(default=3)),
                ("max_reels_per_day", models.PositiveSmallIntegerField(default=2)),
                ("last_planned_date_ist", models.DateField(blank=True, null=True)),
                ("last_run_at", models.DateTimeField(blank=True, null=True)),
                ("last_error", models.CharField(blank=True, max_length=400)),
                (
                    "workspace",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="organic_content_config",
                        to="accounts.workspace",
                    ),
                ),
            ],
            options={
                "ordering": ["created_at"],
            },
        ),
        migrations.CreateModel(
            name="OrganicContentPost",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("topic_key", models.CharField(db_index=True, max_length=140)),
                ("topic_title", models.CharField(max_length=200)),
                (
                    "category",
                    models.CharField(
                        choices=[
                            ("smartphone_tips", "Smartphone Tips"),
                            ("gadget_buying_guides", "Gadget Buying Guides"),
                            ("home_kitchen_tips", "Home & Kitchen Tips"),
                            ("shopping_mistakes", "Shopping Mistakes"),
                            ("money_saving_tips", "Money-Saving Tips"),
                            ("tech_facts", "Useful Tech Facts"),
                            ("product_selection_guides", "Product Selection Guides"),
                            ("tamil_english_education", "Tamil & English Educational"),
                        ],
                        db_index=True,
                        max_length=40,
                    ),
                ),
                (
                    "language",
                    models.CharField(
                        choices=[("en", "English"), ("ta", "Tamil"), ("bilingual", "Tamil + English")],
                        default="en",
                        max_length=16,
                    ),
                ),
                (
                    "content_format",
                    models.CharField(
                        choices=[
                            ("image", "Image (1080x1350 JPEG)"),
                            ("carousel", "Carousel (1080x1350 JPEG slides)"),
                            ("reel", "Reel (1080x1920 MP4)"),
                        ],
                        default="carousel",
                        max_length=16,
                    ),
                ),
                ("hook", models.CharField(max_length=240)),
                ("script_slides", models.JSONField(blank=True, default=list)),
                ("caption", models.TextField(blank=True)),
                ("caption_hash", models.CharField(blank=True, db_index=True, max_length=64)),
                ("hashtags", models.JSONField(blank=True, default=list)),
                ("cta_text", models.CharField(blank=True, max_length=240)),
                ("media_urls", models.JSONField(blank=True, default=list)),
                ("media_format", models.CharField(blank=True, max_length=16)),
                ("media_width", models.PositiveIntegerField(blank=True, null=True)),
                ("media_height", models.PositiveIntegerField(blank=True, null=True)),
                ("duration_seconds", models.FloatField(blank=True, null=True)),
                ("quality_passed", models.BooleanField(default=False)),
                ("quality_errors", models.JSONField(blank=True, default=list)),
                ("quality_score", models.PositiveSmallIntegerField(default=0)),
                ("scheduled_for", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("slot_time_ist", models.CharField(blank=True, max_length=8)),
                ("idempotency_key", models.CharField(max_length=180, unique=True)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("draft", "Draft"),
                            ("preview", "Preview"),
                            ("rendering", "Rendering"),
                            ("ready", "Ready"),
                            ("publishing", "Publishing"),
                            ("reconciling", "Needs Reconciliation"),
                            ("published", "Published"),
                            ("failed", "Failed"),
                            ("skipped", "Skipped"),
                        ],
                        db_index=True,
                        default="draft",
                        max_length=24,
                    ),
                ),
                ("is_dry_run", models.BooleanField(default=True)),
                ("retry_count", models.PositiveSmallIntegerField(default=0)),
                ("max_retries", models.PositiveSmallIntegerField(default=3)),
                ("meta_creation_id", models.CharField(blank=True, max_length=160)),
                ("meta_child_ids", models.JSONField(blank=True, default=list)),
                ("meta_container_status", models.CharField(blank=True, max_length=40)),
                ("platform_post_id", models.CharField(blank=True, db_index=True, max_length=160)),
                ("published_url", models.URLField(blank=True, max_length=1000)),
                ("published_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("last_error", models.CharField(blank=True, max_length=400)),
                ("diagnostics", models.JSONField(blank=True, default=dict)),
                ("impressions", models.PositiveIntegerField(blank=True, null=True)),
                ("reach", models.PositiveIntegerField(blank=True, null=True)),
                ("likes", models.PositiveIntegerField(blank=True, null=True)),
                ("comments", models.PositiveIntegerField(blank=True, null=True)),
                ("saves", models.PositiveIntegerField(blank=True, null=True)),
                ("shares", models.PositiveIntegerField(blank=True, null=True)),
                ("metrics_updated_at", models.DateTimeField(blank=True, null=True)),
                ("telegram_notified", models.BooleanField(default=False)),
                (
                    "workspace",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="organic_posts",
                        to="accounts.workspace",
                    ),
                ),
            ],
            options={
                "ordering": ["-scheduled_for", "-created_at"],
                "indexes": [
                    models.Index(fields=["workspace", "status", "scheduled_for"], name="automation__organic_ws_st_sc"),
                    models.Index(fields=["workspace", "topic_key"], name="automation__organic_ws_tk"),
                ],
            },
        ),
    ]
