"""Django management command to recover an existing non-Amazon/Cuelinks product in place.

Usage:
    python manage.py reprocess_cuelinks_product --product-prefix 4029e6e0
    python manage.py reprocess_cuelinks_product --product-prefix 4029e6e0 --dry-run
"""
from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import Workspace
from apps.commerce.intake_v4 import reprocess_cuelinks_product_in_place
from apps.commerce.models import Product


class Command(BaseCommand):
    help = "Reprocess an existing non-Amazon product (e.g., 4029e6e0) in place via Cuelinks API v3 without creating duplicates."

    def add_arguments(self, parser):
        parser.add_argument(
            "--product-prefix",
            required=True,
            help="UUID prefix (or full UUID) of the existing product to reprocess (e.g. 4029e6e0).",
        )
        parser.add_argument(
            "--workspace-slug",
            default="",
            help="Optional workspace slug to narrow lookup.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Inspect the matched product without modifying database records or calling Cuelinks write endpoints.",
        )
        parser.add_argument(
            "--no-structured-metadata",
            action="store_true",
            help="Skip merchant structured metadata fetching (use only authorized feeds/catalog).",
        )

    def handle(self, *args, **options):
        prefix = str(options["product_prefix"] or "").strip().lower()
        ws_slug = str(options["workspace_slug"] or "").strip()
        if len(prefix) < 6:
            raise CommandError("--product-prefix must be at least 6 characters.")

        qs = Product.objects.select_related("workspace", "network", "account")
        if ws_slug:
            ws = Workspace.objects.filter(slug=ws_slug).first()
            if not ws:
                raise CommandError(f"Workspace with slug '{ws_slug}' not found.")
            qs = qs.filter(workspace=ws)

        matches = [p for p in qs if str(p.id).lower().startswith(prefix)]
        if not matches:
            raise CommandError(f"No product found matching prefix '{prefix}'.")
        if len(matches) > 1:
            ids = ", ".join(str(p.id) for p in matches[:5])
            raise CommandError(f"Multiple products match prefix '{prefix}': {ids}. Provide --workspace-slug or longer prefix.")

        product = matches[0]
        if options["dry_run"]:
            self.stdout.write(
                json.dumps(
                    {
                        "dry_run": True,
                        "product_id": str(product.id),
                        "workspace": product.workspace.slug,
                        "merchant": product.merchant,
                        "network": product.network.slug if product.network_id else None,
                        "account_id": str(product.account_id) if product.account_id else None,
                        "status": product.status,
                        "source_url": product.source_url,
                        "affiliate_url": product.affiliate_url,
                    },
                    indent=2,
                )
            )
            return

        res = reprocess_cuelinks_product_in_place(
            product.workspace,
            product,
            source="management_command_reprocess",
            allow_structured_metadata=not bool(options["no_structured_metadata"]),
        )
        self.stdout.write(json.dumps({k: v for k, v in res.items() if k != "reply"}, indent=2, default=str))
        if res.get("reply"):
            self.stdout.write("\n" + str(res["reply"]))
        if not res.get("ok"):
            raise CommandError(f"Reprocessing failed at stage '{res.get('failure_stage') or 'unknown'}'.")
