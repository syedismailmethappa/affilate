"""Google Gemini AI content generation service using verified product facts only."""
from __future__ import annotations

import json
import os
from typing import Any

from django.conf import settings
from .tamil_validator import validate_tamil_script


SYSTEM_INSTRUCTION = """You are an ethical affiliate marketing copywriter for AffiliatePilot AI.
Generate original promotional copy strictly from the verified product fields supplied.

ABSOLUTE PROHIBITIONS:
- Never invent customer reviews, star ratings, or testimonials.
- Never claim personal use ("I tested", "I bought", "In my daily routine").
- Never fabricate original prices, fake MRP, or fake discounts.
- Never state a numeric price for an Amazon product when price_restricted is true; write "Check price on Amazon" instead.
- Never promise guaranteed results or create misleading urgency ("last 2 left").
- Never add unsupported specifications beyond the provided description.
- Clearly frame recommendations as curated highlights based on verified specifications.

Return valid JSON with keys:
recommendation, short_caption, features_summary (array), comparison_notes,
advantages_limitations ({advantages: [], limitations: []}),
call_to_action, hashtags (array), reel_narration, story_content.
"""


def _build_product_context(product) -> dict[str, Any]:
    price_restricted = bool(
        getattr(product, "is_amazon_product", False)
        and not getattr(product, "is_price_authorized", True)
    )
    context: dict[str, Any] = {
        "title": product.title,
        "merchant": product.merchant,
        "category": product.get_category_display(),
        "description": product.description,
        "currency": product.currency,
        "availability": product.availability,
        "offer_expires_at": product.offer_expires_at.isoformat() if product.offer_expires_at else None,
        "affiliate_network": product.network.name,
        "price_restricted": price_restricted,
    }
    if price_restricted:
        context["price_display"] = "Check price on Amazon"
    else:
        context["current_price"] = str(product.current_price)
        context["original_price_if_verified"] = (
            str(product.original_price)
            if (product.original_price and product.original_price_verified)
            else None
        )
    return context


def append_affiliate_disclosure(text: str, language: str, workspace) -> str:
    disclosure = (
        workspace.affiliate_disclosure_ta if language == "ta" else workspace.affiliate_disclosure_en
    ).strip()
    if disclosure and disclosure not in (text or ""):
        return f"{(text or '').strip()}\n\n{disclosure}"
    return (text or "").strip()


def generate_marketing_content(product, language: str = "en", model: str | None = None) -> dict[str, Any]:
    """Generate structured Tamil or English affiliate marketing content via Gemini free-tier API."""
    from apps.automation.free_tier import (
        check_free_tier_quota_for_generation,
        validate_ai_model_for_free_mode,
    )

    workspace = getattr(product, "workspace", None)
    chosen_model = validate_ai_model_for_free_mode(model, workspace=workspace)

    quota_gate = check_free_tier_quota_for_generation(
        workspace,
        resource_scope="gemini",
        record_alert=True,
    )
    if not quota_gate["allowed"]:
        raise RuntimeError(
            quota_gate["reason"]
            or "Gemini generation auto-paused before exceeding the free-tier daily request quota."
        )

    api_key = settings.GEMINI_API_KEY or os.environ.get("GEMINI_API_KEY", "")
    if not api_key:
        raise RuntimeError(
            "GEMINI_API_KEY is not configured on the server. Set it in environment variables before generating content."
        )

    context = _build_product_context(product)
    lang_directive = (
        "Write all content strictly in natural Tamil script (do not mix Devanagari or Bengali characters)."
        if language == "ta"
        else "Write all content clearly in natural English."
    )

    prompt = (
        f"{lang_directive}\n\n"
        f"Verified Product Record (use only these facts):\n{json.dumps(context, ensure_ascii=False, indent=2)}"
    )

    from google import genai  # type: ignore

    client = genai.Client(api_key=api_key)
    interaction = client.interactions.create(
        model=chosen_model,
        system_instruction=SYSTEM_INSTRUCTION,
        input=prompt,
        response_format={"type": "text", "mime_type": "application/json"},
        store=False,
    )
    raw_text = (interaction.output_text or "").strip()
    payload = json.loads(raw_text)

    disclosure = (
        product.workspace.affiliate_disclosure_ta
        if language == "ta"
        else product.workspace.affiliate_disclosure_en
    )
    payload["short_caption"] = append_affiliate_disclosure(
        payload.get("short_caption", ""), language, product.workspace
    )
    payload["affiliate_disclosure"] = disclosure
    payload["model_used"] = chosen_model

    if language == "ta":
        check = validate_tamil_script(payload.get("reel_narration", "") or payload.get("short_caption", ""))
        payload["script_validation_passed"] = check.valid
        payload["script_validation_errors"] = check.errors
    else:
        payload["script_validation_passed"] = True
        payload["script_validation_errors"] = []

    return payload
