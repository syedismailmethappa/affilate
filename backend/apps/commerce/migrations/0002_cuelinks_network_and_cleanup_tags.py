"""Data migration: ensure Cuelinks network exists with accurate v3 flags and clear contaminated Cuelinks publisher IDs from Amazon accounts."""
from django.db import migrations
import os


def ensure_cuelinks_and_cleanup_contaminated_tags(apps, schema_editor):
    AffiliateNetwork = apps.get_model("commerce", "AffiliateNetwork")
    AffiliateAccount = apps.get_model("commerce", "AffiliateAccount")

    cuelinks_net, _ = AffiliateNetwork.objects.get_or_create(
        slug="cuelinks",
        defaults={
            "name": "Cuelinks",
            "region": "India",
            "supports_api": True,
            "supports_csv_import": True,
            "supports_reporting_api": True,
            "rate_limit_per_minute": 40,
            "documentation_url": "https://developers.cuelinks.com/",
            "disclosure_note": (
                "Official Cuelinks Publisher API v3 is free for registered publishers. "
                "Product feeds and individual product photographs are not provided via API."
            ),
        },
    )
    updated_net_fields = []
    if not cuelinks_net.supports_api:
        cuelinks_net.supports_api = True
        updated_net_fields.append("supports_api")
    if not cuelinks_net.supports_reporting_api:
        cuelinks_net.supports_reporting_api = True
        updated_net_fields.append("supports_reporting_api")
    if cuelinks_net.documentation_url != "https://developers.cuelinks.com/":
        cuelinks_net.documentation_url = "https://developers.cuelinks.com/"
        updated_net_fields.append("documentation_url")
    if updated_net_fields:
        cuelinks_net.save(update_fields=updated_net_fields)

    env_cuelinks_tag = os.environ.get("CUELINKS_TRACKING_TAG", "").strip()

    # Collect known Cuelinks publisher IDs per workspace
    ws_cuelinks_tags = {}
    for cl_acc in AffiliateAccount.objects.filter(network__slug="cuelinks"):
        tag = (cl_acc.partner_tag or "").strip()
        if tag:
            ws_cuelinks_tags.setdefault(cl_acc.workspace_id, set()).add(tag)

    # Safely clear contaminated purely-numeric Cuelinks publisher IDs from Amazon accounts.
    # Never touch legitimate Amazon tags (e.g., 'ismaaffiliate-21').
    for amz_acc in AffiliateAccount.objects.filter(network__slug__startswith="amazon"):
        tag = (amz_acc.partner_tag or "").strip()
        if not tag:
            continue
        contaminated = False
        if env_cuelinks_tag and tag == env_cuelinks_tag:
            contaminated = True
        elif tag in ws_cuelinks_tags.get(amz_acc.workspace_id, set()):
            contaminated = True
        elif tag.isdigit() and tag == "293452":
            contaminated = True

        if contaminated:
            amz_acc.partner_tag = ""
            amz_acc.status = "not_configured"
            amz_acc.last_verified_at = None
            amz_acc.last_error = (
                "Cleared misplaced Cuelinks publisher ID from Amazon account. "
                "Configure a valid Amazon Associates store tag (e.g., 'yourtag-21')."
            )
            amz_acc.save(
                update_fields=["partner_tag", "status", "last_verified_at", "last_error"]
            )


def noop_reverse(apps, schema_editor):
    # Do not re-introduce contaminated tracking IDs on reverse migration.
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("commerce", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(
            ensure_cuelinks_and_cleanup_contaminated_tags,
            reverse_code=noop_reverse,
        ),
    ]
