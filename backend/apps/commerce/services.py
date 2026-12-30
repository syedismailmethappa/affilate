"""Product CSV import, duplicate skipping, tracking preservation, and automated candidate selection."""
from __future__ import annotations

import csv
import io
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

from django.utils.dateparse import parse_datetime

from apps.accounts.models import AuditLog
from apps.core.security import validate_safe_external_url
from .discovery import (
    find_duplicate_match,
    resolve_workspace_partner_tag,
    validate_and_apply_tracking,
)
from .models import AffiliateLink, AffiliateNetwork, Product, ProductMedia, ProductPriceHistory


REQUIRED_CSV_COLUMNS = {"title", "merchant", "current_price", "source_url", "affiliate_url"}


def import_products_from_csv(
    workspace,
    file_obj,
    default_network: AffiliateNetwork,
    *,
    actor=None,
    skip_duplicates: bool = True,
) -> dict[str, Any]:
    """Parse and safely import products from an uploaded UTF-8 CSV file."""
    raw = file_obj.read()
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else str(raw)
    reader = csv.DictReader(io.StringIO(text))
    headers = {h.strip().lower() for h in (reader.fieldnames or [])}
    missing = REQUIRED_CSV_COLUMNS - headers
    if missing:
        raise ValueError(f"Missing required CSV columns: {', '.join(sorted(missing))}")

    created = 0
    duplicates_skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    filename = getattr(file_obj, "name", "upload.csv") or "upload.csv"

    for row_idx, row in enumerate(reader, start=2):
        norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        try:
            source_url = validate_safe_external_url(norm["source_url"], resolve_dns=False)
            net_slug = norm.get("network_slug", "")
            network = (
                AffiliateNetwork.objects.filter(slug=net_slug).first() if net_slug else default_network
            ) or default_network

            partner_tag = resolve_workspace_partner_tag(workspace, network)
            link_check = validate_and_apply_tracking(
                norm["affiliate_url"],
                partner_tag=partner_tag,
                network_slug=network.slug,
            )
            affiliate_url = link_check["url"]

            if skip_duplicates:
                dup = find_duplicate_match(
                    workspace,
                    title=norm["title"],
                    merchant=norm["merchant"],
                    source_url=source_url,
                    external_sku=norm.get("external_sku", ""),
                )
                if dup:
                    duplicates_skipped.append({"row": row_idx, "title": norm["title"], **dup})
                    continue

            price = Decimal(norm["current_price"].replace(",", ""))
            if price <= 0:
                raise ValueError("Price must be positive.")

            orig_price = None
            orig_verified = False
            if norm.get("original_price"):
                try:
                    parsed_orig = Decimal(norm["original_price"].replace(",", ""))
                    if parsed_orig >= price:
                        orig_price = parsed_orig
                        orig_verified = norm.get("original_price_verified", "").lower() in ("true", "1", "yes")
                except InvalidOperation:
                    pass

            expires_at = parse_datetime(norm["offer_expires_at"]) if norm.get("offer_expires_at") else None

            product = Product.objects.create(
                workspace=workspace,
                network=network,
                external_sku=norm.get("external_sku", ""),
                title=norm["title"][:240],
                merchant=norm["merchant"][:120],
                category=norm.get("category") or Product.Category.OTHER,
                description=norm.get("description", ""),
                current_price=price,
                original_price=orig_price,
                original_price_verified=orig_verified,
                currency=norm.get("currency") or "INR",
                availability=norm.get("availability") or Product.Availability.IN_STOCK,
                source_url=source_url,
                affiliate_url=affiliate_url,
                offer_expires_at=expires_at,
                status=Product.Status.DRAFT,
                verified_at=None,
            )

            ProductPriceHistory.objects.create(
                product=product,
                price=price,
                original_price=orig_price,
                currency=product.currency,
                availability=product.availability,
                source="csv_import",
            )

            if norm.get("image_url"):
                img_url = validate_safe_external_url(norm["image_url"], resolve_dns=False)
                rights = norm.get("image_rights") or ProductMedia.RightsStatus.UNVERIFIED
                ProductMedia.objects.create(
                    product=product,
                    image_url=img_url,
                    rights_status=rights,
                    rights_source=norm.get("image_rights_source", "csv_import"),
                    is_primary=True,
                )

            AffiliateLink.objects.create(
                workspace=workspace,
                product=product,
                network=network,
                short_code=f"ap-{uuid.uuid4().hex[:10]}",
                destination_url=affiliate_url,
                preserves_tracking_params=True,
            )
            created += 1
        except Exception as exc:
            errors.append({"row": row_idx, "error": str(exc)})

    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action="product.csv_imported",
        resource_type="Product",
        resource_id="",
        summary=(
            f"CSV import '{filename}': {created} created, "
            f"{len(duplicates_skipped)} duplicate(s) skipped, {len(errors)} error(s)."
        ),
        metadata={
            "filename": str(filename)[:180],
            "created": created,
            "duplicates_skipped": len(duplicates_skipped),
            "error_count": len(errors),
            "network_slug": default_network.slug,
        },
    )

    return {
        "created": created,
        "duplicates_skipped": len(duplicates_skipped),
        "duplicates": duplicates_skipped[:25],
        "errors": errors,
    }


def select_eligible_candidate(workspace, exclude_product_ids: set | None = None) -> tuple[Product | None, list[dict]]:
    """Select the best eligible product avoiding duplicates, stale prices, expired offers, and restrictions."""
    exclude_ids = exclude_product_ids or set()
    qs = Product.objects.filter(workspace=workspace, status=Product.Status.APPROVED).exclude(
        id__in=exclude_ids
    ).order_by("last_promoted_at", "-verified_at")

    preferred = set(workspace.preferred_categories or [])
    skipped_reasons: list[dict] = []
    candidates: list[Product] = []

    for product in qs:
        eligible, reason = product.is_eligible_for_promotion()
        if not eligible:
            skipped_reasons.append({"product_id": str(product.id), "title": product.title, "reason": reason})
            continue
        if preferred and product.category in preferred:
            candidates.insert(0, product)
        else:
            candidates.append(product)

    return (candidates[0] if candidates else None), skipped_reasons
