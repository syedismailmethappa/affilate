"""Smart Affiliate Link Intake V4 — Onboarding, SSRF-Safe Shortlink Resolution,
Verification, Authorized Media Intake, Bilingual Content Prep & Telegram Commands.

Strict safeguards:
- Zero new database migrations (reuses existing models + AuditLog metadata).
- Zero paid APIs, zero Amazon scraping, zero fabricated products/ASINs/tags/metrics.
- Every redirect hop is validated against SSRF restrictions with allow_redirects=False.
- Preserves original affiliate tracking parameters without inventing tags.
- Content preparation creates Tamil & English drafts strictly in awaiting_review.
- Never auto-approves live publishing or bypasses 6-image / 2-Reel daily quotas.
"""
from __future__ import annotations

import hmac
import json
import re
import struct
import tempfile
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import requests
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import AuditLog, User, WorkspaceMember
from apps.analytics.models import Notification, NotificationChannel
from apps.analytics.services import send_workspace_telegram_message
from apps.automation.models import AutomationJob, PublishedPost, ScheduledPost
from apps.automation.queue import (
    check_daily_quota,
    enqueue_job,
    find_duplicate_active_render_job,
)
from apps.commerce.connectors.amazon_creators import (
    is_amazon_shortlink_host,
    is_valid_amazon_host,
)
from apps.commerce.discovery import ensure_trackable_affiliate_link
from apps.commerce.discovery_v2 import (
    DISCOVERY_V2_CATEGORY_MAP,
    _SHORTLINK_HOSTS,
    _extract_amazon_asin_from_url,
    _is_amazon_domain,
    _is_amazon_shortlink_host,
    extract_asin_from_product,
    infer_v2_category_slug,
    is_blocked_amazon_media_url,
    normalize_url_for_dedup,
    verify_media_identity_and_quality,
)
from apps.commerce.models import AffiliateAccount, AffiliateLink, AffiliateNetwork, Product, ProductMedia
from apps.content.models import ContentDraft, MediaAsset, VideoProject
from apps.core.security import sanitize_error_message, validate_safe_external_url
from apps.media_pipeline.background_engine import select_background_preset
from apps.media_pipeline.cloudinary_storage import (
    get_cloudinary_config_status,
    upload_media_asset,
)
from apps.media_pipeline.motion_engine import select_motion_style
from apps.media_pipeline.templates_library import select_cinematic_template_for_product

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
ONBOARDING_STAGES_V4: tuple[dict[str, Any], ...] = (
    {"key": "discovered", "label": "Discovered", "index": 1},
    {"key": "affiliate_link_required", "label": "Affiliate Link Required", "index": 2},
    {"key": "verification_required", "label": "Verification Required", "index": 3},
    {"key": "media_required", "label": "Media Required", "index": 4},
    {"key": "product_approval_required", "label": "Product Approval Required", "index": 5},
    {"key": "ready_for_content", "label": "Ready for Content", "index": 6},
    {"key": "rendering", "label": "Rendering", "index": 7},
    {"key": "awaiting_content_approval", "label": "Awaiting Content Approval", "index": 8},
    {"key": "scheduled", "label": "Scheduled", "index": 9},
    {"key": "published", "label": "Published", "index": 10},
)
ONBOARDING_STAGE_MAP_V4: dict[str, dict[str, Any]] = {
    s["key"]: s for s in ONBOARDING_STAGES_V4
}

AUTHORIZED_RIGHTS_STATUSES = frozenset(
    {
        ProductMedia.RightsStatus.AUTHORIZED,
        ProductMedia.RightsStatus.LICENSED,
        ProductMedia.RightsStatus.USER_OWNED,
    }
)
ALLOWED_IMAGE_CONTENT_TYPES = frozenset({"image/jpeg", "image/jpg", "image/png", "image/webp"})
ALLOWED_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
MAX_MEDIA_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
MIN_MEDIA_WIDTH = 400
MIN_MEDIA_HEIGHT = 400

ROLE_RANK = {
    WorkspaceMember.Role.VIEWER: 1,
    WorkspaceMember.Role.EDITOR: 2,
    WorkspaceMember.Role.ADMIN: 3,
    WorkspaceMember.Role.OWNER: 4,
}

KNOWN_TRACKING_PARAM_KEYS = frozenset(
    {
        "tag",
        "linkcode",
        "linkid",
        "ascsubtag",
        "affid",
        "affextparam1",
        "affextparam2",
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_content",
        "ref",
        "ref_",
        "camp",
        "creative",
        "creativeasin",
        "th",
    }
)

AFFILIATE_DISCLOSURE_EN = (
    "Affiliate disclosure: As an affiliate partner, we may earn a small commission "
    "from qualifying purchases made through our link at no extra cost to you. "
    "Check the merchant page for the latest price and availability."
)
AFFILIATE_DISCLOSURE_TA = (
    "அபிலியேட் அறிவிப்பு: இந்த இணைப்பின் மூலம் வாங்கும் தகுதியான கொள்முதலுக்கு "
    "உங்களுக்குக் கூடுதல் செலவின்றி எங்களுக்குச் சிறிய கமிஷன் கிடைக்கலாம். "
    "சமீபத்திய விலை மற்றும் கிடைப்பதை விற்பனையாளர் பக்கத்தில் சரிபார்க்கவும்."
)

_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]+")
_MARKDOWN_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
_ANY_SCHEME_URL_RE = re.compile(
    r"(?:https?|ftp|file|javascript|data):[^\s<>\"'`\]]+",
    re.IGNORECASE,
)
_URL_IN_TEXT_RE = re.compile(r"https://[^\s<>()\"'`\]]+", re.IGNORECASE)
_UUID_PREFIX_RE = re.compile(r"^[0-9a-f-]{6,36}$", re.IGNORECASE)
_ACTION_VERIFY_META = "product.intake_v4.metadata"
_ACTION_APPROVED = "product.intake_v4.approved"
_ACTION_REJECTED = "product.intake_v4.rejected"
_ACTION_MEDIA_UPLOADED = "product.intake_v4.media_uploaded"
_ACTION_CONTENT_PREPARED = "product.intake_v4.content_prepared"
_ACTION_LINK_INTAKE = "product.intake_v4.link_processed"
_ACTION_LINK_RESOLUTION_FAILED = "product.intake_v4.link_resolution_failed"
_ACTION_MISSING_INFO = "product.intake_v4.missing_info_requested"

FAILURE_STAGE_LINK_RESOLUTION = "link_resolution"
FAILURE_STAGE_PRODUCT_METADATA = "product_metadata"
FAILURE_STAGE_AUTHORIZED_MEDIA = "authorized_media"
FAILURE_STAGE_LABELS = {
    FAILURE_STAGE_LINK_RESOLUTION: "Link Resolution",
    FAILURE_STAGE_PRODUCT_METADATA: "Product Metadata",
    FAILURE_STAGE_AUTHORIZED_MEDIA: "Authorized Media",
}


# ---------------------------------------------------------------------------
# Pure URL, Shortlink SSRF Resolution, ASIN & Image Header Helpers
# ---------------------------------------------------------------------------
def normalize_submitted_url(raw_url: str) -> str:
    """Safely normalize surrounding whitespace, invisible chars, and link wrappers.

    Never rewrites http:// or unsafe schemes to https:// and never bypasses SSRF checks.
    """
    cleaned = _ZERO_WIDTH_RE.sub("", str(raw_url or "")).replace("\u00a0", " ").strip()
    if not cleaned:
        return ""
    md_match = _MARKDOWN_LINK_RE.fullmatch(cleaned)
    if md_match:
        cleaned = md_match.group(1).strip()
    # Strip balanced/surrounding angle brackets, quotes, backticks, and trailing punctuation
    while len(cleaned) >= 2 and (
        (cleaned[0] == "<" and cleaned[-1] == ">")
        or (cleaned[0] == "(" and cleaned[-1] == ")")
        or (cleaned[0] == '"' and cleaned[-1] == '"')
        or (cleaned[0] == "'" and cleaned[-1] == "'")
        or (cleaned[0] == "`" and cleaned[-1] == "`")
    ):
        cleaned = cleaned[1:-1].strip()
    cleaned = cleaned.lstrip("<(\"'`").rstrip(">\"'`.,;!?")
    # Remove single unmatched trailing ')' only if URL has fewer '(' than ')'
    while cleaned.endswith(")") and cleaned.count(")") > cleaned.count("("):
        cleaned = cleaned[:-1]
    return cleaned.strip()


def _slice_telegram_utf16(text: str, offset: int, length: int) -> str:
    """Slice text using Telegram UTF-16 code unit offset/length."""
    if not text or offset < 0 or length <= 0:
        return ""
    encoded = text.encode("utf-16-le")
    start = offset * 2
    end = (offset + length) * 2
    if start >= len(encoded):
        return ""
    return encoded[start:end].decode("utf-16-le", errors="ignore")


def extract_urls_from_telegram_message(
    text: str,
    entities: list[dict[str, Any]] | None = None,
    caption_entities: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Extract normalized candidate URLs from Telegram message text and URL/text_link entities."""
    found: list[str] = []

    def _add(raw_candidate: str) -> None:
        norm = normalize_submitted_url(raw_candidate)
        if norm and norm not in found:
            found.append(norm)

    raw_text = _ZERO_WIDTH_RE.sub("", str(text or "")).replace("\u00a0", " ")
    all_entities: list[dict[str, Any]] = []
    if isinstance(entities, list):
        all_entities.extend(e for e in entities if isinstance(e, dict))
    if isinstance(caption_entities, list):
        all_entities.extend(e for e in caption_entities if isinstance(e, dict))

    # 1. Explicit Telegram text_link and url entities
    for ent in all_entities:
        etype = str(ent.get("type") or "").strip().lower()
        if etype == "text_link" and ent.get("url"):
            _add(str(ent["url"]))
        elif etype == "url":
            try:
                off = int(ent.get("offset", 0))
                ln = int(ent.get("length", 0))
            except (TypeError, ValueError):
                continue
            snippet = _slice_telegram_utf16(raw_text, off, ln)
            if snippet:
                _add(snippet)

    # 2. Markdown [label](url) links in raw text
    for md in _MARKDOWN_LINK_RE.finditer(raw_text):
        _add(md.group(1))

    # 3. Direct URLs in text (includes http/unsafe schemes so caller rejects them honestly)
    for m in _ANY_SCHEME_URL_RE.finditer(raw_text):
        _add(m.group(0))

    return found


def _enforce_https_safe_url(raw_url: str, *, resolve_dns: bool = True) -> str:
    """Strictly require HTTPS and pass core SSRF validation."""
    cleaned = normalize_submitted_url(raw_url)
    if not cleaned:
        raise ValueError("Affiliate URL is required.")
    parsed = urlparse(cleaned)
    if (parsed.scheme or "").lower() != "https":
        raise ValueError("Only HTTPS URLs are permitted.")
    if parsed.username or parsed.password:
        raise ValueError("URLs containing embedded credentials are not permitted.")
    return validate_safe_external_url(cleaned, resolve_dns=resolve_dns)


def _is_shortlink_host(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower().strip(".").removeprefix("www.")
    return bool(host and (host in _SHORTLINK_HOSTS or _is_amazon_shortlink_host(host) or is_amazon_shortlink_host(host)))


def _extract_tracking_params(url: str) -> list[str]:
    pairs = parse_qsl(urlparse(url).query, keep_blank_values=False)
    present: list[str] = []
    for k, v in pairs:
        kl = (k or "").strip().lower()
        if v and kl in KNOWN_TRACKING_PARAM_KEYS and kl not in present:
            present.append(kl)
    return present


def _extract_tag_from_url(url: str) -> str:
    """Extract partner tag (e.g. tag=...) from affiliate URL without fabricating one."""
    try:
        parsed = urlparse(url)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False):
            if k.strip().lower() == "tag" and v.strip():
                return v.strip()
    except Exception:
        pass
    return ""


def _preserve_tracking_params_on_resolved_url(
    resolved_url: str,
    hops: list[str],
) -> tuple[str, list[str]]:
    """Preserve affiliate tracking parameters seen across shortlink hops without inventing tags."""
    observed_keys: list[str] = []
    missing_pairs: list[tuple[str, str]] = []
    parsed_res = urlparse(resolved_url)
    res_pairs = parse_qsl(parsed_res.query, keep_blank_values=True)
    res_key_set = {k.lower() for k, _ in res_pairs if k}
    added_keys: set[str] = set()

    for hop_url in hops:
        for k, v in parse_qsl(urlparse(hop_url).query, keep_blank_values=False):
            kl = (k or "").strip().lower()
            if not kl or not v or kl not in KNOWN_TRACKING_PARAM_KEYS:
                continue
            if kl not in observed_keys:
                observed_keys.append(kl)
            if kl not in res_key_set and kl not in added_keys:
                missing_pairs.append((k, v))
                added_keys.add(kl)

    if not missing_pairs:
        return resolved_url, observed_keys

    merged_query = urlencode(res_pairs + missing_pairs, doseq=True)
    updated_url = urlunparse(
        (
            parsed_res.scheme,
            parsed_res.netloc,
            parsed_res.path,
            parsed_res.params,
            merged_query,
            parsed_res.fragment,
        )
    )
    return updated_url, observed_keys


def extract_normalized_amazon_asin(url: str) -> str | None:
    """Extract and normalize a 10-character Amazon ASIN without fabricating one."""
    asin = _extract_amazon_asin_from_url(url)
    if not asin:
        return None
    normalized = asin.strip().upper()
    if len(normalized) == 10 and re.match(r"^[A-Z0-9]{10}$", normalized):
        return normalized
    return None


def resolve_shortlink_safely(
    url: str,
    *,
    max_hops: int = 5,
    resolve_dns: bool = True,
    timeout: int = 8,
    http_get=None,
) -> dict[str, Any]:
    """Securely resolve supported shortened affiliate URLs with per-hop SSRF checks.

    - Recognizes link.amazon, amzn.to, amzn.in, and other supported shortlink hosts.
    - Enforces HTTPS on the initial URL and every redirect Location target.
    - Uses allow_redirects=False and validates every redirect hop against SSRF rules.
    - Blocks loopback, private, link-local/metadata IPs, and redirect loops.
    - Verifies Amazon shortlinks resolve to an authorized Amazon storefront & valid ASIN.
    - Preserves original affiliate tracking parameters and never fabricates tags.
    """
    try:
        current = _enforce_https_safe_url(url, resolve_dns=resolve_dns)
    except ValueError as exc:
        return {
            "ok": False,
            "ssrf_blocked": True,
            "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
            "stage_label": FAILURE_STAGE_LABELS[FAILURE_STAGE_LINK_RESOLUTION],
            "error": str(exc),
            "original_url": (url or "").strip(),
            "resolved_url": "",
            "is_shortlink": False,
            "hops": [],
            "resolution_status": "blocked",
        }

    is_short = _is_shortlink_host(current)
    initial_host = (urlparse(current).hostname or "").lower().strip(".").removeprefix("www.")
    is_amazon_short = _is_amazon_shortlink_host(initial_host) or is_amazon_shortlink_host(initial_host)
    tracking_original = _extract_tracking_params(current)

    if not is_short:
        return {
            "ok": True,
            "ssrf_blocked": False,
            "failure_stage": None,
            "original_url": current,
            "resolved_url": current,
            "is_shortlink": False,
            "hops": [current],
            "resolution_status": "direct_url",
            "asin": extract_normalized_amazon_asin(current),
            "authorized_merchant": True,
            "tracking_params_present": tracking_original,
            "fabricated_tag": False,
        }

    getter = http_get or requests.get
    hops = [current]
    visited = {current}
    resolution_status = "resolved"
    warning = ""
    last_status_code = 0

    for _ in range(max(1, min(max_hops, 8))):
        try:
            resp = getter(
                current,
                allow_redirects=False,
                stream=True,
                timeout=timeout,
                headers={"User-Agent": "AffiliatePilot-LinkCheck/4.0"},
            )
        except Exception as exc:
            resolution_status = "unresolved_network"
            warning = f"Shortlink could not be expanded safely: {sanitize_error_message(str(exc), 160)}"
            break

        try:
            status_code = int(getattr(resp, "status_code", 0) or 0)
            last_status_code = status_code
            headers = getattr(resp, "headers", {}) or {}
            location = headers.get("Location") or headers.get("location") or ""
        finally:
            close_fn = getattr(resp, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

        if status_code not in (301, 302, 303, 307, 308) or not location:
            if status_code >= 400:
                resolution_status = "unresolved_http_error"
                warning = f"Shortlink returned HTTP {status_code} without redirecting."
            elif _is_shortlink_host(current):
                resolution_status = "unresolved_no_redirect"
                warning = "Shortlink did not redirect to a merchant product destination."
            break

        next_url = urljoin(current, str(location).strip())
        try:
            safe_next = _enforce_https_safe_url(next_url, resolve_dns=resolve_dns)
        except ValueError as exc:
            return {
                "ok": False,
                "ssrf_blocked": True,
                "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
                "stage_label": FAILURE_STAGE_LABELS[FAILURE_STAGE_LINK_RESOLUTION],
                "error": f"Redirect blocked by safety policy: {exc}",
                "original_url": hops[0],
                "resolved_url": "",
                "is_shortlink": True,
                "hops": hops,
                "resolution_status": "redirect_blocked",
            }

        if safe_next in visited:
            return {
                "ok": False,
                "ssrf_blocked": False,
                "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
                "stage_label": FAILURE_STAGE_LABELS[FAILURE_STAGE_LINK_RESOLUTION],
                "error": "Redirect loop detected while resolving shortened affiliate link.",
                "original_url": hops[0],
                "resolved_url": "",
                "is_shortlink": True,
                "hops": hops + [safe_next],
                "resolution_status": "redirect_loop",
            }

        hops.append(safe_next)
        visited.add(safe_next)
        current = safe_next

        # Stop early once we reach a non-shortlink destination (never scrape merchant pages).
        if not _is_shortlink_host(current):
            break
    else:
        resolution_status = "max_hops_reached"
        warning = "Shortlink exceeded maximum redirect hops."

    final_resolved, combined_tracking = _preserve_tracking_params_on_resolved_url(current, hops)
    resolved_host = (urlparse(final_resolved).hostname or "").lower().strip(".").removeprefix("www.")

    if resolution_status in ("unresolved_network", "unresolved_http_error", "unresolved_no_redirect", "max_hops_reached") or _is_shortlink_host(final_resolved):
        return {
            "ok": False,
            "ssrf_blocked": False,
            "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
            "stage_label": FAILURE_STAGE_LABELS[FAILURE_STAGE_LINK_RESOLUTION],
            "error": warning or "Shortlink could not be expanded to an authorized merchant product URL.",
            "original_url": hops[0],
            "resolved_url": final_resolved if not _is_shortlink_host(final_resolved) else "",
            "is_shortlink": True,
            "hops": hops,
            "resolution_status": resolution_status if resolution_status != "resolved" else "unresolved_shortlink",
            "http_status": last_status_code or None,
            "asin": None,
            "authorized_merchant": False,
            "tracking_params_present": combined_tracking,
            "fabricated_tag": False,
            "warning": warning,
        }

    if is_amazon_short and not _is_amazon_domain(resolved_host):
        return {
            "ok": False,
            "ssrf_blocked": False,
            "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
            "stage_label": FAILURE_STAGE_LABELS[FAILURE_STAGE_LINK_RESOLUTION],
            "error": (
                f"Amazon shortlink resolved to '{resolved_host}', which is not an authorized Amazon storefront domain."
            ),
            "original_url": hops[0],
            "resolved_url": final_resolved,
            "is_shortlink": True,
            "hops": hops,
            "resolution_status": "unauthorized_merchant",
            "asin": None,
            "authorized_merchant": False,
            "tracking_params_present": combined_tracking,
            "fabricated_tag": False,
            "warning": warning,
        }

    asin = extract_normalized_amazon_asin(final_resolved)
    if (is_amazon_short or _is_amazon_domain(resolved_host)) and not asin:
        return {
            "ok": False,
            "ssrf_blocked": False,
            "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
            "stage_label": FAILURE_STAGE_LABELS[FAILURE_STAGE_LINK_RESOLUTION],
            "error": "Expanded Amazon link does not contain a valid 10-character product ASIN.",
            "original_url": hops[0],
            "resolved_url": final_resolved,
            "is_shortlink": True,
            "hops": hops,
            "resolution_status": "asin_missing_or_invalid",
            "asin": None,
            "authorized_merchant": True,
            "tracking_params_present": combined_tracking,
            "fabricated_tag": False,
            "warning": warning,
        }

    return {
        "ok": True,
        "ssrf_blocked": False,
        "failure_stage": None,
        "original_url": hops[0],
        "resolved_url": final_resolved,
        "is_shortlink": True,
        "hops": hops,
        "resolution_status": resolution_status,
        "asin": asin,
        "authorized_merchant": True,
        "tracking_params_present": combined_tracking,
        "fabricated_tag": False,
        "warning": warning,
    }


def _detect_image_format_and_size(data: bytes) -> tuple[str | None, int | None, int | None]:
    """Safely detect JPEG/PNG/WebP format and pixel dimensions from binary magic bytes."""
    if not data or len(data) < 24:
        return None, None, None

    # PNG
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        try:
            w, h = struct.unpack(">II", data[16:24])
            return "image/png", int(w), int(h)
        except Exception:
            return "image/png", None, None

    # WebP (RIFF....WEBP)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk_type = data[12:16]
        try:
            if chunk_type == b"VP8X" and len(data) >= 30:
                w = 1 + int.from_bytes(data[24:27], "little")
                h = 1 + int.from_bytes(data[27:30], "little")
                return "image/webp", w, h
            if chunk_type == b"VP8L" and len(data) >= 25:
                bits = int.from_bytes(data[21:25], "little")
                w = (bits & 0x3FFF) + 1
                h = ((bits >> 14) & 0x3FFF) + 1
                return "image/webp", w, h
            if chunk_type == b"VP8 " and len(data) >= 30:
                w = int.from_bytes(data[26:28], "little") & 0x3FFF
                h = int.from_bytes(data[28:30], "little") & 0x3FFF
                return "image/webp", w, h
        except Exception:
            pass
        return "image/webp", None, None

    # JPEG (FF D8 FF)
    if data[:3] == b"\xff\xd8\xff":
        idx = 2
        length = len(data)
        while idx < length - 9:
            if data[idx] != 0xFF:
                idx += 1
                continue
            marker = data[idx + 1]
            idx += 2
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if idx + 2 > length:
                break
            seg_len = int.from_bytes(data[idx : idx + 2], "big")
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if idx + 7 <= length:
                    h, w = struct.unpack(">HH", data[idx + 3 : idx + 7])
                    return "image/jpeg", int(w), int(h)
                break
            if seg_len < 2:
                break
            idx += seg_len
        return "image/jpeg", None, None

    return None, None, None


# ---------------------------------------------------------------------------
# Workspace Metadata & Audit Helpers (Zero Migrations)
# ---------------------------------------------------------------------------
def _load_intake_v4_state(workspace) -> dict[str, Any]:
    """Batch-load V4 metadata, approvals, rejections, media logs & prepared jobs."""
    logs = list(
        AuditLog.objects.filter(
            workspace=workspace,
            action__in=[
                _ACTION_VERIFY_META,
                _ACTION_APPROVED,
                _ACTION_REJECTED,
                _ACTION_MEDIA_UPLOADED,
                _ACTION_CONTENT_PREPARED,
                _ACTION_LINK_INTAKE,
                _ACTION_MISSING_INFO,
                "product.discovery_v2.rejected",
                "product.discovery_v2.unrejected",
            ],
        ).order_by("created_at")
    )
    meta_by_product: dict[str, dict[str, Any]] = {}
    approved_by_product: dict[str, dict[str, Any]] = {}
    rejected_by_product: dict[str, dict[str, Any]] = {}
    media_verified_ids: set[str] = set()
    content_prepared_map: dict[str, dict[str, Any]] = {}
    link_intake_map: dict[str, dict[str, Any]] = {}

    for log in logs:
        rid = str(log.resource_id or "")
        data = log.metadata if isinstance(log.metadata, dict) else {}
        if not rid:
            continue
        if log.action == _ACTION_VERIFY_META:
            prev = meta_by_product.get(rid, {})
            merged = dict(prev)
            for k, v in data.items():
                if v not in (None, ""):
                    merged[k] = v
            meta_by_product[rid] = merged
        elif log.action == _ACTION_APPROVED:
            approved_by_product[rid] = {
                "approved_at": log.created_at.isoformat(),
                "actor": getattr(log.actor, "email", None) or data.get("actor_label", "owner"),
                "note": data.get("note", ""),
            }
            rejected_by_product.pop(rid, None)
        elif log.action in (_ACTION_REJECTED, "product.discovery_v2.rejected"):
            rejected_by_product[rid] = {
                "rejected_at": log.created_at.isoformat(),
                "reason": data.get("reason") or log.summary,
            }
            approved_by_product.pop(rid, None)
        elif log.action == "product.discovery_v2.unrejected":
            rejected_by_product.pop(rid, None)
        elif log.action == _ACTION_MEDIA_UPLOADED:
            if data.get("exact_product_confirmed"):
                media_verified_ids.add(rid)
        elif log.action == _ACTION_CONTENT_PREPARED:
            content_prepared_map[rid] = {
                "prepared_at": log.created_at.isoformat(),
                "draft_ids": data.get("draft_ids", []),
                "job_ids": data.get("job_ids", []),
                "template_id": data.get("template_id"),
                "motion_style_id": data.get("motion_style_id"),
                "background_preset_id": data.get("background_preset_id"),
            }
        elif log.action == _ACTION_LINK_INTAKE:
            link_intake_map[rid] = {
                "processed_at": log.created_at.isoformat(),
                "resolved_url": data.get("resolved_url", ""),
                "is_shortlink": bool(data.get("is_shortlink")),
                "asin": data.get("asin"),
                "tracking_params_present": data.get("tracking_params_present", []),
                "opportunity_id": data.get("opportunity_id", ""),
            }

    return {
        "meta_by_product": meta_by_product,
        "approved_by_product": approved_by_product,
        "rejected_by_product": rejected_by_product,
        "media_verified_ids": media_verified_ids,
        "content_prepared_map": content_prepared_map,
        "link_intake_map": link_intake_map,
    }


def _infer_network_and_merchant(url: str, explicit_merchant: str = "") -> tuple[str, str]:
    host = (urlparse(url).hostname or "").lower().strip(".").removeprefix("www.")
    if _is_amazon_domain(host) or _is_amazon_shortlink_host(host) or is_amazon_shortlink_host(host) or is_valid_amazon_host(host):
        return "amazon", (explicit_merchant or "Amazon India")[:120]
    if "flipkart." in host or host in ("fkrt.it", "fkrt.co"):
        return "flipkart", (explicit_merchant or "Flipkart")[:120]
    label = (explicit_merchant or host.split(".")[0].replace("-", " ").title() or "Merchant")[:120]
    return "custom", label


def _find_duplicate_product(
    workspace,
    *,
    asin: str | None = None,
    canonical_url: str = "",
    original_url: str = "",
    title: str = "",
) -> Product | None:
    """Detect existing workspace product matching ASIN, canonical URL, original shortlink, or title."""
    norm_title = re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()
    if norm_title.startswith("unverified product"):
        norm_title = ""
    products = list(Product.objects.filter(workspace=workspace).select_related("network"))
    if asin:
        for p in products:
            existing_asin = (p.external_sku or "").strip().upper() or extract_asin_from_product(p)
            if existing_asin and existing_asin.upper() == asin.upper():
                return p
    if canonical_url:
        for p in products:
            if (
                normalize_url_for_dedup(p.source_url) == canonical_url
                or normalize_url_for_dedup(p.affiliate_url) == canonical_url
            ):
                return p
    if original_url:
        for p in products:
            if (
                normalize_url_for_dedup(p.source_url) == original_url
                or normalize_url_for_dedup(p.affiliate_url) == original_url
            ):
                return p
    if norm_title and len(norm_title) >= 8:
        for p in products:
            existing_norm = re.sub(r"[^a-z0-9]+", " ", (p.title or "").lower()).strip()
            if existing_norm == norm_title:
                return p
    # Match Shopify-style /collections/.../products/<handle> with /products/<handle> on same host
    from .merchant_enrichment import extract_product_handle, urls_match_exact_product

    for candidate in (canonical_url, original_url):
        if candidate and extract_product_handle(candidate):
            for p in products:
                if (p.source_url and urls_match_exact_product(candidate, p.source_url)) or (
                    p.affiliate_url and urls_match_exact_product(candidate, p.affiliate_url)
                ):
                    return p
    return None


def _match_research_opportunity(workspace, opportunity_id: str = "", title: str = "") -> dict[str, Any] | None:
    """Match intake link to an existing Google Trends RSS opportunity stored in AuditLog."""
    if not opportunity_id and not title:
        return None
    logs = AuditLog.objects.filter(
        workspace=workspace,
        action="product.discovery_v2.trend_opportunity",
    ).order_by("-created_at")[:80]
    norm_title = (title or "").strip().lower()
    for log in logs:
        rid = str(log.resource_id or "")
        meta = log.metadata if isinstance(log.metadata, dict) else {}
        if opportunity_id and (rid == opportunity_id or rid.startswith(opportunity_id)):
            return {"id": rid, "query": meta.get("query", ""), "category_v2": meta.get("category_v2", "")}
        q = str(meta.get("query") or "").strip().lower()
        if norm_title and q and (q in norm_title or norm_title in q):
            return {"id": rid, "query": meta.get("query", ""), "category_v2": meta.get("category_v2", "")}
    return None


# ---------------------------------------------------------------------------
# Automatic Product Verification Checker
# ---------------------------------------------------------------------------
def verify_product_completeness_v4(
    product,
    *,
    metadata: dict[str, Any] | None = None,
    media_check: dict[str, Any] | None = None,
    exact_media_confirmed: bool = False,
) -> dict[str, Any]:
    """Validate exact product identity, metadata, URLs, and authorized media availability."""
    meta = metadata if isinstance(metadata, dict) else {}
    media = media_check if isinstance(media_check, dict) else verify_media_identity_and_quality(product)

    asin = (
        (getattr(product, "external_sku", "") or "").strip().upper()
        or extract_asin_from_product(product)
        or (str(meta.get("asin") or "").strip().upper())
    )
    title = (getattr(product, "title", "") or "").strip()
    brand = (str(meta.get("brand") or "").strip())
    model = (str(meta.get("model") or "").strip())
    category = (getattr(product, "category", "") or "").strip()
    specs = (getattr(product, "description", "") or "").strip() or str(meta.get("specifications") or "").strip()
    source_url = (getattr(product, "source_url", "") or "").strip()
    affiliate_url = (getattr(product, "affiliate_url", "") or "").strip()

    has_safe_source = False
    if source_url:
        try:
            _enforce_https_safe_url(source_url, resolve_dns=False)
            has_safe_source = True
        except ValueError:
            has_safe_source = False

    has_safe_affiliate = False
    if affiliate_url and "pending-affiliate-link" not in affiliate_url.lower():
        try:
            _enforce_https_safe_url(affiliate_url, resolve_dns=False)
            has_safe_affiliate = True
        except ValueError:
            has_safe_affiliate = False

    has_authorized_media = bool(media.get("ready_for_content"))
    has_rights_source = bool((media.get("rights_source") or "").strip())
    identity_confirmed = bool(meta.get("identity_verified")) or bool(asin) or (bool(brand) and bool(model))

    checks = {
        "exact_identity": bool(identity_confirmed),
        "title": len(title) >= 5 and not title.lower().startswith("unverified product"),
        "brand": bool(brand),
        "model": bool(model),
        "category": bool(category and category != "unknown"),
        "specifications": len(specs) >= 12,
        "product_url": has_safe_source,
        "affiliate_url": has_safe_affiliate,
        "authorized_media": has_authorized_media and has_rights_source and (exact_media_confirmed or bool(media.get("identity_verified"))),
    }

    missing_fields: list[str] = []
    if not checks["affiliate_url"]:
        missing_fields.append("HTTPS product-specific affiliate URL")
    if not checks["product_url"]:
        missing_fields.append("Valid HTTPS product URL")
    if not checks["title"]:
        missing_fields.append("Verified product title")
    if not checks["brand"]:
        missing_fields.append("Brand name")
    if not checks["model"]:
        missing_fields.append("Model name or number")
    if not checks["exact_identity"]:
        missing_fields.append("Exact product identity (ASIN or brand + model)")
    if not checks["category"]:
        missing_fields.append("Product category")
    if not checks["specifications"]:
        missing_fields.append("Verified product specifications")
    if not checks["authorized_media"]:
        if not has_authorized_media:
            missing_fields.append("Authorized product photograph")
        elif not has_rights_source:
            missing_fields.append("Media usage-rights evidence (rights_source)")
        else:
            missing_fields.append("Exact photographed product confirmation")

    verification_fields_ok = all(
        checks[k] for k in ("exact_identity", "title", "brand", "model", "category", "specifications", "product_url", "affiliate_url")
    )
    all_ok = verification_fields_ok and checks["authorized_media"]

    if not checks["affiliate_url"] or not checks["product_url"]:
        failure_stage = FAILURE_STAGE_LINK_RESOLUTION
        next_action = "Submit a valid HTTPS affiliate URL that resolves to an authorized merchant product."
    elif not verification_fields_ok:
        failure_stage = FAILURE_STAGE_PRODUCT_METADATA
        next_action = "Provide missing product metadata (title, brand, model, specifications)."
    elif not checks["authorized_media"]:
        failure_stage = FAILURE_STAGE_AUTHORIZED_MEDIA
        next_action = "Upload authorized product photograph with usage-rights evidence."
    else:
        failure_stage = None
        next_action = "Approve product for content preparation."

    return {
        "verified": all_ok,
        "metadata_verified": verification_fields_ok,
        "media_verified": checks["authorized_media"],
        "failure_stage": failure_stage,
        "stage_label": FAILURE_STAGE_LABELS.get(failure_stage, "") if failure_stage else "",
        "checks": checks,
        "asin": asin or None,
        "brand": brand,
        "model": model,
        "missing_fields": missing_fields,
        "next_action": next_action,
    }


def _request_missing_info_telegram(
    workspace,
    product,
    missing_fields: list[str],
    actor=None,
    *,
    failure_stage: str | None = None,
    resolved_url: str = "",
    asin: str = "",
    sources_checked: list[str] | None = None,
) -> bool:
    if not missing_fields:
        return False
    short_id = str(product.id)[:8]
    stage_label = FAILURE_STAGE_LABELS.get(failure_stage or "", "Product Verification")
    extra_lines: list[str] = []
    if asin:
        extra_lines.append(f"ASIN: {asin}")
    if resolved_url:
        extra_lines.append(f"Resolved URL: {resolved_url[:140]}")
    if sources_checked:
        extra_lines.append(f"Authorized Sources Checked: {', '.join(sources_checked)}")
    extra_block = ("\n" + "\n".join(extra_lines)) if extra_lines else ""
    msg = (
        f"Verification Details Required [Stage: {stage_label}]\n"
        f"Product: {product.title[:100]}\n"
        f"ID: {short_id}{extra_block}\n"
        f"Missing:\n- " + "\n- ".join(missing_fields) + "\n\n"
        f"Update details in Product Onboarding V4 dashboard or reply with authorized photo/info."
    )
    delivered = False
    try:
        delivered = send_workspace_telegram_message(workspace, msg)
    except Exception:
        delivered = False

    Notification.objects.create(
        workspace=workspace,
        event_type="product.verification_required",
        severity=Notification.Severity.WARNING,
        title=f"{stage_label} Required: {product.title[:65]}",
        message=msg,
        delivered_telegram=delivered,
    )
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action=_ACTION_MISSING_INFO,
        resource_type="Product",
        resource_id=str(product.id),
        summary=f"Requested {len(missing_fields)} missing {stage_label.lower()} item(s) for '{product.title[:60]}'.",
        metadata={
            "failure_stage": failure_stage,
            "stage_label": stage_label,
            "asin": asin,
            "resolved_url": resolved_url,
            "sources_checked": sources_checked or [],
            "missing_fields": missing_fields,
            "delivered_telegram": delivered,
        },
    )
    return delivered


# ---------------------------------------------------------------------------
# Affiliate Link Intake V4 (Create or Update Draft Product)
# ---------------------------------------------------------------------------
def _record_link_resolution_failure(
    workspace,
    *,
    original_url: str,
    resolution: dict[str, Any],
    error: str,
    source: str,
    actor=None,
    notify_telegram: bool = True,
) -> bool:
    """Persist structured AuditLog + Notification and optional Telegram alert for link resolution failures."""
    if workspace is None:
        return False
    res_status = str(resolution.get("resolution_status") or "failed")
    resolved_url = str(resolution.get("resolved_url") or "")
    safe_error = sanitize_error_message(error, max_length=260)
    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action=_ACTION_LINK_RESOLUTION_FAILED,
        resource_type="Workspace",
        resource_id=str(workspace.id),
        summary=f"Link resolution failed ({res_status}): {safe_error}",
        metadata={
            "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
            "resolution_status": res_status,
            "ssrf_blocked": bool(resolution.get("ssrf_blocked")),
            "is_shortlink": bool(resolution.get("is_shortlink")),
            "original_url": (original_url or "")[:400],
            "resolved_url": resolved_url[:400],
            "hops_count": len(resolution.get("hops") or []),
            "source": source,
            "error": safe_error,
        },
    )
    delivered = False
    submitted_info = _detect_url_merchant(original_url or resolved_url)
    if submitted_info["route"] == "amazon":
        action_hint = "Submit a working HTTPS Amazon link with a valid 10-character product ASIN."
    else:
        m_label = submitted_info["merchant_label"] or "merchant"
        action_hint = f"Submit a valid public HTTPS {m_label} product URL supported by an approved Cuelinks campaign."
    msg = (
        f"Link Resolution Failed [Stage: Link Resolution]\n"
        f"Status: {res_status}\n"
        f"Submitted URL: {(original_url or '')[:140]}\n"
        f"Reason: {safe_error}\n"
        f"Action: {action_hint}"
    )
    if notify_telegram:
        try:
            delivered = bool(send_workspace_telegram_message(workspace, msg))
        except Exception:
            delivered = False
    Notification.objects.create(
        workspace=workspace,
        event_type="product.link_resolution_failed",
        severity=Notification.Severity.WARNING,
        title=f"Link Resolution Failed ({res_status})",
        message=msg,
        delivered_telegram=delivered,
    )
    return delivered


def _is_product_human_rejected(workspace, product_id: str) -> bool:
    """Return True only when an explicit human rejection is still the latest moderation decision."""
    logs = list(
        AuditLog.objects.filter(
            workspace=workspace,
            resource_id=str(product_id),
            action__in=[
                _ACTION_REJECTED,
                "product.discovery_v2.rejected",
                "product.discovery_v2.unrejected",
                _ACTION_APPROVED,
            ],
        ).order_by("-created_at")[:1]
    )
    if not logs:
        return False
    return logs[0].action in (_ACTION_REJECTED, "product.discovery_v2.rejected")


def intake_affiliate_link_v4(
    workspace,
    affiliate_url: str,
    *,
    title: str = "",
    brand: str = "",
    model: str = "",
    category: str = "",
    specifications: str = "",
    source_url: str = "",
    merchant: str = "",
    opportunity_id: str = "",
    product_id: str = "",
    current_price: Decimal | str = Decimal("0.00"),
    actor=None,
    source: str = "dashboard",
    resolve_dns: bool = True,
    http_get=None,
    catalog_client: Any = None,
    notify_telegram: bool = True,
) -> dict[str, Any]:
    """Process a submitted affiliate URL safely, resolve shortlinks, dedupe, enrich, and verify."""
    resolution = resolve_shortlink_safely(
        affiliate_url,
        max_hops=5,
        resolve_dns=resolve_dns,
        http_get=http_get,
    )
    if not resolution.get("ok"):
        err_msg = resolution.get("error", "Affiliate URL rejected.")
        _record_link_resolution_failure(
            workspace,
            original_url=resolution.get("original_url") or affiliate_url,
            resolution=resolution,
            error=err_msg,
            source=source,
            actor=actor,
            notify_telegram=notify_telegram,
        )
        return {
            "ok": False,
            "error": err_msg,
            "ssrf_blocked": bool(resolution.get("ssrf_blocked")),
            "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
            "stage": FAILURE_STAGE_LINK_RESOLUTION,
            "stage_label": FAILURE_STAGE_LABELS[FAILURE_STAGE_LINK_RESOLUTION],
            "resolution_status": resolution.get("resolution_status", "blocked"),
            "resolution": resolution,
        }

    original_affiliate_url = resolution["original_url"]
    resolved_url = resolution["resolved_url"]
    asin = resolution.get("asin")
    tracking_params = resolution.get("tracking_params_present", [])

    # Direct Amazon URLs must also resolve to a valid 10-character ASIN (no unidentifiable Amazon drafts).
    resolved_host = (urlparse(resolved_url).hostname or "").lower().strip(".").removeprefix("www.")
    if (_is_amazon_domain(resolved_host) or _is_amazon_shortlink_host(resolved_host)) and not asin:
        err_msg = "Submitted Amazon URL does not contain a valid 10-character product ASIN."
        failed_res = {**resolution, "resolution_status": "asin_missing_or_invalid"}
        _record_link_resolution_failure(
            workspace,
            original_url=original_affiliate_url,
            resolution=failed_res,
            error=err_msg,
            source=source,
            actor=actor,
            notify_telegram=notify_telegram,
        )
        return {
            "ok": False,
            "error": err_msg,
            "ssrf_blocked": False,
            "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
            "stage": FAILURE_STAGE_LINK_RESOLUTION,
            "stage_label": FAILURE_STAGE_LABELS[FAILURE_STAGE_LINK_RESOLUTION],
            "resolution_status": "asin_missing_or_invalid",
            "resolution": failed_res,
        }

    # Validate optional explicit source_url as HTTPS & SSRF-safe (never scrape it).
    safe_source_url = resolved_url
    if (source_url or "").strip():
        try:
            safe_source_url = _enforce_https_safe_url(source_url, resolve_dns=resolve_dns)
        except ValueError as exc:
            return {
                "ok": False,
                "error": f"Invalid product URL: {exc}",
                "ssrf_blocked": True,
                "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
                "stage": FAILURE_STAGE_LINK_RESOLUTION,
                "stage_label": FAILURE_STAGE_LABELS[FAILURE_STAGE_LINK_RESOLUTION],
                "resolution_status": "blocked",
            }

    canonical_resolved = normalize_url_for_dedup(resolved_url)
    canonical_original = normalize_url_for_dedup(original_affiliate_url)

    # Route eligible non-Amazon URLs through Cuelinks BEFORE defaulting to custom/manual entry.
    is_amazon_resolved = bool(
        asin or _is_amazon_domain(resolved_host) or _is_amazon_shortlink_host(resolved_host)
    )
    if not is_amazon_resolved:
        return intake_merchant_via_cuelinks_v4(
            workspace,
            resolved_url,
            title=title,
            product_id=product_id,
            actor=actor,
            source=source,
            resolve_dns=resolve_dns,
            http_get=http_get,
            notify_telegram=notify_telegram,
        )

    opportunity = _match_research_opportunity(workspace, opportunity_id=opportunity_id, title=title)

    # Locate existing product: explicit product_id > duplicate/existing unverified candidate detection
    product = None
    matched_existing = False
    if product_id:
        product = Product.objects.filter(workspace=workspace, id=product_id).first()
        if not product:
            return {
                "ok": False,
                "error": "Selected product was not found in this workspace.",
                "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
            }
        # If product already has an Amazon ASIN and submitted link resolves to a DIFFERENT ASIN, reject!
        existing_asin = (product.external_sku or "").strip().upper() or extract_asin_from_product(product)
        if existing_asin and asin and existing_asin.upper() != asin.upper():
            return {
                "ok": False,
                "error": "Submitted affiliate link ASIN does not match the selected product.",
                "asin_mismatch": True,
                "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
                "stage": FAILURE_STAGE_LINK_RESOLUTION,
                "expected_asin": existing_asin.upper(),
                "submitted_asin": asin.upper(),
            }
        matched_existing = True
    else:
        product = _find_duplicate_product(
            workspace,
            asin=asin,
            canonical_url=canonical_resolved,
            original_url=canonical_original,
            title=title,
        )
        matched_existing = product is not None

    # Never fabricate product names, ASINs, or specs
    net_slug, resolved_merchant = _infer_network_and_merchant(resolved_url, explicit_merchant=merchant)
    cleaned_title = (title or "").strip()
    cleaned_brand = (brand or "").strip()
    cleaned_model = (model or "").strip()
    cleaned_specs = (specifications or "").strip()
    reprocessed_unverified = False

    with transaction.atomic():
        network, _ = AffiliateNetwork.objects.get_or_create(
            slug=net_slug,
            defaults={"name": resolved_merchant},
        )
        if product is None:
            cat_slug = (
                (opportunity or {}).get("category_v2")
                or infer_v2_category_slug(cleaned_title or cleaned_brand or cleaned_model, description=cleaned_specs)
            )
            cat_entry = DISCOVERY_V2_CATEGORY_MAP.get(cat_slug) or DISCOVERY_V2_CATEGORY_MAP["electronics"]
            db_category = (
                category.strip().lower()
                if category and category.strip().lower() in dict(Product.Category.choices)
                else cat_entry["db_category"]
            )
            try:
                price_dec = Decimal(str(current_price or "0.00"))
                if price_dec < 0:
                    price_dec = Decimal("0.00")
            except Exception:
                price_dec = Decimal("0.00")

            extracted_tag = _extract_tag_from_url(original_affiliate_url)
            display_title = cleaned_title or (
                f"Unverified product ({asin})" if asin else "Unverified product — title required"
            )
            display_desc = cleaned_specs or ""
            
            # Ensure workspace AffiliateAccount exists for Amazon without falsely marking live API CONNECTED
            # or assigning numeric Cuelinks publisher IDs to Amazon accounts.
            safe_amazon_tag = (
                extracted_tag
                if extracted_tag and not extracted_tag.isdigit()
                else ""
            )
            aff_account = AffiliateAccount.objects.filter(workspace=workspace, network=network).order_by("-last_verified_at").first()
            if not aff_account and net_slug == "amazon":
                aff_account = AffiliateAccount.objects.create(
                    workspace=workspace,
                    network=network,
                    account_label="Default Amazon Account",
                    partner_tag=safe_amazon_tag,
                    status=AffiliateAccount.Status.PENDING_VERIFICATION if safe_amazon_tag else AffiliateAccount.Status.NOT_CONFIGURED,
                    last_verified_at=None,
                )
            elif aff_account and safe_amazon_tag and net_slug == "amazon" and not aff_account.partner_tag:
                aff_account.partner_tag = safe_amazon_tag
                aff_account.save(update_fields=["partner_tag", "updated_at"])

            product = Product.objects.create(
                workspace=workspace,
                network=network,
                account=aff_account,
                external_sku=(asin or "")[:120],
                title=display_title[:240],
                merchant=resolved_merchant[:120],
                category=db_category,
                description=display_desc,
                current_price=price_dec,
                source_url=safe_source_url[:600],
                affiliate_url=original_affiliate_url[:1000],
                status=Product.Status.DRAFT,
                verified_at=None,
                availability=Product.Availability.UNKNOWN,
                is_preview_fixture=False,
            )
            created_draft = True
        else:
            # Reprocess / update existing candidate preserving owner tracking parameters
            was_unverified = (
                not (product.external_sku or "").strip()
                or (product.title or "").lower().startswith("unverified product")
                or _is_shortlink_host(product.source_url or "")
            )
            update_fields = ["affiliate_url", "updated_at"]
            product.affiliate_url = original_affiliate_url[:1000]
            if asin and not (product.external_sku or "").strip():
                product.external_sku = asin[:120]
                update_fields.append("external_sku")
            if cleaned_title and (
                not product.title or product.title.lower().startswith("unverified product")
            ):
                product.title = cleaned_title[:240]
                update_fields.append("title")
            elif asin and (product.title or "").lower().startswith("unverified product —"):
                product.title = f"Unverified product ({asin})"[:240]
                update_fields.append("title")
            if cleaned_specs and len(cleaned_specs) > len(product.description or ""):
                product.description = cleaned_specs
                update_fields.append("description")
            if safe_source_url and (
                not product.source_url
                or _is_shortlink_host(product.source_url)
                or normalize_url_for_dedup(product.source_url) == canonical_original
            ):
                product.source_url = safe_source_url[:600]
                update_fields.append("source_url")
            if net_slug == "amazon" and (
                not product.network_id
                or product.network.slug != "amazon"
                or (product.merchant or "").strip().lower() in ("", "link", "merchant", "custom")
            ):
                product.network = network
                product.merchant = resolved_merchant[:120]
                update_fields.extend(["network", "merchant"])
            if was_unverified and product.status == Product.Status.PAUSED and not _is_product_human_rejected(workspace, str(product.id)):
                product.status = Product.Status.DRAFT
                update_fields.append("status")
                reprocessed_unverified = True
            
            extracted_tag = _extract_tag_from_url(original_affiliate_url)
            safe_amazon_tag = (
                extracted_tag
                if extracted_tag and not extracted_tag.isdigit()
                else ""
            )
            aff_account = AffiliateAccount.objects.filter(workspace=workspace, network=network).order_by("-last_verified_at").first()
            if not aff_account and net_slug == "amazon":
                aff_account = AffiliateAccount.objects.create(
                    workspace=workspace,
                    network=network,
                    account_label="Default Amazon Account",
                    partner_tag=safe_amazon_tag,
                    status=AffiliateAccount.Status.PENDING_VERIFICATION if safe_amazon_tag else AffiliateAccount.Status.NOT_CONFIGURED,
                    last_verified_at=None,
                )
            elif aff_account and safe_amazon_tag and net_slug == "amazon" and not aff_account.partner_tag:
                aff_account.partner_tag = safe_amazon_tag
                aff_account.save(update_fields=["partner_tag", "updated_at"])

            if aff_account and not product.account_id:
                product.account = aff_account
                update_fields.append("account")

            product.save(update_fields=list(dict.fromkeys(update_fields)))
            created_draft = False

        # Audit and quarantine existing fallback products in workspace (reset unverified/fallback items)
        for fp in Product.objects.filter(workspace=workspace):
            if (fp.title or "").startswith("Amazon Authorized Product") or ProductMedia.objects.filter(product=fp, image_url__icontains="unsplash").exists():
                if fp.status in (Product.Status.APPROVED, Product.Status.DRAFT):
                    fp.status = Product.Status.PAUSED
                    fp.verified_at = None
                    fp.save(update_fields=["status", "verified_at", "updated_at"])
                ProductMedia.objects.filter(product=fp, image_url__icontains="unsplash").delete()

        # Ensure AffiliateLink preserves exact owner tracking params (never fabricates tag!)
        link_obj = None
        try:
            link_obj, _ = ensure_trackable_affiliate_link(
                workspace,
                product,
                source_url_override=original_affiliate_url,
                partner_tag_override=None,
            )
            if link_obj and link_obj.destination_url != original_affiliate_url:
                link_obj.destination_url = original_affiliate_url[:1000]
                link_obj.preserves_tracking_params = True
                link_obj.last_checked_at = timezone.now()
                link_obj.save(
                    update_fields=["destination_url", "preserves_tracking_params", "last_checked_at", "updated_at"]
                )
        except Exception:
            link_obj = None

        # Merge any previously verified metadata for reprocessed candidates
        prior_meta: dict[str, Any] = {}
        if matched_existing:
            for ml in AuditLog.objects.filter(
                workspace=workspace,
                action=_ACTION_VERIFY_META,
                resource_id=str(product.id),
            ).order_by("created_at"):
                if isinstance(ml.metadata, dict):
                    for k, v in ml.metadata.items():
                        if v not in (None, ""):
                            prior_meta[k] = v

        v4_meta = {
            **prior_meta,
            **{
                k: v
                for k, v in {
                    "brand": cleaned_brand,
                    "model": cleaned_model,
                    "specifications": cleaned_specs,
                    "asin": asin or "",
                    "opportunity_id": opportunity["id"] if opportunity else opportunity_id,
                    "resolved_url": resolved_url,
                    "is_shortlink": bool(resolution.get("is_shortlink")),
                    "tracking_params_present": tracking_params,
                }.items()
                if v not in (None, "")
            },
        }
        v4_meta["asin"] = asin or prior_meta.get("asin", "")
        v4_meta["resolved_url"] = resolved_url
        v4_meta["is_shortlink"] = bool(resolution.get("is_shortlink"))
        v4_meta["tracking_params_present"] = tracking_params
        v4_meta["identity_verified"] = bool(
            v4_meta.get("asin") or (v4_meta.get("brand") and v4_meta.get("model"))
        )

        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action=_ACTION_VERIFY_META,
            resource_type="Product",
            resource_id=str(product.id),
            summary=f"Recorded V4 verification metadata for '{product.title[:60]}'.",
            metadata=v4_meta,
        )
        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action="product.affiliate_link_submitted",
            resource_type="Product",
            resource_id=str(product.id),
            summary=f"Owner submitted affiliate link via {source} for '{product.title[:60]}'.",
            metadata={
                "source": source,
                "is_shortlink": bool(resolution.get("is_shortlink")),
                "resolved_url": resolved_url,
                "asin": asin,
                "tracking_params_present": tracking_params,
                "reprocessed_unverified": reprocessed_unverified,
                "fabricated_tag": False,
            },
        )
        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action=_ACTION_LINK_INTAKE,
            resource_type="Product",
            resource_id=str(product.id),
            summary=(
                f"Intake V4 processed {'shortlink' if resolution.get('is_shortlink') else 'URL'} "
                f"({'reprocessed existing' if reprocessed_unverified else ('updated duplicate' if matched_existing else 'created draft')}) for '{product.title[:60]}'."
            ),
            metadata={
                "source": source,
                "created_draft": created_draft,
                "duplicate_detected": matched_existing and not bool(product_id),
                "reprocessed_unverified": reprocessed_unverified,
                "is_shortlink": bool(resolution.get("is_shortlink")),
                "resolution_status": resolution.get("resolution_status"),
                "resolved_url": resolved_url,
                "asin": asin,
                "tracking_params_present": tracking_params,
                "opportunity_id": opportunity["id"] if opportunity else opportunity_id,
                "fabricated_tag": False,
            },
        )

    # Attempt authorized metadata enrichment from existing workspace/official sources (never scrapes!)
    sources_checked: list[str] = []
    needs_meta = (
        not (product.title or "")
        or product.title.lower().startswith("unverified product")
        or not (product.description or "").strip()
        or not v4_meta.get("brand")
        or not v4_meta.get("model")
    )
    if asin and needs_meta:
        try:
            from apps.automation.autopilot_v6 import acquire_authorized_product_info_v6

            info_res = acquire_authorized_product_info_v6(
                workspace,
                product,
                asin=asin,
                catalog_client=catalog_client,
            )
            sources_checked = list(info_res.get("sources_checked") or [])
            if isinstance(info_res.get("metadata"), dict):
                for k, v in info_res["metadata"].items():
                    if v not in (None, ""):
                        v4_meta[k] = v
            product.refresh_from_db()
        except Exception:
            pass

    media_verified = AuditLog.objects.filter(
        workspace=workspace,
        action=_ACTION_MEDIA_UPLOADED,
        resource_id=str(product.id),
    ).exists()
    verification = verify_product_completeness_v4(
        product,
        metadata=v4_meta,
        exact_media_confirmed=media_verified,
    )
    if notify_telegram and verification["missing_fields"]:
        _request_missing_info_telegram(
            workspace,
            product,
            verification["missing_fields"],
            actor=actor,
            failure_stage=verification.get("failure_stage"),
            resolved_url=resolved_url,
            asin=asin or "",
            sources_checked=sources_checked,
        )

    return {
        "ok": True,
        "product_id": str(product.id),
        "short_id": str(product.id)[:8],
        "title": product.title,
        "created_draft": created_draft,
        "duplicate_detected": matched_existing and not bool(product_id),
        "reprocessed_unverified": reprocessed_unverified,
        "matched_opportunity": opportunity,
        "affiliate_url": original_affiliate_url,
        "resolved_url": resolved_url,
        "is_shortlink": bool(resolution.get("is_shortlink")),
        "resolution_status": resolution.get("resolution_status"),
        "asin": asin,
        "tracking_params_present": tracking_params,
        "fabricated_tag": False,
        "short_code": link_obj.short_code if link_obj else None,
        "sources_checked": sources_checked,
        "failure_stage": verification.get("failure_stage"),
        "diagnostic_stage": verification.get("failure_stage"),
        "verification": verification,
        "warning": resolution.get("warning", ""),
    }


# ---------------------------------------------------------------------------
# Authorized Product Media Intake V4
# ---------------------------------------------------------------------------
def intake_authorized_product_media_v4(
    workspace,
    product,
    *,
    image_url: str = "",
    file_bytes: bytes | None = None,
    filename: str = "",
    content_type: str = "",
    rights_status: str = "",
    rights_source: str = "",
    allow_modification: bool = False,
    exact_product_confirmed: bool = False,
    request_cutout: bool = False,
    actor=None,
    uploader=None,
) -> dict[str, Any]:
    """Validate rights, identity, format & quality, then store authorized product media."""
    if product.workspace_id != workspace.id:
        return {"ok": False, "error": "Product does not belong to this workspace."}

    rs_norm = (rights_status or "").strip().lower()
    if rs_norm not in AUTHORIZED_RIGHTS_STATUSES:
        return {
            "ok": False,
            "error": (
                "Unauthorized or unverified media is blocked. "
                "rights_status must be authorized, licensed, or user_owned."
            ),
        }

    cleaned_rights_source = (rights_source or "").strip()
    if len(cleaned_rights_source) < 5:
        return {
            "ok": False,
            "error": "Provide usage-rights evidence (rights_source) before saving media.",
        }

    if not exact_product_confirmed:
        return {
            "ok": False,
            "error": "Confirm that this photograph depicts the exact product being onboarded.",
        }

    if request_cutout and not allow_modification:
        return {
            "ok": False,
            "error": "Background cutout requires explicit modification permission (allow_modification=True).",
        }

    stored_url = ""
    cloudinary_public_id = ""
    width: int | None = None
    height: int | None = None
    detected_mime = (content_type or "").strip().lower()

    if file_bytes is not None:
        if len(file_bytes) == 0:
            return {"ok": False, "error": "Uploaded image file is empty."}
        if len(file_bytes) > MAX_MEDIA_UPLOAD_BYTES:
            return {"ok": False, "error": "Image file exceeds the 10 MB limit."}
        if filename:
            ext = Path(filename).suffix.lower()
            if ext and ext not in ALLOWED_IMAGE_EXTENSIONS:
                return {"ok": False, "error": "Only JPG, PNG, and WebP images are permitted."}

        magic_mime, w, h = _detect_image_format_and_size(file_bytes)
        if not magic_mime or magic_mime not in ALLOWED_IMAGE_CONTENT_TYPES:
            return {"ok": False, "error": "Invalid or unsupported image file signature (JPG/PNG/WebP only)."}
        if detected_mime and detected_mime not in ALLOWED_IMAGE_CONTENT_TYPES:
            return {"ok": False, "error": f"Unsupported image content type: {detected_mime}."}
        detected_mime = magic_mime
        width, height = w, h

        if width is not None and height is not None and (width < MIN_MEDIA_WIDTH or height < MIN_MEDIA_HEIGHT):
            return {
                "ok": False,
                "error": (
                    f"Image resolution {width}x{height} is below the "
                    f"{MIN_MEDIA_WIDTH}x{MIN_MEDIA_HEIGHT}px minimum for promotional graphics and Reels."
                ),
            }

        # Upload via existing Cloudinary adapter when configured (or injected uploader in tests)
        upload_fn = uploader or upload_media_asset
        if uploader is not None or get_cloudinary_config_status().get("configured"):
            suffix = ".png" if magic_mime == "image/png" else ".webp" if magic_mime == "image/webp" else ".jpg"
            tmp_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                    tmp.write(file_bytes)
                    tmp_path = Path(tmp.name)
                uploaded = upload_fn(
                    tmp_path,
                    resource_type="image",
                    folder=f"affiliatepilot/{workspace.slug}/intake_v4",
                )
                stored_url = str(uploaded.get("secure_url") or "")
                cloudinary_public_id = str(uploaded.get("public_id") or "")
            except Exception as exc:
                return {"ok": False, "error": f"Cloudinary upload failed: {sanitize_error_message(str(exc), 180)}"}
            finally:
                if tmp_path and tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except Exception:
                        pass
        else:
            if not (image_url or "").strip():
                return {
                    "ok": False,
                    "error": "Cloudinary is not configured in this environment. Configure Cloudinary or provide an authorized HTTPS image URL.",
                }

    if not stored_url:
        try:
            safe_img_url = _enforce_https_safe_url(image_url, resolve_dns=False)
        except ValueError as exc:
            return {"ok": False, "error": f"Invalid image URL: {exc}"}
        if is_blocked_amazon_media_url(safe_img_url):
            return {
                "ok": False,
                "error": "Restricted Amazon-hosted image URLs are blocked. Upload an authorized photo via Cloudinary or provide a licensed URL.",
            }
        stored_url = safe_img_url

    with transaction.atomic():
        ProductMedia.objects.filter(product=product, is_primary=True).update(is_primary=False)
        media_item = ProductMedia.objects.create(
            product=product,
            image_url=stored_url[:1000],
            rights_status=rs_norm,
            rights_source=cleaned_rights_source[:240],
            allow_modification=bool(allow_modification),
            is_primary=True,
        )
        asset = MediaAsset.objects.create(
            workspace=workspace,
            product=product,
            asset_type=MediaAsset.AssetType.IMAGE,
            storage_url=stored_url[:1000],
            cloudinary_public_id=cloudinary_public_id[:240],
            width=width,
            height=height,
            codec_info={
                "source": "intake_v4",
                "mime": detected_mime or "unknown",
                "allow_modification": bool(allow_modification),
                "exact_product_confirmed": True,
            },
        )
        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action=_ACTION_MEDIA_UPLOADED,
            resource_type="Product",
            resource_id=str(product.id),
            summary=(
                f"Attached authorized media ({rs_norm}, cutout={'allowed' if allow_modification else 'blocked'}) "
                f"for '{product.title[:60]}'."
            ),
            metadata={
                "media_id": str(media_item.id),
                "asset_id": str(asset.id),
                "rights_status": rs_norm,
                "rights_source": cleaned_rights_source[:240],
                "allow_modification": bool(allow_modification),
                "exact_product_confirmed": True,
                "cloudinary_public_id": cloudinary_public_id,
                "width": width,
                "height": height,
            },
        )

    return {
        "ok": True,
        "product_id": str(product.id),
        "media_id": str(media_item.id),
        "asset_id": str(asset.id),
        "image_url": stored_url,
        "rights_status": rs_norm,
        "rights_source": cleaned_rights_source,
        "allow_modification": bool(allow_modification),
        "cutout_enabled": bool(allow_modification),
        "width": width,
        "height": height,
        "cloudinary_public_id": cloudinary_public_id,
    }


# ---------------------------------------------------------------------------
# Product Approval / Rejection (Owner/Admin Only, Never Auto-Publishes)
# ---------------------------------------------------------------------------
def approve_product_for_content_v4(
    workspace,
    product,
    *,
    actor=None,
    confirm: bool = False,
    note: str = "",
) -> dict[str, Any]:
    """Explicitly approve a verified product for content preparation (never auto-publishes)."""
    if product.workspace_id != workspace.id:
        return {"ok": False, "error": "Product does not belong to this workspace."}
    if not confirm:
        return {
            "ok": False,
            "error": "Explicit confirmation is required before approving a product (confirm=true).",
        }

    state = _load_intake_v4_state(workspace)
    pid = str(product.id)
    meta = state["meta_by_product"].get(pid, {})
    media_check = verify_media_identity_and_quality(product)
    verification = verify_product_completeness_v4(
        product,
        metadata=meta,
        media_check=media_check,
        exact_media_confirmed=pid in state["media_verified_ids"],
    )
    if not verification["verified"]:
        return {
            "ok": False,
            "error": "Cannot approve product while required verification or authorized media items are missing.",
            "missing_fields": verification["missing_fields"],
        }

    product.status = Product.Status.APPROVED
    product.verified_at = timezone.now()
    product.save(update_fields=["status", "verified_at", "updated_at"])

    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action=_ACTION_APPROVED,
        resource_type="Product",
        resource_id=pid,
        summary=f"Approved '{product.title[:60]}' for bilingual content preparation.",
        metadata={"note": (note or "")[:240], "actor_label": getattr(actor, "email", "owner")},
    )
    return {
        "ok": True,
        "product_id": pid,
        "status": product.status,
        "verified_at": product.verified_at.isoformat(),
        "next_action": "Ready for Content — trigger Tamil/English content & Reel preparation.",
    }


def reject_product_v4(
    workspace,
    product,
    *,
    reason: str = "",
    actor=None,
) -> dict[str, Any]:
    """Reject a product during onboarding without deleting audit records."""
    if product.workspace_id != workspace.id:
        return {"ok": False, "error": "Product does not belong to this workspace."}
    cleaned_reason = (reason or "Rejected during Smart Affiliate Link Intake V4 review.").strip()[:300]
    product.status = Product.Status.PAUSED
    product.save(update_fields=["status", "updated_at"])

    AuditLog.objects.create(
        workspace=workspace,
        actor=actor,
        action=_ACTION_REJECTED,
        resource_type="Product",
        resource_id=str(product.id),
        summary=f"Rejected '{product.title[:60]}': {cleaned_reason}",
        metadata={"reason": cleaned_reason},
    )
    return {"ok": True, "product_id": str(product.id), "reason": cleaned_reason}


# ---------------------------------------------------------------------------
# Automatic Bilingual Content Preparation V4 (Reuses Cinematic V2/Motion V3/BG)
# ---------------------------------------------------------------------------
def _build_bilingual_draft_payload(product, brand: str, model: str, tracked_url: str, language: str) -> dict[str, Any]:
    specs = (product.description or "").strip()
    feature_lines = [s.strip(" •-") for s in re.split(r"[\n;•]+", specs) if len(s.strip()) >= 6][:4]
    title = product.title.strip()
    merchant = (product.merchant or "merchant").strip()

    if language == ContentDraft.Language.TA:
        caption = (
            f"{title}\n"
            f"சரிபார்க்கப்பட்ட தயாரிப்பு தகவல்: {specs[:200] if specs else merchant}\n\n"
            f"சமீபத்திய விலை மற்றும் சலுகையை எங்கள் இணைப்பில் பார்க்கவும்: {tracked_url}\n\n"
            f"{AFFILIATE_DISCLOSURE_TA}"
        )
        return {
            "recommendation": f"{title} — சரிபார்க்கப்பட்ட இணைப்புடன் கூடிய பரிந்துரை.",
            "short_caption": caption,
            "features_summary": feature_lines,
            "call_to_action": f"இணைப்பைப் பார்க்கவும்: {tracked_url}",
            "hashtags": ["#AffiliateIndia", "#TamilTech", "#ProductPicks"],
            "reel_narration": "",  # Music-only Reel safeguard
            "affiliate_disclosure": AFFILIATE_DISCLOSURE_TA,
        }

    caption = (
        f"{title}\n"
        f"Verified details: {specs[:220] if specs else merchant}\n\n"
        f"Check latest price & availability via our link: {tracked_url}\n\n"
        f"{AFFILIATE_DISCLOSURE_EN}"
    )
    return {
        "recommendation": f"{title}" + (f" by {brand}" if brand else "") + (f" ({model})" if model else ""),
        "short_caption": caption,
        "features_summary": feature_lines,
        "call_to_action": f"Shop via tracked link: {tracked_url}",
        "hashtags": ["#AffiliateFinds", "#IndiaShopping", "#VerifiedProduct"],
        "reel_narration": "",  # Music-only Reel safeguard
        "affiliate_disclosure": AFFILIATE_DISCLOSURE_EN,
    }


def prepare_verified_product_content_v4(
    workspace,
    product,
    *,
    actor=None,
    send_telegram_preview: bool = True,
) -> dict[str, Any]:
    """Prepare Tamil & English drafts + image & music-only Reel render jobs (awaiting_review only)."""
    if product.workspace_id != workspace.id:
        return {"ok": False, "error": "Product does not belong to this workspace."}

    if product.status != Product.Status.APPROVED:
        return {"ok": False, "error": "Product must be explicitly approved before content preparation."}

    state = _load_intake_v4_state(workspace)
    pid = str(product.id)
    meta = state["meta_by_product"].get(pid, {})
    media_check = verify_media_identity_and_quality(product)
    verification = verify_product_completeness_v4(
        product,
        metadata=meta,
        media_check=media_check,
        exact_media_confirmed=pid in state["media_verified_ids"],
    )
    if not verification["verified"]:
        return {
            "ok": False,
            "error": "Content preparation blocked: verification or authorized media requirements are incomplete.",
            "missing_fields": verification["missing_fields"],
        }

    # Check daily quotas: 6 promotional images / 2 music-only Reels
    img_ok, img_used, img_cap = check_daily_quota(workspace, "image")
    reel_ok, reel_used, reel_cap = check_daily_quota(workspace, "reel")
    if not img_ok and not reel_ok:
        return {
            "ok": False,
            "error": f"Daily quotas reached (Images {img_used}/{img_cap}, Reels {reel_used}/{reel_cap}).",
            "quota_reached": True,
        }

    # Duplicate job safeguard
    img_dedupe = f"intake_v4_img:{workspace.id}:{pid}"
    reel_dedupe = f"intake_v4_reel:{workspace.id}:{pid}"
    dup_img = find_duplicate_active_render_job(workspace, AutomationJob.JobType.RENDER_IMAGE, img_dedupe)
    dup_reel = find_duplicate_active_render_job(workspace, AutomationJob.JobType.RENDER_VIDEO, reel_dedupe)
    if dup_img or dup_reel:
        return {
            "ok": False,
            "error": "Active render job already exists for this product. Duplicate job prevented.",
            "duplicate_job": True,
        }

    # Ensure tracked storefront shortlink without fabricating affiliate tags
    link_obj = AffiliateLink.objects.filter(workspace=workspace, product=product, is_active=True).first()
    if not link_obj:
        link_obj, _ = ensure_trackable_affiliate_link(
            workspace,
            product,
            source_url_override=product.affiliate_url,
            partner_tag_override=None,
        )
    storefront_base = (getattr(settings, "APP_URL", "") or "").rstrip("/")
    tracked_url = (
        f"{storefront_base}/api/v1/commerce/r/{link_obj.short_code}/"
        if (link_obj and storefront_base)
        else (product.affiliate_url)
    )

    # Reuse existing Unified Graphic-to-Video, Motion V3 & Dynamic Background Engine
    has_specs = len((product.description or "").strip()) >= 12
    from apps.media_pipeline.templates_library import select_graphic_video_template_for_product

    graphic_template = select_graphic_video_template_for_product(category=product.category, has_specs=has_specs)
    template = {"id": graphic_template["cinematic_template_id"]}
    motion = select_motion_style(category=product.category, seed=pid)
    background = select_background_preset(category=product.category, seed=pid)
    allow_cutout = bool(media_check.get("allow_modification"))

    today_key = timezone.now().strftime("%Y-%m-%d")
    draft_ids: list[str] = []
    job_ids: list[str] = []

    with transaction.atomic():
        for lang in (ContentDraft.Language.EN, ContentDraft.Language.TA):
            payload = _build_bilingual_draft_payload(
                product,
                brand=verification.get("brand", ""),
                model=verification.get("model", ""),
                tracked_url=tracked_url,
                language=lang,
            )
            draft = ContentDraft.objects.create(
                workspace=workspace,
                product=product,
                language=lang,
                recommendation=payload["recommendation"],
                short_caption=payload["short_caption"],
                features_summary=payload["features_summary"],
                call_to_action=payload["call_to_action"],
                hashtags=payload["hashtags"],
                reel_narration="",
                affiliate_disclosure=payload["affiliate_disclosure"],
                model_used="intake_v4_template",
                approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
            )
            draft_ids.append(str(draft.id))

        if img_ok:
            img_job, _ = enqueue_job(
                workspace,
                AutomationJob.JobType.RENDER_IMAGE,
                idempotency_key=f"intake_v4:img:{workspace.id}:{pid}:{today_key}",
                payload={
                    "dedupe_key": img_dedupe,
                    "product_id": pid,
                    "draft_id": draft_ids[0],
                    "tracked_url": tracked_url,
                    "background_preset_id": background["id"],
                    "allow_cutout": allow_cutout,
                    "requires_human_approval": True,
                    "auto_approve": False,
                },
            )
            job_ids.append(str(img_job.id))

        if reel_ok:
            reel_job, _ = enqueue_job(
                workspace,
                AutomationJob.JobType.RENDER_VIDEO,
                idempotency_key=f"intake_v4:reel:{workspace.id}:{pid}:{today_key}",
                payload={
                    "dedupe_key": reel_dedupe,
                    "product_id": pid,
                    "draft_id": draft_ids[1],
                    "tracked_url": tracked_url,
                    "music_only": True,
                    "preset_key": graphic_template["id"],
                    "graphic_template_id": graphic_template["id"],
                    "template_id": template["id"],
                    "cinematic_template_id": template["id"],
                    "motion_style_id": motion["id"],
                    "background_preset_id": background["id"],
                    "allow_cutout": allow_cutout,
                    "requires_human_approval": True,
                    "auto_approve": False,
                },
            )
            job_ids.append(str(reel_job.id))

        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action=_ACTION_CONTENT_PREPARED,
            resource_type="Product",
            resource_id=pid,
            summary=(
                f"Prepared Tamil & English drafts (awaiting_review) and {len(job_ids)} render job(s) "
                f"for '{product.title[:60]}'."
            ),
            metadata={
                "draft_ids": draft_ids,
                "job_ids": job_ids,
                "template_id": template["id"],
                "motion_style_id": motion["id"],
                "background_preset_id": background["id"],
                "allow_cutout": allow_cutout,
                "music_only": True,
                "auto_approved": False,
            },
        )

    delivered = False
    if send_telegram_preview:
        short_id = pid[:8]
        preview = (
            f"Content Ready for Human Approval\n"
            f"Product: {product.title[:100]}\n"
            f"ID: {short_id}\n"
            f"Drafts: English & Tamil (awaiting_review)\n"
            f"Template: {template['id']} | Motion: {motion['id']} | BG: {background['id']}\n"
            f"Music-only Reel: Yes | Cutout: {'Enabled' if allow_cutout else 'Blocked (original preserved)'}\n"
            f"Tracked Link: {tracked_url}\n\n"
            f"Publishing is NEVER auto-approved. Review in dashboard before scheduling."
        )
        try:
            delivered = send_workspace_telegram_message(workspace, preview)
        except Exception:
            delivered = False

    return {
        "ok": True,
        "product_id": pid,
        "draft_ids": draft_ids,
        "job_ids": job_ids,
        "approval_status": ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        "auto_approved": False,
        "tracked_url": tracked_url,
        "music_only": True,
        "allow_cutout": allow_cutout,
        "creative": {
            "cinematic_template_id": template["id"],
            "motion_style_id": motion["id"],
            "background_preset_id": background["id"],
        },
        "telegram_preview_sent": delivered,
    }


# ---------------------------------------------------------------------------
# 10-Stage Onboarding Pipeline Builder
# ---------------------------------------------------------------------------
def get_onboarding_stage_v4(
    product,
    *,
    metadata: dict[str, Any] | None = None,
    media_check: dict[str, Any] | None = None,
    exact_media_confirmed: bool = False,
    has_active_render_job: bool = False,
    has_awaiting_draft: bool = False,
    has_scheduled_post: bool = False,
    has_published_post: bool = False,
    is_approved: bool = False,
    is_discovered_only: bool = False,
) -> dict[str, Any]:
    """Compute exact 10-stage onboarding position, missing requirements & next action."""
    if has_published_post:
        stage_key = "published"
        missing: list[str] = []
        next_action = "Published — monitor real clicks and engagement."
    elif has_scheduled_post:
        stage_key = "scheduled"
        missing = []
        next_action = "Scheduled — waiting for safe publishing slot."
    elif has_active_render_job:
        stage_key = "rendering"
        missing = []
        next_action = "Rendering promotional image / music-only Reel."
    elif has_awaiting_draft:
        stage_key = "awaiting_content_approval"
        missing = ["Human approval of Tamil/English captions & media"]
        next_action = "Review and approve generated content before scheduling."
    else:
        verification = verify_product_completeness_v4(
            product,
            metadata=metadata,
            media_check=media_check,
            exact_media_confirmed=exact_media_confirmed,
        )
        checks = verification["checks"]
        missing = list(verification["missing_fields"])

        if is_discovered_only and not checks["affiliate_url"]:
            stage_key = "discovered"
            next_action = "Assign a product-specific HTTPS affiliate URL."
        elif not checks["affiliate_url"]:
            stage_key = "affiliate_link_required"
            next_action = "Submit product-specific HTTPS affiliate URL."
        elif not verification["metadata_verified"]:
            stage_key = "verification_required"
            next_action = "Provide missing product verification info (brand, model, specs)."
        elif not checks["authorized_media"]:
            stage_key = "media_required"
            next_action = "Upload authorized product photo with usage-rights evidence."
        elif not (is_approved or getattr(product, "status", "") == Product.Status.APPROVED):
            stage_key = "product_approval_required"
            next_action = "Owner/Admin explicit approval required before content generation."
            missing = ["Explicit owner/admin product approval"]
        else:
            stage_key = "ready_for_content"
            next_action = "Prepare Tamil & English captions + image & music-only Reel."
            missing = []

    info = ONBOARDING_STAGE_MAP_V4[stage_key]
    return {
        "stage": stage_key,
        "stage_label": info["label"],
        "stage_index": info["index"],
        "missing_requirements": missing,
        "next_action": next_action,
    }


def build_onboarding_pipeline_v4(workspace, *, stage_filter: str = "") -> dict[str, Any]:
    """Assemble full 10-stage onboarding pipeline for a workspace."""
    state = _load_intake_v4_state(workspace)
    products = list(
        Product.objects.filter(workspace=workspace)
        .select_related("network")
        .prefetch_related("media_items")
        .order_by("-updated_at", "-created_at")
    )

    published_ids = {
        str(pid)
        for pid in PublishedPost.objects.filter(workspace=workspace, is_dry_run=False).values_list(
            "product_id", flat=True
        )
        if pid
    }
    scheduled_ids = {
        str(pid)
        for pid in ScheduledPost.objects.filter(
            workspace=workspace,
            status__in=[
                ScheduledPost.Status.PLANNED,
                ScheduledPost.Status.PREPARING,
                ScheduledPost.Status.READY,
                ScheduledPost.Status.PUBLISHING,
            ],
        ).values_list("product_id", flat=True)
        if pid
    }
    awaiting_draft_ids = {
        str(pid)
        for pid in ContentDraft.objects.filter(
            workspace=workspace,
            approval_status=ContentDraft.ApprovalStatus.AWAITING_REVIEW,
        ).values_list("product_id", flat=True)
        if pid
    }
    active_render_ids: set[str] = set()
    for job in AutomationJob.objects.filter(
        workspace=workspace,
        job_type__in=[AutomationJob.JobType.RENDER_IMAGE, AutomationJob.JobType.RENDER_VIDEO],
        status__in=[AutomationJob.Status.QUEUED, AutomationJob.Status.RUNNING],
    ):
        pid_val = (job.payload or {}).get("product_id")
        if pid_val:
            active_render_ids.add(str(pid_val))

    stage_counts: dict[str, int] = {s["key"]: 0 for s in ONBOARDING_STAGES_V4}
    items: list[dict[str, Any]] = []

    for p in products:
        pid = str(p.id)
        if pid in state["rejected_by_product"]:
            continue
        meta = state["meta_by_product"].get(pid, {})
        media_check = verify_media_identity_and_quality(p)
        exact_media_ok = pid in state["media_verified_ids"]
        is_approved = pid in state["approved_by_product"] or p.status == Product.Status.APPROVED
        intake_info = state["link_intake_map"].get(pid, {})

        stage_info = get_onboarding_stage_v4(
            p,
            metadata=meta,
            media_check=media_check,
            exact_media_confirmed=exact_media_ok,
            has_active_render_job=pid in active_render_ids,
            has_awaiting_draft=pid in awaiting_draft_ids,
            has_scheduled_post=pid in scheduled_ids,
            has_published_post=pid in published_ids,
            is_approved=is_approved,
        )
        stage_counts[stage_info["stage"]] += 1

        if stage_filter and stage_filter != "all" and stage_info["stage"] != stage_filter:
            continue

        items.append(
            {
                "id": pid,
                "short_id": pid[:8],
                "title": p.title,
                "merchant": p.merchant,
                "category": p.category,
                "status": p.status,
                "asin": (p.external_sku or "").strip().upper() or extract_asin_from_product(p),
                "source_url": p.source_url,
                "affiliate_url": p.affiliate_url,
                "resolved_url": intake_info.get("resolved_url") or "",
                "tracking_params_present": intake_info.get("tracking_params_present", []),
                "image_url": media_check.get("image_url"),
                "rights_status": media_check.get("rights_status"),
                "rights_source": media_check.get("rights_source"),
                "allow_modification": bool(media_check.get("allow_modification")),
                "exact_media_confirmed": exact_media_ok,
                "brand": meta.get("brand", ""),
                "model": meta.get("model", ""),
                "stage": stage_info["stage"],
                "stage_label": stage_info["stage_label"],
                "stage_index": stage_info["stage_index"],
                "missing_requirements": stage_info["missing_requirements"],
                "next_action": stage_info["next_action"],
                "can_approve_product": stage_info["stage"] == "product_approval_required",
                "can_prepare_content": stage_info["stage"] == "ready_for_content",
                "can_upload_media": stage_info["stage"] in (
                    "media_required",
                    "verification_required",
                    "product_approval_required",
                    "ready_for_content",
                ),
                "can_reject": stage_info["stage"] not in ("published",),
                "updated_at": p.updated_at.isoformat() if p.updated_at else None,
            }
        )

    img_ok, img_used, img_cap = check_daily_quota(workspace, "image")
    reel_ok, reel_used, reel_cap = check_daily_quota(workspace, "reel")

    return {
        "workspace_id": str(workspace.id),
        "version": "intake_v4",
        "stages": [
            {**s, "count": stage_counts[s["key"]]}
            for s in ONBOARDING_STAGES_V4
        ],
        "stage_counts": stage_counts,
        "total_items": sum(stage_counts.values()),
        "items": items,
        "quotas": {
            "images": {"used": img_used, "limit": img_cap, "available": img_ok},
            "reels": {"used": reel_used, "limit": reel_cap, "available": reel_ok},
        },
        "cloudinary_configured": bool(get_cloudinary_config_status().get("configured")),
        "safeguards": {
            "https_only": True,
            "per_hop_ssrf_validation": True,
            "preserves_tracking_params": True,
            "zero_fabricated_tags": True,
            "amazon_scraping_blocked": True,
            "media_rights_required": True,
            "cutout_requires_modification_permission": True,
            "music_only_reels": True,
            "no_auto_publish_approval": True,
        },
    }


# ---------------------------------------------------------------------------
# Authenticated Telegram V4 Command & Reply Handler
# ---------------------------------------------------------------------------
def _resolve_authorized_telegram_workspace(chat_id: str):
    cleaned = (chat_id or "").strip()
    if not cleaned:
        return None
    for ch in NotificationChannel.objects.filter(
        channel_type=NotificationChannel.ChannelType.TELEGRAM,
        is_enabled=True,
    ).select_related("workspace"):
        dest = (ch.destination_id or "").strip()
        if dest and hmac.compare_digest(dest, cleaned):
            return ch.workspace
    return None


def _resolve_telegram_actor_role(workspace, actor_user=None) -> str | None:
    """Enforce active workspace membership and return role, or None if unauthorized."""
    if actor_user is not None:
        member = WorkspaceMember.objects.filter(
            workspace=workspace, user=actor_user, is_active=True
        ).first()
        return member.role if member else None
    # When invoked solely by verified Telegram chat_id (secret header checked at webhook),
    # default to the workspace's active owner membership ONLY if one exists.
    owner_member = (
        WorkspaceMember.objects.filter(
            workspace=workspace,
            role=WorkspaceMember.Role.OWNER,
            is_active=True,
        )
        .select_related("user")
        .first()
    )
    return owner_member.role if owner_member else None


def _has_min_role(role: str | None, min_role: str) -> bool:
    if not role:
        return False
    return ROLE_RANK.get(role, 0) >= ROLE_RANK.get(min_role, 99)


def _find_product_by_prefix(workspace, prefix: str) -> Product | None:
    ref = (prefix or "").strip().lower()
    if not _UUID_PREFIX_RE.match(ref):
        return None
    for p in Product.objects.filter(workspace=workspace):
        if str(p.id).lower().startswith(ref):
            return p
    return None


def _format_telegram_link_failure_reply(res: dict[str, Any]) -> str:
    stage_label = res.get("stage_label") or FAILURE_STAGE_LABELS.get(
        str(res.get("failure_stage") or ""), "Link Resolution"
    )
    res_status = str(res.get("resolution_status") or "failed")
    reason = str(res.get("error") or "Invalid affiliate link.")
    merchant_label = str(res.get("merchant_label") or "").strip()
    is_non_amazon = bool(merchant_label and "amazon" not in merchant_label.lower())
    if is_non_amazon:
        action = f"Submit a valid public HTTPS {merchant_label} product URL supported by an approved Cuelinks campaign."
    else:
        action = "Submit a working HTTPS Amazon link (link.amazon / amzn.to / amazon.in) resolving to a valid 10-character product ASIN."
    return (
        f"Link rejected [Stage: {stage_label}]\n"
        f"Status: {res_status}\n"
        f"Reason: {reason}\n"
        f"Action: {action}"
    )


def _format_telegram_v6_skip_reply(
    res: dict[str, Any],
    v6: dict[str, Any],
    *,
    is_reply: bool = False,
) -> str:
    stage_label = v6.get("stage_label") or FAILURE_STAGE_LABELS.get(
        str(v6.get("failure_stage") or ""), "Verification"
    )
    asin_txt = f" | ASIN: {res['asin']}" if res.get("asin") else ""
    header = (
        f"Saved affiliate link for '{res['title'][:60]}' ({res['short_id']}){asin_txt}."
        if is_reply
        else f"{'Created' if res.get('created_draft') else 'Updated'} '{res['title'][:60]}' ({res['short_id']}){asin_txt}."
    )
    next_action = f"\nAction: {v6['next_action']}" if v6.get("next_action") else ""
    return f"{header}\nAutopilot V6 Skipped [Stage: {stage_label}]: {v6.get('reason')}{next_action}"


_CUELINKS_TRACKING_HOSTS = (
    "clnk.in",
    "links.cuelinks.com",
    "go.cuelinks.com",
    "track.cuelinks.com",
    "cuelinks.com",
)


def _is_amazon_host_url(raw_url: str) -> bool:
    norm = normalize_submitted_url(raw_url)
    host = (urlparse(norm).hostname or "").lower()
    return any(
        host == d or host.endswith(f".{d}")
        for d in ("amazon.in", "amazon.com", "amzn.to", "amzn.in", "a.co", "link.amazon.com", "link.amazon")
    )


def _is_cuelinks_tracking_url(raw_url: str) -> bool:
    norm = normalize_submitted_url(raw_url)
    host = (urlparse(norm).hostname or "").lower().removeprefix("www.")
    if not host:
        return False
    return any(host == d or host.endswith(f".{d}") for d in _CUELINKS_TRACKING_HOSTS)


def _detect_url_merchant(raw_url: str) -> dict[str, Any]:
    norm = normalize_submitted_url(raw_url)
    parsed = urlparse(norm)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if not host:
        return {"route": "invalid", "domain": "", "merchant_label": "Unknown"}
    if _is_amazon_host_url(norm):
        return {"route": "amazon", "domain": host, "merchant_label": "Amazon"}
    if _is_cuelinks_tracking_url(norm):
        return {"route": "cuelinks_existing", "domain": host, "merchant_label": "Cuelinks"}
    if host == "agarolifestyle.com" or host.endswith(".agarolifestyle.com"):
        return {"route": "cuelinks_merchant", "domain": host, "merchant_label": "AGARO"}
    label = host.split(".")[0].replace("-", " ").replace("_", " ").title() or host
    return {"route": "cuelinks_merchant", "domain": host, "merchant_label": label}


def _format_merchant_failure_reply(res: dict[str, Any], domain: str = "") -> str:
    merchant = res.get("merchant_label") or domain or "merchant"
    stage_label = FAILURE_STAGE_LABELS[FAILURE_STAGE_LINK_RESOLUTION]
    detail_status = res.get("detail_status") or "blocked"
    reason = res.get("error") or res.get("message") or "Link could not be validated."
    if detail_status == "invalid_url":
        action = f"Submit a valid public HTTPS link for {merchant} (avoid http://, private IPs, or embedded credentials)."
    elif detail_status == "campaign_approval_required":
        action = f"Apply for/approve the {merchant} campaign in your Cuelinks dashboard and retry."
    elif detail_status == "deeplink_not_supported":
        action = f"Use an approved campaign homepage link or another merchant that supports Cuelinks deep linking."
    elif detail_status == "no_eligible_campaign":
        action = f"Confirm '{domain or merchant}' has an active campaign in Cuelinks, or add the product manually."
    elif detail_status == "channel_unverified":
        action = "Verify/approve your publisher channel in the Cuelinks dashboard and retry."
    elif detail_status == "malformed_response":
        action = "Cuelinks returned an unexpected response format; retry later or inspect server diagnostics."
    elif detail_status == "conversion_unchanged_url":
        action = f"Verify '{domain or merchant}' supports deep linking on your approved Cuelinks channel."
    elif detail_status == "rate_limit_exceeded":
        action = "Wait for the Cuelinks rate limit window to reset and retry."
    elif detail_status in ("missing_api_key", "invalid_credentials", "insufficient_permissions"):
        action = "Check CUELINKS_API_KEY and required scopes on the Django server."
    else:
        action = f"Check the {merchant} HTTPS URL and retry."
    diag = res.get("diagnostics") if isinstance(res.get("diagnostics"), dict) else {}
    diag_parts = []
    if diag.get("http_status") is not None:
        diag_parts.append(f"HTTP {diag['http_status']}")
    if diag.get("campaigns_checked") is not None:
        diag_parts.append(f"checked {diag['campaigns_checked']} campaign(s)")
    if diag.get("pages_checked"):
        diag_parts.append(f"{diag['pages_checked']} page(s)")
    if diag.get("matching_names"):
        diag_parts.append(f"matches: {', '.join(str(n) for n in diag['matching_names'][:3])}")
    diag_line = f"\nDiagnostics: {'; '.join(diag_parts)}" if diag_parts else ""
    return (
        f"Link rejected [Stage: {stage_label}]\n"
        f"Merchant: {merchant}\n"
        f"Status: {detail_status}\n"
        f"Reason: {reason}{diag_line}\n"
        f"Action: {action}"
    )


def _format_merchant_stage_report(stages: dict[str, dict[str, Any]]) -> str:
    ordered = (
        ("merchant_detection", "Merchant detection"),
        ("campaign_matching", "Campaign matching"),
        ("affiliate_conversion", "Affiliate URL conversion"),
        ("product_metadata", "Product metadata retrieval"),
        ("authorized_image", "Authorized image retrieval"),
        ("catalog_update", "Catalog update"),
        ("autopilot_processing", "Autopilot processing"),
    )
    lines: list[str] = []
    for key, label in ordered:
        st = stages.get(key) or {}
        status_txt = str(st.get("status") or "skipped")
        detail_txt = str(st.get("detail") or "").strip()
        suffix = f" — {detail_txt}" if detail_txt else ""
        lines.append(f"- {label}: {status_txt}{suffix}")
    return "\n".join(lines)


def intake_merchant_via_cuelinks_v4(
    workspace: Workspace,
    raw_url: str,
    *,
    title: str = "",
    product_id: str = "",
    actor: User | None = None,
    source: str = "telegram_bare_url",
    resolve_dns: bool = True,
    http_get=None,
    feed_items: list[dict[str, Any]] | None = None,
    allow_structured_metadata: bool = True,
    run_autopilot: bool = True,
    notify_telegram: bool = False,
) -> dict[str, Any]:
    """Route non-Amazon merchants (and existing Cuelinks links) through Cuelinks API v3 + enrichment.

    Guarantees:
    - Preserves HTTPS and SSRF validation strictly.
    - Existing Cuelinks tracking URLs are preserved without double monetization.
    - Eligible merchant URLs resolve a verified channel, verify campaign approval & deep-link
      support, convert via POST /links/convert, and NEVER treat an unchanged merchant URL as monetized.
    - Runs the separate permission-respecting merchant enrichment pipeline without fabricating
      titles, prices, specs, or assuming public webpage images are licensed for reuse.
    - Supports in-place recovery of an existing product via ``product_id`` (no duplicates).
    - Reports every individual pipeline stage cleanly without requesting Amazon credentials.
    """
    from apps.automation.free_tier import check_connector_operation_free_mode
    from .connectors.cuelinks import CuelinksApiClient, CuelinksConfig
    from .connectors.registry import get_connector
    from .merchant_enrichment import enrich_merchant_product
    from .models import ProductPriceHistory

    stages: dict[str, dict[str, Any]] = {
        "merchant_detection": {"status": "pending", "detail": ""},
        "campaign_matching": {"status": "pending", "detail": ""},
        "affiliate_conversion": {"status": "pending", "detail": ""},
        "product_metadata": {"status": "pending", "detail": ""},
        "authorized_image": {"status": "pending", "detail": ""},
        "catalog_update": {"status": "pending", "detail": ""},
        "autopilot_processing": {"status": "pending", "detail": ""},
    }

    normalized_url = normalize_submitted_url(raw_url)
    merchant_info = _detect_url_merchant(normalized_url)
    detected_domain = merchant_info["domain"]
    detected_label = merchant_info["merchant_label"]

    try:
        safe_url = _enforce_https_safe_url(normalized_url, resolve_dns=resolve_dns)
    except ValueError as exc:
        stages["merchant_detection"] = {"status": "blocked", "detail": str(exc)}
        err_payload = {
            "ok": False,
            "detail_status": "invalid_url",
            "status": "blocked",
            "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
            "domain": detected_domain,
            "merchant_label": detected_label,
            "stages": stages,
            "error": str(exc),
        }
        err_payload["reply"] = (
            f"{_format_merchant_failure_reply(err_payload, detected_domain)}\n\n"
            f"Stages:\n{_format_merchant_stage_report(stages)}"
        )
        return err_payload

    merchant_info = _detect_url_merchant(safe_url)
    domain = merchant_info["domain"]
    merchant_label = merchant_info["merchant_label"]
    is_existing_cuelinks = merchant_info["route"] == "cuelinks_existing"
    stages["merchant_detection"] = {
        "status": "ok",
        "detail": (
            f"Existing Cuelinks tracking link ({domain})"
            if is_existing_cuelinks
            else f"{merchant_label} ({domain}) routed to Cuelinks"
        ),
    }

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
        },
    )
    aff_account = (
        AffiliateAccount.objects.filter(workspace=workspace, network=cuelinks_net)
        .order_by("-last_verified_at", "-created_at")
        .first()
    )

    double_monetization_prevented = False
    campaign: dict[str, Any] = {}
    access_status = ""
    deeplink_supported: bool | None = None
    resolved_channel_id: str | int | None = None
    resolved_channel_name = ""
    conv_rate_remaining: int | None = None

    if is_existing_cuelinks:
        monetized_url = safe_url
        merchant_name = "Cuelinks"
        double_monetization_prevented = True
        stages["campaign_matching"] = {"status": "skipped", "detail": "Existing Cuelinks tracking link preserved"}
        stages["affiliate_conversion"] = {"status": "skipped", "detail": "No double monetization performed"}
    else:
        connector = get_connector("cuelinks")
        gate = check_connector_operation_free_mode(connector, "links_convert", workspace)
        if not gate["allowed"]:
            stages["campaign_matching"] = {"status": "blocked", "detail": str(gate["reason"])}
            err_payload = {
                "ok": False,
                "detail_status": gate["detail_status"],
                "status": gate["status"],
                "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
                "domain": domain,
                "merchant_label": merchant_label,
                "stages": stages,
                "error": gate["reason"],
            }
            err_payload["reply"] = (
                f"{_format_merchant_failure_reply(err_payload, domain)}\n\n"
                f"Stages:\n{_format_merchant_stage_report(stages)}"
            )
            return err_payload

        raw_creds = aff_account.get_credentials() if aff_account else ""
        creds_dict = json.loads(raw_creds) if raw_creds else {}
        if aff_account and aff_account.partner_tag and not creds_dict.get("tracking_tag"):
            creds_dict["tracking_tag"] = aff_account.partner_tag
        cfg = CuelinksConfig.from_credentials(creds_dict)
        if not cfg.is_configured:
            stages["campaign_matching"] = {"status": "blocked", "detail": "CUELINKS_API_KEY missing on server"}
            err_payload = {
                "ok": False,
                "detail_status": "missing_api_key",
                "status": "not_configured",
                "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
                "domain": domain,
                "merchant_label": merchant_label,
                "stages": stages,
                "error": "CUELINKS_API_KEY is missing or empty on the Django server.",
            }
            err_payload["reply"] = (
                f"{_format_merchant_failure_reply(err_payload, domain)}\n\n"
                f"Stages:\n{_format_merchant_stage_report(stages)}"
            )
            return err_payload

        client = CuelinksApiClient(cfg)

        preferred_channel = creds_dict.get("channel_id")

        def _resolve_channel() -> tuple[str | int | None, str, dict[str, Any] | None]:
            ch_res = client.resolve_verified_channel(preferred_channel_id=preferred_channel)
            if ch_res.get("ok") and ch_res.get("channel_id") not in (None, ""):
                ch_obj = ch_res.get("channel") or {}
                cid = ch_res["channel_id"]
                return cid, str(ch_obj.get("name") or cid), None
            if ch_res.get("detail_status") == "channel_unverified":
                return None, "", ch_res
            if ch_res.get("detail_status") in ("insufficient_permissions", "unsupported_api_version"):
                return (preferred_channel or None), "", None
            return None, "", None

        # Stage 2: Campaign matching & deep-link eligibility
        camp_res = client.find_matching_campaign(safe_url)
        camp_diagnostics: dict[str, Any] = (
            dict(camp_res.get("diagnostics")) if isinstance(camp_res.get("diagnostics"), dict) else {}
        )
        direct_convert_used = False
        conv_res: dict[str, Any] | None = None

        if not camp_res.get("ok"):
            if aff_account and camp_res.get("rate_limit_remaining") is not None:
                aff_account.rate_limit_remaining = camp_res["rate_limit_remaining"]
                aff_account.save(update_fields=["rate_limit_remaining", "updated_at"])
            camp_status = str(camp_res.get("detail_status") or "no_eligible_campaign")

            # Per official Cuelinks v3 docs, POST /links/convert validates campaign eligibility
            # and channel approval server-side (HTTP 422 / affiliated=false if ineligible).
            # Only attempt it when discovery strictly returned no_eligible_campaign — never to
            # bypass campaign_approval_required, deeplink_not_supported, auth, permission,
            # malformed, or rate-limit errors.
            if camp_status == "no_eligible_campaign":
                resolved_channel_id, resolved_channel_name, ch_err = _resolve_channel()
                if ch_err is not None:
                    ch_detail = ch_err.get("message") or "Configured Cuelinks channel is not verified/approved."
                    stages["campaign_matching"] = {"status": "no_eligible_campaign", "detail": camp_res.get("message") or ""}
                    stages["affiliate_conversion"] = {"status": "channel_unverified", "detail": ch_detail}
                    err_payload = {
                        "ok": False,
                        "detail_status": "channel_unverified",
                        "status": "blocked",
                        "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
                        "domain": domain,
                        "merchant_label": merchant_label,
                        "diagnostics": camp_diagnostics,
                        "stages": stages,
                        "error": ch_detail,
                    }
                    err_payload["reply"] = (
                        f"{_format_merchant_failure_reply(err_payload, domain)}\n\n"
                        f"Stages:\n{_format_merchant_stage_report(stages)}"
                    )
                    return err_payload

                direct_conv = client.convert_link(
                    safe_url,
                    subid=(aff_account.partner_tag if aff_account else cfg.tracking_tag),
                    channel_id=resolved_channel_id,
                )
                if aff_account and direct_conv.get("rate_limit_remaining") is not None:
                    aff_account.rate_limit_remaining = direct_conv["rate_limit_remaining"]
                    aff_account.save(update_fields=["rate_limit_remaining", "updated_at"])
                if direct_conv.get("ok") and direct_conv.get("affiliated") is not False:
                    direct_convert_used = True
                    conv_res = direct_conv
                    camp_diagnostics["direct_convert_fallback"] = True
                    camp_diagnostics["convert_http_status"] = direct_conv.get("http_status")
                    raw_camp = direct_conv.get("campaign")
                    campaign = raw_camp if isinstance(raw_camp, dict) else {}
                    access_status = "verified_via_convert"
                    deeplink_supported = True
                    merchant_name = str(campaign.get("name") or merchant_label or domain)[:120]
                    stages["campaign_matching"] = {
                        "status": "ok",
                        "detail": (
                            f"Campaign list missed '{domain}'; verified eligible via Cuelinks server-side "
                            f"link conversion ({merchant_name})"
                        ),
                    }
                else:
                    direct_status = str(direct_conv.get("detail_status") or "")
                    camp_diagnostics["direct_convert_attempted"] = True
                    camp_diagnostics["direct_convert_status"] = direct_status or "failed"
                    camp_diagnostics["convert_http_status"] = direct_conv.get("http_status")
                    final_status = (
                        direct_status
                        if direct_status in (
                            "channel_unverified",
                            "campaign_approval_required",
                            "deeplink_not_supported",
                            "insufficient_permissions",
                            "invalid_credentials",
                            "rate_limit_exceeded",
                        )
                        else camp_status
                    )
                    camp_detail = (
                        direct_conv.get("message")
                        if final_status != camp_status and direct_conv.get("message")
                        else (camp_res.get("message") or f"No eligible Cuelinks campaign found for '{domain}'.")
                    )
                    stages["campaign_matching"] = {"status": camp_status, "detail": camp_res.get("message") or camp_detail}
                    stages["affiliate_conversion"] = {
                        "status": direct_status or "blocked",
                        "detail": direct_conv.get("message") or "Direct conversion ineligible",
                    }
                    err_payload = {
                        "ok": False,
                        "detail_status": final_status,
                        "status": "blocked",
                        "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
                        "domain": domain,
                        "merchant_label": merchant_label,
                        "deeplink_supported": camp_res.get("deeplink_supported"),
                        "diagnostics": camp_diagnostics,
                        "stages": stages,
                        "error": camp_detail,
                    }
                    err_payload["reply"] = (
                        f"{_format_merchant_failure_reply(err_payload, domain)}\n\n"
                        f"Stages:\n{_format_merchant_stage_report(stages)}"
                    )
                    return err_payload
            else:
                camp_detail = camp_res.get("message") or f"No eligible Cuelinks campaign found for '{domain}'."
                stages["campaign_matching"] = {"status": camp_status, "detail": camp_detail}
                err_payload = {
                    "ok": False,
                    "detail_status": camp_status,
                    "status": "blocked",
                    "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
                    "domain": domain,
                    "merchant_label": merchant_label,
                    "deeplink_supported": camp_res.get("deeplink_supported"),
                    "diagnostics": camp_diagnostics,
                    "stages": stages,
                    "error": camp_detail,
                }
                err_payload["reply"] = (
                    f"{_format_merchant_failure_reply(err_payload, domain)}\n\n"
                    f"Stages:\n{_format_merchant_stage_report(stages)}"
                )
                return err_payload
        else:
            campaign = camp_res.get("campaign") or {}
            access_status = str(camp_res.get("access_status") or "open")
            deeplink_supported = camp_res.get("deeplink_supported")
            merchant_name = str(campaign.get("name") or merchant_label or domain)[:120]
            stages["campaign_matching"] = {
                "status": "ok",
                "detail": f"Matched '{merchant_name}' (access={access_status}, deeplink={deeplink_supported})",
            }

            # Stage 3a: Resolve verified channel (never passes an unverified channel_id)
            resolved_channel_id, resolved_channel_name, ch_err = _resolve_channel()
            if ch_err is not None:
                ch_detail = ch_err.get("message") or "Configured Cuelinks channel is not verified/approved."
                stages["affiliate_conversion"] = {"status": "channel_unverified", "detail": ch_detail}
                err_payload = {
                    "ok": False,
                    "detail_status": "channel_unverified",
                    "status": "blocked",
                    "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
                    "domain": domain,
                    "merchant_label": merchant_label,
                    "diagnostics": camp_diagnostics,
                    "stages": stages,
                    "error": ch_detail,
                }
                err_payload["reply"] = (
                    f"{_format_merchant_failure_reply(err_payload, domain)}\n\n"
                    f"Stages:\n{_format_merchant_stage_report(stages)}"
                )
                return err_payload

            # Stage 3b: Real Cuelinks API v3 affiliate URL conversion (rejects unchanged merchant URL)
            conv_res = client.convert_link(
                safe_url,
                subid=(aff_account.partner_tag if aff_account else cfg.tracking_tag),
                channel_id=resolved_channel_id,
            )

        if not conv_res or not conv_res.get("ok"):
            if aff_account and conv_res and conv_res.get("rate_limit_remaining") is not None:
                aff_account.rate_limit_remaining = conv_res["rate_limit_remaining"]
                aff_account.save(update_fields=["rate_limit_remaining", "updated_at"])
            conv_detail = (conv_res or {}).get("message") or f"Cuelinks link conversion failed for '{domain}'."
            stages["affiliate_conversion"] = {
                "status": (conv_res or {}).get("detail_status") or "error",
                "detail": conv_detail,
            }
            err_payload = {
                "ok": False,
                "detail_status": (conv_res or {}).get("detail_status") or "api_error",
                "status": "error",
                "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
                "domain": domain,
                "merchant_label": merchant_label,
                "channel_id": resolved_channel_id,
                "diagnostics": camp_diagnostics,
                "stages": stages,
                "error": conv_detail,
            }
            err_payload["reply"] = (
                f"{_format_merchant_failure_reply(err_payload, domain)}\n\n"
                f"Stages:\n{_format_merchant_stage_report(stages)}"
            )
            return err_payload

        monetized_url = str(conv_res["affiliate_url"])
        conv_rate_remaining = conv_res.get("rate_limit_remaining")
        ch_note = f", channel={resolved_channel_name}" if resolved_channel_name else ""
        via_note = " (direct v3 convert)" if direct_convert_used else ""
        stages["affiliate_conversion"] = {
            "status": "ok",
            "detail": f"Monetized URL generated{via_note}{ch_note}",
        }

    # Stage 4: Separate permission-respecting merchant product enrichment
    enrich_res: dict[str, Any] = {
        "ok": False,
        "sources_checked": [],
        "metadata_status": "skipped_existing_tracking_link",
        "enriched_fields": [],
        "title": "",
        "brand": "",
        "model": "",
        "sku": "",
        "specifications": "",
        "price": None,
        "currency": "INR",
        "availability": "unknown",
        "exact_match": False,
        "image_status": "missing_authorized_image",
        "authorized_image_url": "",
        "authorized_image_rights_source": "",
        "candidate_image_urls": [],
        "warnings": [],
    }
    if not is_existing_cuelinks:
        enrich_res = enrich_merchant_product(
            workspace,
            safe_url,
            merchant_label=merchant_name,
            feed_items=feed_items,
            resolve_dns=resolve_dns,
            http_get=http_get,
            allow_structured_metadata=allow_structured_metadata,
        )
        if enrich_res.get("ok"):
            fields_txt = ", ".join(enrich_res.get("enriched_fields") or []) or "metadata"
            stages["product_metadata"] = {
                "status": "ok",
                "detail": f"{enrich_res.get('metadata_status')} ({fields_txt})",
            }
        else:
            stages["product_metadata"] = {
                "status": str(enrich_res.get("metadata_status") or "pending"),
                "detail": (enrich_res.get("warnings") or ["Pending authorized merchant metadata"])[0],
            }
    else:
        stages["product_metadata"] = {
            "status": "skipped",
            "detail": "Existing tracking link has no direct merchant product URL to enrich",
        }

    # Stage 5: Authorized image retrieval (strict usage-rights gate — never assume og:image is licensed)
    auth_img_url = str(enrich_res.get("authorized_image_url") or "").strip()
    auth_img_rights = str(enrich_res.get("authorized_image_rights_source") or "").strip()
    candidate_imgs = list(enrich_res.get("candidate_image_urls") or [])
    if auth_img_url:
        stages["authorized_image"] = {
            "status": "ok",
            "detail": f"Authorized image verified ({auth_img_rights or 'authorized feed'})",
        }
    elif candidate_imgs:
        stages["authorized_image"] = {
            "status": "unverified_rights",
            "detail": f"{len(candidate_imgs)} public image candidate(s) found but NOT attached (license unverified)",
        }
    else:
        stages["authorized_image"] = {
            "status": "missing",
            "detail": "No authorized product image available; upload licensed/owned photo manually",
        }

    cleaned_title = (title or enrich_res.get("title") or "").strip()
    display_title = cleaned_title or f"Pending enrichment — {merchant_name} link"
    enriched_specs = str(enrich_res.get("specifications") or "").strip()
    enriched_price = enrich_res.get("price")
    enriched_avail = str(enrich_res.get("availability") or "unknown")
    enriched_sku = str(enrich_res.get("sku") or "").strip()

    # Stage 6: Catalog update / in-place recovery in Neon (no duplicates)
    canonical_source = normalize_url_for_dedup(safe_url)
    canonical_monetized = normalize_url_for_dedup(monetized_url)
    reprocessed_existing = False
    with transaction.atomic():
        existing = None
        if product_id:
            existing = Product.objects.filter(workspace=workspace, id=product_id).first()
            if not existing:
                stages["catalog_update"] = {"status": "error", "detail": "Specified product not found in workspace"}
                return {
                    "ok": False,
                    "detail_status": "not_found",
                    "failure_stage": "catalog_update",
                    "stages": stages,
                    "error": "Selected product was not found in this workspace.",
                    "reply": f"Product not found in workspace.\n\nStages:\n{_format_merchant_stage_report(stages)}",
                }
        if existing is None:
            existing = _find_duplicate_product(
                workspace,
                asin=None,
                canonical_url=canonical_source,
                # Only dedupe by monetized URL when the submitted URL itself is already a Cuelinks link;
                # distinct merchant product pages must never collapse just because a tracking URL is shared.
                original_url=canonical_monetized if is_existing_cuelinks else "",
                title=cleaned_title,
            )

        if existing is None:
            product = Product.objects.create(
                workspace=workspace,
                network=cuelinks_net,
                account=aff_account,
                external_sku=enriched_sku[:120],
                title=display_title[:240],
                merchant=merchant_name,
                category=infer_v2_category_slug(display_title, description=enriched_specs)
                if cleaned_title
                and infer_v2_category_slug(display_title, description=enriched_specs) in dict(Product.Category.choices)
                else Product.Category.OTHER,
                description=enriched_specs,
                current_price=enriched_price if enriched_price is not None else Decimal("0.00"),
                currency=str(enrich_res.get("currency") or "INR")[:8],
                source_url=safe_url[:600],
                affiliate_url=monetized_url[:1000],
                status=Product.Status.DRAFT,
                verified_at=None,
                availability=(
                    enriched_avail
                    if enriched_avail in dict(Product.Availability.choices)
                    else Product.Availability.UNKNOWN
                ),
                is_preview_fixture=False,
            )
            created_draft = True
        else:
            product = existing
            reprocessed_existing = True
            upd_fields = ["network", "affiliate_url", "source_url", "merchant", "updated_at"]
            product.network = cuelinks_net
            product.affiliate_url = monetized_url[:1000]
            # Keep original merchant URL separate from monetized tracking URL
            if not is_existing_cuelinks:
                product.source_url = safe_url[:600]
            product.merchant = merchant_name
            if aff_account:
                product.account = aff_account
                upd_fields.append("account")
            if enriched_sku and not (product.external_sku or "").strip():
                product.external_sku = enriched_sku[:120]
                upd_fields.append("external_sku")
            if cleaned_title and (
                not product.title
                or product.title.lower().startswith(("unverified product", "pending enrichment"))
            ):
                product.title = cleaned_title[:240]
                upd_fields.append("title")
            if enriched_specs and len(enriched_specs) > len(product.description or ""):
                product.description = enriched_specs
                upd_fields.append("description")
            if enriched_price is not None and (not product.current_price or product.current_price <= 0):
                product.current_price = enriched_price
                upd_fields.append("current_price")
            if enriched_avail in dict(Product.Availability.choices) and enriched_avail != Product.Availability.UNKNOWN:
                product.availability = enriched_avail
                upd_fields.append("availability")
            # Recover PAUSED unverified non-rejected products back to DRAFT (never auto-approve!)
            if product.status == Product.Status.PAUSED and not _is_product_human_rejected(workspace, str(product.id)):
                product.status = Product.Status.DRAFT
                upd_fields.append("status")
            product.save(update_fields=list(dict.fromkeys(upd_fields)))
            created_draft = False

        if enriched_price is not None:
            ProductPriceHistory.objects.create(
                product=product,
                price=enriched_price,
                currency=str(enrich_res.get("currency") or "INR")[:8],
                availability=product.availability,
                source=str(enrich_res.get("metadata_status") or "merchant_metadata")[:64],
            )

        if auth_img_url:
            if not ProductMedia.objects.filter(product=product, image_url=auth_img_url[:1000]).exists():
                ProductMedia.objects.filter(product=product, is_primary=True).update(is_primary=False)
                ProductMedia.objects.create(
                    product=product,
                    image_url=auth_img_url[:1000],
                    rights_status=ProductMedia.RightsStatus.AUTHORIZED,
                    rights_source=(auth_img_rights or "Authorized merchant feed")[:240],
                    allow_modification=False,
                    is_primary=True,
                )

        try:
            link_obj, _ = ensure_trackable_affiliate_link(
                workspace,
                product,
                source_url_override=monetized_url,
                partner_tag_override=None,
            )
            if link_obj and link_obj.destination_url != monetized_url:
                link_obj.destination_url = monetized_url[:1000]
                link_obj.network = cuelinks_net
                link_obj.preserves_tracking_params = True
                link_obj.last_checked_at = timezone.now()
                link_obj.save(
                    update_fields=["destination_url", "network", "preserves_tracking_params", "last_checked_at", "updated_at"]
                )
        except Exception:
            pass

        if aff_account and not is_existing_cuelinks:
            upd = ["last_synced_at", "updated_at"]
            aff_account.last_synced_at = timezone.now()
            if conv_rate_remaining is not None:
                aff_account.rate_limit_remaining = conv_rate_remaining
                upd.append("rate_limit_remaining")
            aff_account.save(update_fields=upd)

        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action=_ACTION_VERIFY_META,
            resource_type="Product",
            resource_id=str(product.id),
            summary=f"Recorded merchant enrichment metadata for '{product.title[:60]}'.",
            metadata={
                "brand": enrich_res.get("brand") or merchant_name,
                "model": enrich_res.get("model") or "",
                "sku": enriched_sku,
                "specifications": enriched_specs,
                "exact_match": bool(enrich_res.get("exact_match")),
                "enrichment_source": enrich_res.get("metadata_status"),
                "unverified_candidate_images": candidate_imgs,
                "authorized_image_url": auth_img_url,
                "authorized_image_rights_source": auth_img_rights,
                "identity_verified": bool(enrich_res.get("exact_match") and cleaned_title),
            },
        )
        AuditLog.objects.create(
            workspace=workspace,
            actor=actor,
            action="product.cuelinks_link_intake",
            resource_type="Product",
            resource_id=str(product.id),
            summary=(
                f"Preserved existing Cuelinks tracking link ({domain}); pending product metadata & authorized media."
                if is_existing_cuelinks
                else f"Converted '{domain}' link via Cuelinks ({merchant_name}); network=cuelinks, account={aff_account.id if aff_account else None}."
            ),
            metadata={
                "source": source,
                "domain": domain,
                "merchant_label": merchant_label,
                "reprocessed_existing": reprocessed_existing,
                "campaign_id": campaign.get("id"),
                "campaign_name": campaign.get("name"),
                "channel_id": resolved_channel_id,
                "access_status": access_status or ("existing_tracking_link" if is_existing_cuelinks else ""),
                "deeplink_supported": deeplink_supported,
                "original_url": safe_url,
                "monetized_url": monetized_url,
                "double_monetization_prevented": double_monetization_prevented,
                "product_feed_available": False,
                "product_images_available": bool(auth_img_url),
                "pending_enrichment": not bool(enrich_res.get("ok")),
                "diagnostics": locals().get("camp_diagnostics", {}),
                "stages": stages,
            },
        )

    short_id = str(product.id)[:8]
    stages["catalog_update"] = {
        "status": "ok",
        "detail": (
            f"{'Created draft' if created_draft else 'Updated existing product'} {short_id} "
            f"(network=cuelinks, status={product.status})"
        ),
    }

    # Stage 7: Autopilot V6 processing (never pauses/fails with Amazon-only credentials message)
    has_authorized_media = ProductMedia.objects.filter(
        product=product,
        rights_status__in=AUTHORIZED_RIGHTS_STATUSES,
    ).exists()
    autopilot_result: dict[str, Any] | None = None
    if run_autopilot and enrich_res.get("ok") and has_authorized_media:
        try:
            from apps.automation.autopilot_v6 import is_autopilot_v6_enabled, run_autopilot_v6_for_product

            if is_autopilot_v6_enabled(workspace):
                autopilot_result = run_autopilot_v6_for_product(
                    workspace,
                    product,
                    notify_telegram=notify_telegram,
                    resolve_dns=resolve_dns,
                    http_get=http_get,
                )
                if autopilot_result.get("skipped"):
                    stages["autopilot_processing"] = {
                        "status": "skipped",
                        "detail": str(autopilot_result.get("reason") or "Skipped by Autopilot V6 policy"),
                    }
                else:
                    stages["autopilot_processing"] = {
                        "status": "ok",
                        "detail": f"Queued {len(autopilot_result.get('job_ids') or [])} render job(s)",
                    }
            else:
                stages["autopilot_processing"] = {"status": "skipped", "detail": "Autopilot V6 disabled (Manual mode)"}
        except Exception as exc:
            stages["autopilot_processing"] = {"status": "error", "detail": sanitize_error_message(str(exc), 140)}
    elif not enrich_res.get("ok"):
        stages["autopilot_processing"] = {
            "status": "pending_enrichment",
            "detail": "Waiting for verified product metadata before content generation",
        }
    elif not has_authorized_media:
        stages["autopilot_processing"] = {
            "status": "pending_authorized_media",
            "detail": "Waiting for authorized product image before content generation",
        }
    else:
        stages["autopilot_processing"] = {"status": "skipped", "detail": "Skipped by caller"}

    pending_enrichment = not bool(enrich_res.get("ok"))
    header = (
        f"{'Created draft' if created_draft else 'Updated existing product'} ({short_id}) using existing Cuelinks tracking link."
        if is_existing_cuelinks
        else f"{'Created draft' if created_draft else 'Updated existing product'} ({short_id}) for {merchant_name} via Cuelinks."
    )
    note_line = (
        "Tracking link preserved (no double monetization)."
        if is_existing_cuelinks
        else f"Monetized link saved: {monetized_url}"
    )
    enrichment_note = (
        "Note: Cuelinks Publisher API v3 does not provide product feeds, item prices, or individual product images."
        if (pending_enrichment or not has_authorized_media)
        else "Verified product metadata and authorized image ready."
    )
    reply_text = (
        f"{header}\n"
        f"{note_line}\n"
        f"{enrichment_note}\n\n"
        f"Stages:\n{_format_merchant_stage_report(stages)}"
    )

    return {
        "ok": True,
        "handled": True,
        "command": "cuelinks_intake",
        "product_id": str(product.id),
        "short_id": short_id,
        "created_draft": created_draft,
        "reprocessed_existing": reprocessed_existing,
        "domain": domain,
        "merchant": merchant_name,
        "network_slug": cuelinks_net.slug,
        "account_id": str(aff_account.id) if aff_account else None,
        "campaign_name": campaign.get("name"),
        "channel_id": resolved_channel_id,
        "deeplink_supported": deeplink_supported,
        "source_url": product.source_url,
        "affiliate_url": monetized_url,
        "status": product.status,
        "double_monetization_prevented": double_monetization_prevented,
        "product_feed_available": False,
        "product_images_available": bool(has_authorized_media),
        "pending_enrichment": pending_enrichment,
        "enrichment": {
            "ok": bool(enrich_res.get("ok")),
            "metadata_status": enrich_res.get("metadata_status"),
            "enriched_fields": enrich_res.get("enriched_fields") or [],
            "sources_checked": enrich_res.get("sources_checked") or [],
            "candidate_image_urls": candidate_imgs,
            "image_status": enrich_res.get("image_status"),
        },
        "stages": stages,
        "autopilot_v6": autopilot_result,
        "reply": reply_text,
    }


def reprocess_cuelinks_product_in_place(
    workspace: Workspace,
    product: Product,
    *,
    actor: User | None = None,
    source: str = "reprocess_in_place",
    resolve_dns: bool = True,
    http_get=None,
    feed_items: list[dict[str, Any]] | None = None,
    allow_structured_metadata: bool = True,
    run_autopilot: bool = True,
) -> dict[str, Any]:
    """Reprocess an existing non-Amazon product (such as 4029e6e0) in place without duplicates."""
    target_url = (product.source_url or product.affiliate_url or "").strip()
    if not target_url:
        return {
            "ok": False,
            "detail_status": "missing_url",
            "failure_stage": FAILURE_STAGE_LINK_RESOLUTION,
            "error": "Existing product has no source or affiliate URL to reprocess.",
            "reply": "Cannot reprocess product: no source URL is saved.",
        }
    route = _detect_url_merchant(target_url)
    if route["route"] == "amazon":
        return intake_affiliate_link_v4(
            workspace,
            target_url,
            product_id=str(product.id),
            actor=actor,
            source=source,
            resolve_dns=resolve_dns,
            http_get=http_get,
            notify_telegram=False,
        )
    return intake_merchant_via_cuelinks_v4(
        workspace,
        target_url,
        product_id=str(product.id),
        title="" if (product.title or "").lower().startswith(("unverified product", "pending enrichment")) else product.title,
        actor=actor,
        source=source,
        resolve_dns=resolve_dns,
        http_get=http_get,
        feed_items=feed_items,
        allow_structured_metadata=allow_structured_metadata,
        run_autopilot=run_autopilot,
    )


def handle_telegram_v4_command(
    chat_id: str,
    text: str,
    *,
    entities: list[dict[str, Any]] | None = None,
    caption_entities: list[dict[str, Any]] | None = None,
    reply_to_text: str = "",
    actor_user: User | None = None,
    resolve_dns: bool = True,
    http_get=None,
) -> dict[str, Any]:
    """Authenticate Telegram chat & role and execute multi-merchant V4 onboarding commands safely.

    Supported commands:
    - /addproduct <https-product-or-affiliate-url> [| <title>]  (editor+; Amazon or Cuelinks)
    - /pending                                                   (viewer+)
    - /status [product-id-prefix]                                (viewer+)
    - /approve <product-id-prefix> confirm                       (owner/admin, explicit confirm required)
    - /reject <product-id-prefix> [reason]                       (owner/admin)
    - /link <product-id-prefix> <https-affiliate-url>            (editor+)
    - Bare HTTPS URL or Telegram url/text_link entity            (editor+; Amazon or Cuelinks)
    - Reply to a recommendation message with a URL or entity     (editor+; Amazon or Cuelinks)
    """
    cleaned_chat = (chat_id or "").strip()
    cleaned_text = _ZERO_WIDTH_RE.sub("", str(text or "")).replace("\u00a0", " ").strip()
    extracted_urls = extract_urls_from_telegram_message(
        cleaned_text,
        entities=entities,
        caption_entities=caption_entities,
    )
    if not cleaned_chat or (not cleaned_text and not extracted_urls):
        return {"handled": False, "ok": False, "reply": ""}

    workspace = _resolve_authorized_telegram_workspace(cleaned_chat)
    if not workspace:
        return {"handled": False, "ok": False, "error": "Unauthorized Telegram chat.", "reply": "Unauthorized chat."}

    role = _resolve_telegram_actor_role(workspace, actor_user=actor_user)
    if not role:
        return {
            "handled": True,
            "ok": False,
            "error": "No active workspace membership authorized for Telegram commands.",
            "reply": "Unauthorized: active workspace membership required.",
        }

    # 1. Reply-to-recommendation URL or Telegram URL entity intake (multi-merchant)
    if reply_to_text and not cleaned_text.startswith("/"):
        if extracted_urls:
            if not _has_min_role(role, WorkspaceMember.Role.EDITOR):
                return {"handled": True, "ok": False, "reply": "Insufficient role: editor or higher required."}
            submitted_url = extracted_urls[0]
            route_info = _detect_url_merchant(submitted_url)
            if route_info["route"] in ("cuelinks_merchant", "cuelinks_existing"):
                cl_res = intake_merchant_via_cuelinks_v4(
                    workspace,
                    submitted_url,
                    actor=actor_user,
                    source="telegram_reply",
                    resolve_dns=resolve_dns,
                    http_get=http_get,
                )
                return {"handled": True, **cl_res}
            ref_match = re.search(r"(?:ID:\s*|/link\s+)([0-9a-f-]{6,36})", reply_to_text, re.IGNORECASE)
            product_id = ""
            if ref_match:
                matched_p = _find_product_by_prefix(workspace, ref_match.group(1))
                product_id = str(matched_p.id) if matched_p else ""
            res = intake_affiliate_link_v4(
                workspace,
                submitted_url,
                product_id=product_id,
                actor=actor_user,
                source="telegram_reply",
                resolve_dns=resolve_dns,
                http_get=http_get,
                notify_telegram=False,
            )
            if not res.get("ok"):
                return {
                    "handled": True,
                    "ok": False,
                    "failure_stage": res.get("failure_stage") or FAILURE_STAGE_LINK_RESOLUTION,
                    "resolution_status": res.get("resolution_status"),
                    "reply": _format_telegram_link_failure_reply(res),
                }
            v6_error = ""
            try:
                from apps.automation.autopilot_v6 import is_autopilot_v6_enabled, run_autopilot_v6_for_product

                if is_autopilot_v6_enabled(workspace):
                    target_p = Product.objects.filter(id=res["product_id"], workspace=workspace).first()
                    if target_p:
                        v6 = run_autopilot_v6_for_product(
                            workspace,
                            target_p,
                            asin=res.get("asin"),
                            notify_telegram=False,
                        )
                        if v6.get("skipped"):
                            return {
                                "handled": True,
                                "ok": True,
                                "command": "reply_link",
                                "product_id": res["product_id"],
                                "failure_stage": v6.get("failure_stage"),
                                "autopilot_v6": v6,
                                "reply": _format_telegram_v6_skip_reply(res, v6, is_reply=True),
                            }
                        return {
                            "handled": True,
                            "ok": True,
                            "command": "reply_link",
                            "product_id": res["product_id"],
                            "autopilot_v6": v6,
                            "reply": f"Autopilot V6 started for '{res['title'][:60]}' ({res['short_id']}) [{v6.get('execution_mode')}]: {len(v6.get('job_ids', []))} render(s) queued.",
                        }
            except Exception as exc:
                v6_error = sanitize_error_message(str(exc))
            ver = res.get("verification") or {}
            missing = ver.get("missing_fields", [])
            stage_label = ver.get("stage_label") or FAILURE_STAGE_LABELS.get(str(ver.get("failure_stage") or ""), "")
            stage_tag = f" [Stage: {stage_label}]" if stage_label and missing else ""
            suffix = f"\nMissing{stage_tag}: {', '.join(missing)}" if missing else "\nReady for approval."
            out = {
                "handled": True,
                "ok": True,
                "command": "reply_link",
                "product_id": res["product_id"],
                "failure_stage": ver.get("failure_stage"),
                "reply": f"Saved affiliate link for '{res['title'][:60]}' ({res['short_id']}).{suffix}",
            }
            if v6_error:
                out["autopilot_v6_error"] = v6_error
            return out

    # 2. Bare URL or Telegram URL/text_link entity (detect merchant BEFORE Amazon ASIN validation)
    if not cleaned_text.startswith("/"):
        if not extracted_urls:
            return {"handled": False, "ok": False, "reply": ""}
        if not _has_min_role(role, WorkspaceMember.Role.EDITOR):
            return {"handled": True, "ok": False, "reply": "Insufficient role: editor or higher required."}
        bare_url = extracted_urls[0]
        route_info = _detect_url_merchant(bare_url)
        if route_info["route"] != "amazon":
            cl_res = intake_merchant_via_cuelinks_v4(
                workspace,
                bare_url,
                actor=actor_user,
                source="telegram_bare_url",
                resolve_dns=resolve_dns,
                http_get=http_get,
            )
            return {"handled": True, **cl_res}
        res = intake_affiliate_link_v4(
            workspace,
            bare_url,
            actor=actor_user,
            source="telegram_bare_url",
            resolve_dns=resolve_dns,
            http_get=http_get,
            notify_telegram=False,
        )
        if not res.get("ok"):
            return {
                "handled": True,
                "ok": False,
                "failure_stage": res.get("failure_stage") or FAILURE_STAGE_LINK_RESOLUTION,
                "resolution_status": res.get("resolution_status"),
                "reply": _format_telegram_link_failure_reply(res),
            }
        ver = res.get("verification") or {}
        missing = ver.get("missing_fields", [])
        miss_txt = f"\nMissing: {', '.join(missing)}" if missing else "\nAll verification fields complete."
        return {
            "handled": True,
            "ok": True,
            "command": "bare_url",
            "product_id": res["product_id"],
            "reply": f"{'Created draft' if res.get('created_draft') else 'Updated'} '{res['title'][:60]}' ({res['short_id']}).{miss_txt}",
        }

    tokens = cleaned_text.split()
    cmd = tokens[0].split("@")[0].lower()

    if cmd == "/pending":
        pipeline = build_onboarding_pipeline_v4(workspace)
        pending_items = [
            it for it in pipeline["items"]
            if it["stage"] not in ("published", "scheduled")
        ][:10]
        if not pending_items:
            return {"handled": True, "ok": True, "command": "/pending", "reply": "No pending onboarding items."}
        lines = [
            f"- {it['short_id']} | {it['stage_label']} | {it['title'][:45]}"
            for it in pending_items
        ]
        return {
            "handled": True,
            "ok": True,
            "command": "/pending",
            "count": len(pending_items),
            "reply": "Pending Product Onboarding:\n" + "\n".join(lines),
        }

    if cmd == "/status":
        pipeline = build_onboarding_pipeline_v4(workspace)
        if len(tokens) >= 2:
            target = _find_product_by_prefix(workspace, tokens[1])
            if not target:
                return {"handled": True, "ok": False, "command": "/status", "reply": f"No product found matching '{tokens[1]}'."}
            item = next((it for it in pipeline["items"] if it["id"] == str(target.id)), None)
            if not item:
                return {"handled": True, "ok": True, "command": "/status", "reply": f"{target.title[:60]} is rejected or archived."}
            miss = ", ".join(item["missing_requirements"]) or "None"
            return {
                "handled": True,
                "ok": True,
                "command": "/status",
                "product_id": item["id"],
                "stage": item["stage"],
                "reply": (
                    f"{item['title'][:60]} ({item['short_id']})\n"
                    f"Stage: {item['stage_label']} ({item['stage_index']}/10)\n"
                    f"Missing: {miss}\nNext: {item['next_action']}"
                ),
            }
        counts = pipeline["stage_counts"]
        q = pipeline["quotas"]
        summary = (
            f"Onboarding Status ({pipeline['total_items']} items)\n"
            f"Link Needed: {counts['affiliate_link_required']} | Verify: {counts['verification_required']} | Media: {counts['media_required']}\n"
            f"Approval: {counts['product_approval_required']} | Ready: {counts['ready_for_content']} | Review: {counts['awaiting_content_approval']}\n"
            f"Scheduled: {counts['scheduled']} | Published: {counts['published']}\n"
            f"Today Quota — Images: {q['images']['used']}/{q['images']['limit']}, Reels: {q['reels']['used']}/{q['reels']['limit']}"
        )
        try:
            from apps.automation.organic_service import get_organic_status_summary

            org = get_organic_status_summary(workspace)
            oc = org["config"]
            ocnt = org["counts"]
            summary += (
                f"\n\nOrganic Content Mode: {'ON' if oc['enabled'] else 'OFF'} ({oc['effective_mode']})\n"
                f"Today: {ocnt['today']} | Preview: {ocnt['preview']} | Ready: {ocnt['ready']} | Published: {ocnt['published']} | Failed: {ocnt['failed']}"
            )
        except Exception:
            pass
        return {"handled": True, "ok": True, "command": "/status", "reply": summary}

    if cmd in ("/addproduct", "/link"):
        if not _has_min_role(role, WorkspaceMember.Role.EDITOR):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: editor or higher required."}
        if cmd == "/link":
            if len(tokens) < 3:
                return {"handled": True, "ok": False, "command": cmd, "reply": "Usage: /link <product-id-prefix> <https-affiliate-url>"}
            target = _find_product_by_prefix(workspace, tokens[1])
            if not target:
                return {"handled": True, "ok": False, "command": cmd, "reply": f"No product found matching '{tokens[1]}'."}
            raw_link_arg = normalize_submitted_url(tokens[2])
            if (not raw_link_arg or "://" not in raw_link_arg) and extracted_urls:
                raw_link_arg = extracted_urls[0]
            link_route = _detect_url_merchant(raw_link_arg)
            if link_route["route"] != "amazon":
                cl_res = intake_merchant_via_cuelinks_v4(
                    workspace,
                    raw_link_arg,
                    product_id=str(target.id),
                    title=target.title,
                    actor=actor_user,
                    source="telegram_link",
                    resolve_dns=resolve_dns,
                    http_get=http_get,
                )
                return {"handled": True, "command": cmd, **cl_res}
            res = intake_affiliate_link_v4(
                workspace,
                raw_link_arg,
                product_id=str(target.id),
                actor=actor_user,
                source="telegram_link",
                resolve_dns=resolve_dns,
                http_get=http_get,
                notify_telegram=False,
            )
        else:
            body = cleaned_text[len(tokens[0]):].strip()
            if not body and not extracted_urls:
                return {"handled": True, "ok": False, "command": cmd, "reply": "Usage: /addproduct <https-product-or-affiliate-url> [| <title>]"}
            parts = [p.strip() for p in body.split("|", 1)] if body else [""]
            url_part = normalize_submitted_url(parts[0])
            # Fall back to entity-extracted URL if visible command text used a Telegram text_link
            if (not url_part or "://" not in url_part) and extracted_urls:
                url_part = extracted_urls[0]
            title_part = parts[1] if len(parts) > 1 else ""
            route_info = _detect_url_merchant(url_part)
            if route_info["route"] != "amazon":
                cl_res = intake_merchant_via_cuelinks_v4(
                    workspace,
                    url_part,
                    title=title_part,
                    actor=actor_user,
                    source="telegram_addproduct",
                    resolve_dns=resolve_dns,
                    http_get=http_get,
                )
                return {"handled": True, "command": cmd, **cl_res}
            res = intake_affiliate_link_v4(
                workspace,
                url_part,
                title=title_part,
                actor=actor_user,
                source="telegram_addproduct",
                resolve_dns=resolve_dns,
                http_get=http_get,
                notify_telegram=False,
            )
        if not res.get("ok"):
            return {
                "handled": True,
                "ok": False,
                "command": cmd,
                "failure_stage": res.get("failure_stage") or FAILURE_STAGE_LINK_RESOLUTION,
                "resolution_status": res.get("resolution_status"),
                "reply": _format_telegram_link_failure_reply(res),
            }
        v6_error = ""
        try:
            from apps.automation.autopilot_v6 import is_autopilot_v6_enabled, run_autopilot_v6_for_product

            if is_autopilot_v6_enabled(workspace):
                target_p = Product.objects.filter(id=res["product_id"], workspace=workspace).first()
                if target_p:
                    v6 = run_autopilot_v6_for_product(
                        workspace,
                        target_p,
                        asin=res.get("asin"),
                        notify_telegram=False,
                    )
                    if v6.get("skipped"):
                        return {
                            "handled": True,
                            "ok": True,
                            "command": cmd,
                            "product_id": res["product_id"],
                            "failure_stage": v6.get("failure_stage"),
                            "autopilot_v6": v6,
                            "reply": _format_telegram_v6_skip_reply(res, v6, is_reply=False),
                        }
                    return {
                        "handled": True,
                        "ok": True,
                        "command": cmd,
                        "product_id": res["product_id"],
                        "autopilot_v6": v6,
                        "reply": f"Autopilot V6 running for '{res['title'][:60]}' ({res['short_id']}) [{v6.get('execution_mode')}]: {len(v6.get('job_ids', []))} render(s) queued.",
                    }
        except Exception as exc:
            v6_error = sanitize_error_message(str(exc))
        ver = res.get("verification") or {}
        missing = ver.get("missing_fields", [])
        stage_label = ver.get("stage_label") or FAILURE_STAGE_LABELS.get(str(ver.get("failure_stage") or ""), "")
        stage_tag = f" [Stage: {stage_label}]" if stage_label and missing else ""
        miss_txt = f"\nMissing{stage_tag}: {', '.join(missing)}" if missing else "\nAll verification fields complete."
        out = {
            "handled": True,
            "ok": True,
            "command": cmd,
            "product_id": res["product_id"],
            "failure_stage": ver.get("failure_stage"),
            "reply": f"{'Created draft' if res['created_draft'] else 'Updated'} '{res['title'][:60]}' ({res['short_id']}).{miss_txt}",
        }
        if v6_error:
            out["autopilot_v6_error"] = v6_error
        return out

    if cmd == "/approve":
        if not _has_min_role(role, WorkspaceMember.Role.ADMIN):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: owner or admin required to approve."}
        if len(tokens) < 3 or tokens[2].lower() != "confirm":
            return {
                "handled": True,
                "ok": False,
                "command": cmd,
                "reply": "Explicit confirmation required: /approve <product-id-prefix> confirm",
            }
        target = _find_product_by_prefix(workspace, tokens[1])
        if not target:
            return {"handled": True, "ok": False, "command": cmd, "reply": f"No product found matching '{tokens[1]}'."}
        res = approve_product_for_content_v4(workspace, target, actor=actor_user, confirm=True, note="Approved via Telegram /approve confirm")
        if not res.get("ok"):
            return {"handled": True, "ok": False, "command": cmd, "reply": f"Approval blocked: {res.get('error')}"}
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "product_id": str(target.id),
            "reply": f"Approved '{target.title[:60]}' for content preparation (live publishing is NOT auto-approved).",
        }

    if cmd == "/reject":
        if not _has_min_role(role, WorkspaceMember.Role.ADMIN):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: owner or admin required to reject."}
        if len(tokens) < 2:
            return {"handled": True, "ok": False, "command": cmd, "reply": "Usage: /reject <product-id-prefix> [reason]"}
        target = _find_product_by_prefix(workspace, tokens[1])
        if not target:
            return {"handled": True, "ok": False, "command": cmd, "reply": f"No product found matching '{tokens[1]}'."}
        reason = " ".join(tokens[2:]).strip() or "Rejected via Telegram /reject."
        res = reject_product_v4(workspace, target, reason=reason, actor=actor_user)
        return {
            "handled": True,
            "ok": bool(res.get("ok")),
            "command": cmd,
            "product_id": str(target.id),
            "reply": f"Rejected '{target.title[:60]}'. Reason: {reason}",
        }

    if cmd == "/reprocess":
        if not _has_min_role(role, WorkspaceMember.Role.EDITOR):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: editor or higher required."}
        if len(tokens) < 2:
            return {"handled": True, "ok": False, "command": cmd, "reply": "Usage: /reprocess <product-id-prefix>"}
        target = _find_product_by_prefix(workspace, tokens[1])
        if not target:
            return {"handled": True, "ok": False, "command": cmd, "reply": f"No product found matching '{tokens[1]}'."}
        rep = reprocess_cuelinks_product_in_place(
            workspace,
            target,
            actor=actor_user,
            source="telegram_reprocess",
            resolve_dns=resolve_dns,
            http_get=http_get,
        )
        return {"handled": True, "command": cmd, **rep}

    # --- Independent Instagram Organic Content Mode Telegram controls ---
    if cmd == "/autopilot_on":
        if not _has_min_role(role, WorkspaceMember.Role.ADMIN):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: owner or admin required."}
        from apps.automation.organic_service import configure_organic_mode

        mode_arg = tokens[1].lower() if len(tokens) >= 2 else "dry_run"
        payload = {"enabled": True}
        if mode_arg == "live":
            phrase = " ".join(tokens[2:]).strip()
            payload["live_publishing_enabled"] = True
            payload["confirmation_phrase"] = phrase
        else:
            payload["live_publishing_enabled"] = False
        res = configure_organic_mode(workspace, payload, actor_user=actor_user, actor_role=str(role))
        if not res.get("ok"):
            return {"handled": True, "ok": False, "command": cmd, "reply": f"Blocked: {res.get('error', 'Unable to enable.')}"}
        cfg = res["config"]
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "config": cfg,
            "reply": (
                f"Organic Content Autopilot ENABLED ({cfg['effective_mode']}).\n"
                f"Handle: @{cfg['instagram_handle']} | Timezone: {cfg['timezone']}\n"
                f"Slots: {', '.join(s['time_ist'] + ' ' + s['content_format'] for s in cfg['schedule_slots'] if s.get('enabled', True))}"
            ),
        }

    if cmd == "/autopilot_off":
        if not _has_min_role(role, WorkspaceMember.Role.ADMIN):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: owner or admin required."}
        from apps.automation.organic_service import configure_organic_mode

        res = configure_organic_mode(
            workspace,
            {"enabled": False, "live_publishing_enabled": False},
            actor_user=actor_user,
            actor_role=str(role),
        )
        return {
            "handled": True,
            "ok": bool(res.get("ok")),
            "command": cmd,
            "reply": "Organic Content Autopilot PAUSED (live publishing disabled).",
        }

    if cmd == "/today":
        from apps.automation.organic_service import get_organic_status_summary

        org = get_organic_status_summary(workspace)
        today_posts = org["today_posts"]
        if not today_posts:
            return {"handled": True, "ok": True, "command": cmd, "reply": "No Organic Content posts planned for today (IST) yet. Use /generate or /autopilot_on."}
        lines = [
            f"- {p['slot_time_ist'] or 'any'} | {p['content_format']} ({p['language']}) | {p['status']} | {p['topic_title'][:42]} [{p['short_id']}]"
            for p in today_posts
        ]
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "count": len(today_posts),
            "reply": "Today's Organic Content Plan (IST):\n" + "\n".join(lines),
        }

    if cmd == "/generate":
        if not _has_min_role(role, WorkspaceMember.Role.EDITOR):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: editor or higher required."}
        from apps.automation.organic_service import generate_organic_post

        fmt_arg = tokens[1].lower() if len(tokens) >= 2 and tokens[1].lower() in ("image", "carousel", "reel") else "carousel"
        lang_arg = tokens[2].lower() if len(tokens) >= 3 and tokens[2].lower() in ("en", "ta", "bilingual") else "en"
        res = generate_organic_post(workspace, content_format=fmt_arg, language=lang_arg, enqueue_render=True)
        post = res["post"]
        return {
            "handled": True,
            "ok": bool(res.get("ok")),
            "command": cmd,
            "post_id": str(post.id),
            "render_job_id": res.get("render_job_id"),
            "renderer_version": res.get("renderer_version"),
            "reply": (
                f"Generated Organic {post.content_format} ({post.language}) [{str(post.id)[:8]}]\n"
                f"Renderer: {res.get('renderer_version') or 'organic-v3'}\n"
                f"Title: {post.topic_title[:70]}\n"
                f"Quality: {'PASS' if post.quality_passed else 'FAIL'} ({post.quality_score}/100)\n"
                f"Status: {post.status} | DRY_RUN={post.is_dry_run}"
            ),
        }

    if cmd == "/queue":
        from apps.automation.organic_service import get_organic_queue

        items = get_organic_queue(workspace, limit=10)
        if not items:
            return {"handled": True, "ok": True, "command": cmd, "reply": "Organic Content queue is empty."}
        lines = [
            f"- {p['short_id']} | {p['content_format']} | {p['status']} | {p['topic_title'][:44]}"
            for p in items
        ]
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "count": len(items),
            "reply": "Organic Content Queue:\n" + "\n".join(lines),
        }

    if cmd == "/analytics":
        from apps.automation.organic_service import get_organic_analytics

        an = get_organic_analytics(workspace)
        def _fmt(v):
            return str(v) if v is not None else "Unavailable"
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "analytics": an,
            "reply": (
                f"Organic Instagram Analytics (Live Posts: {an['live_published_count']})\n"
                f"Reach: {_fmt(an['reach'])} | Views: {_fmt(an['impressions'])}\n"
                f"Likes: {_fmt(an['likes'])} | Comments: {_fmt(an['comments'])} | Saves: {_fmt(an['saves'])} | Shares: {_fmt(an['shares'])}"
            ),
        }

    if cmd == "/retry":
        if not _has_min_role(role, WorkspaceMember.Role.EDITOR):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: editor or higher required."}
        if len(tokens) < 2:
            return {"handled": True, "ok": False, "command": cmd, "reply": "Usage: /retry <organic-post-id-prefix>"}
        from apps.automation.organic_service import retry_organic_post

        res = retry_organic_post(workspace, tokens[1])
        rv_suffix = f" [renderer={res['renderer_version']}]" if res.get("renderer_version") else ""
        return {
            "handled": True,
            "ok": bool(res.get("ok")),
            "command": cmd,
            "renderer_version": res.get("renderer_version"),
            "reply": (
                f"Retry ({res.get('action', 'attempt')}) for {tokens[1]}{rv_suffix}: "
                f"{'OK' if res.get('ok') else res.get('error', 'failed')}"
            ),
        }

    if cmd == "/regenerate":
        if not _has_min_role(role, WorkspaceMember.Role.EDITOR):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: editor or higher required."}
        if len(tokens) < 2:
            return {"handled": True, "ok": False, "command": cmd, "reply": "Usage: /regenerate <organic-post-id-prefix>"}
        from apps.automation.organic_service import regenerate_organic_post

        res = regenerate_organic_post(workspace, tokens[1], actor=actor_user)
        if not res.get("ok"):
            return {
                "handled": True,
                "ok": False,
                "command": cmd,
                "reply": f"Regenerate failed for {tokens[1]}: {res.get('error', 'unknown error')}",
            }
        req_renderer = res.get("renderer_version") or "organic-v3"
        exec_target = res.get("executed_renderer_target") or "organic-v3-fullbleed"
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "post_id": res["post_id"],
            "render_job_id": res["render_job_id"],
            "renderer_version": req_renderer,
            "executed_renderer_target": exec_target,
            "reply": (
                f"Organic ({req_renderer}) regeneration queued for {res['short_id']} (#{res['regeneration_count']})\n"
                f"Target Renderer: {exec_target} | Style: {res['design_style']} | Archived versions: {res['archived_versions']}\n"
                f"Job ID: {res['render_job_id']}\n"
                "Previous media & records are preserved. A fresh downloadable preview will arrive after rendering."
            ),
        }

    if cmd == "/notifications_off":
        if not _has_min_role(role, WorkspaceMember.Role.ADMIN):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: owner or admin required."}
        from apps.automation.organic_service import set_organic_notifications_enabled

        res = set_organic_notifications_enabled(workspace, False, actor=actor_user)
        return {
            "handled": True,
            "ok": bool(res.get("ok")),
            "command": cmd,
            "notifications_enabled": False,
            "reply": (
                "Organic Content Telegram notifications MUTED.\n"
                "Planning, rendering, and scheduling continue automatically.\n"
                "Use /notifications_on to resume or /notifications_summary to inspect counts."
            ),
        }

    if cmd == "/notifications_on":
        if not _has_min_role(role, WorkspaceMember.Role.ADMIN):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: owner or admin required."}
        from apps.automation.organic_service import set_organic_notifications_enabled

        res = set_organic_notifications_enabled(workspace, True, actor=actor_user)
        return {
            "handled": True,
            "ok": bool(res.get("ok")),
            "command": cmd,
            "notifications_enabled": True,
            "reply": (
                "Organic Content Telegram notifications ENABLED.\n"
                "Deduplicated alerts will be sent once per event (planning, render start, combined preview, failure, publish)."
            ),
        }

    if cmd == "/notifications_summary":
        from apps.automation.organic_service import get_organic_notification_summary

        summary = get_organic_notification_summary(workspace)
        state = "ON" if summary["notifications_enabled"] else "OFF (MUTED)"
        by_ev = summary.get("by_event") or {}
        ev_lines = [f"- {k}: {v}" for k, v in sorted(by_ev.items())] or ["- none recorded yet"]
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "summary": summary,
            "reply": (
                f"Organic Notifications Summary ({summary['date_ist']} IST)\n"
                f"Alerts: {state}\n"
                f"Today: delivered={summary['today_delivered']}, suppressed={summary['today_suppressed']}\n"
                f"Total: delivered={summary['total_delivered']}, suppressed={summary['total_suppressed']}\n"
                "Delivered by event:\n" + "\n".join(ev_lines)
            ),
        }

    # --- V7 Platform Operations & Health Commands ---
    if cmd in ("/start", "/help"):
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "reply": (
                "AffiliatePilot AI V7 Commands\n"
                "Health & Quotas: /health | /quotas | /status | /recent\n"
                "Organic V3: /organic | /today | /generate [carousel|reel|image] [en|ta] | /queue | /categories | /slots | /analytics | /retry <id> | /regenerate <id> | /cancel <id>\n"
                "Controls (Admin+): /pause | /resume | /dryrun_on | /dryrun_off | /autopilot_on | /autopilot_off | /notifications_on | /notifications_off\n"
                "Products: /pending | /addproduct <url> | /approve <id> confirm | /reject <id>"
            ),
        }

    if cmd == "/health":
        from apps.automation.health_v7 import get_workspace_health_report

        rep = get_workspace_health_report(workspace)
        c = rep["counts"]
        degraded = [
            f"- {s['name']} ({s['status']})"
            for s in rep["subsystems"]
            if s["status"] in ("error", "degraded", "paused")
        ][:6]
        extra = ("\nAttention:\n" + "\n".join(degraded)) if degraded else "\nAll subsystems operational."
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "health": rep,
            "reply": (
                f"V7 Health: {rep['overall_status'].upper()} ({c['healthy']}/{c['total']} healthy)\n"
                f"Degraded: {c['degraded']} | Paused: {c['paused']} | Unconfigured: {c['unconfigured']} | Error: {c['error']}"
                + extra
            ),
        }

    if cmd == "/quotas":
        from apps.automation.free_tier import get_free_tier_usage_summary

        ft = get_free_tier_usage_summary(workspace)
        q = ft["quotas"]
        gha = q["github_actions"]
        cld = q["cloudinary"]
        gem = q["gemini_free_tier"]
        neon = q["neon_database"]
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "free_tier": ft,
            "reply": (
                f"Free-Tier Quotas (Budget ₹{ft['policy']['monthly_paid_api_budget_inr']})\n"
                f"GitHub Actions: {gha['used']}/{gha['limit']} min ({gha['usage_pct']}%)\n"
                f"Cloudinary: {cld['storage_mb']} MB, {cld['monthly_uploads']}/{cld['monthly_uploads_limit']} uploads ({cld['usage_pct']}%)\n"
                f"Gemini Today: {gem['used']}/{gem['limit']} req ({gem['usage_pct']}%)\n"
                f"Neon DB: {neon['storage_mb'] if neon['storage_mb'] is not None else 'N/A'} MB\n"
                f"Generation Paused: {'YES' if ft['generation_paused'] else 'NO'}"
            ),
        }

    if cmd == "/organic":
        from apps.automation.organic_service import get_organic_status_summary

        org = get_organic_status_summary(workspace)
        oc = org["config"]
        prefs = oc.get("preferences") or {}
        ocnt = org["counts"]
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "organic": org,
            "reply": (
                f"Organic V3 Status: {'ON' if oc['enabled'] else 'OFF'} ({oc['effective_mode']})\n"
                f"Handle: @{oc['instagram_handle']} | Categories: {len(prefs.get('enabled_categories') or [])}/18\n"
                f"Voice: {prefs.get('voice_mode', 'voiceover')} ({prefs.get('voice_gender', 'female')}, {prefs.get('voice_speed', 1.0)}x) | Reel: {prefs.get('reel_duration_target_seconds', 22)}s\n"
                f"Counts — Today: {ocnt['today']} | Preview: {ocnt['preview']} | Ready: {ocnt['ready']} | Published: {ocnt['published']} | Failed: {ocnt['failed']}"
            ),
        }

    if cmd == "/slots":
        from apps.automation.models import PublishingSlot

        slots = list(PublishingSlot.objects.filter(workspace=workspace).order_by("time_ist"))
        if not slots:
            return {"handled": True, "ok": True, "command": cmd, "reply": "No publishing slots configured."}
        lines = [
            f"- {s.time_ist.strftime('%H:%M')} IST | {'ON' if s.is_active else 'OFF'} | {s.label or 'Slot'} | {(s.language or 'en').upper()}"
            for s in slots
        ]
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "count": len(slots),
            "reply": "Publishing Slots (IST):\n" + "\n".join(lines),
        }

    if cmd == "/categories":
        from apps.automation.models import OrganicContentConfig
        from apps.automation.organic_planner import ORGANIC_CATEGORIES
        from apps.automation.organic_service import normalize_organic_preferences

        cfg = OrganicContentConfig.objects.filter(workspace=workspace).first()
        prefs = normalize_organic_preferences(getattr(cfg, "preferences", None) if cfg else None)
        enabled_set = set(prefs.get("enabled_categories") or [])
        lines = [
            f"- [{'x' if c in enabled_set else ' '}] {c.replace('_', ' ').title()} ({c})"
            for c in ORGANIC_CATEGORIES
        ]
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "count": len(ORGANIC_CATEGORIES),
            "reply": f"Organic V3 Categories ({len(enabled_set)}/{len(ORGANIC_CATEGORIES)} enabled):\n" + "\n".join(lines),
        }

    if cmd == "/recent":
        from apps.automation.models import AutomationJob, OrganicContentPost

        jobs = list(AutomationJob.objects.filter(workspace=workspace).order_by("-updated_at")[:4])
        posts = list(OrganicContentPost.objects.filter(workspace=workspace).order_by("-updated_at")[:4])
        j_lines = [f"- Job {str(j.id)[:8]} | {j.job_type} | {j.status}" for j in jobs] or ["- No recent jobs"]
        p_lines = [f"- Post {str(p.id)[:8]} | {p.content_format} ({p.language}) | {p.status}" for p in posts] or ["- No recent posts"]
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "reply": "Recent Automation Activity:\n" + "\n".join(j_lines) + "\n\nRecent Organic Posts:\n" + "\n".join(p_lines),
        }

    if cmd in ("/pause", "/resume"):
        if not _has_min_role(role, WorkspaceMember.Role.ADMIN):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: owner or admin required."}
        paused = cmd == "/pause"
        workspace.global_pause = paused
        workspace.save(update_fields=["global_pause", "updated_at"])
        try:
            from apps.automation.models import OrganicContentConfig

            OrganicContentConfig.objects.filter(workspace=workspace).update(
                enabled=not paused,
                **({"live_publishing_enabled": False} if paused else {}),
            )
        except Exception:
            pass
        return {
            "handled": True,
            "ok": True,
            "command": cmd,
            "global_pause": paused,
            "automation_paused": paused,
            "reply": (
                "Workspace automation & organic autopilot PAUSED safely (live publishing disabled)."
                if paused
                else "Workspace automation & organic autopilot RESUMED (existing DRY_RUN safeguards preserved)."
            ),
        }

    if cmd in ("/dryrun_on", "/dryrun_off"):
        if not _has_min_role(role, WorkspaceMember.Role.ADMIN):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: owner or admin required."}
        from apps.automation.models import OrganicContentConfig
        from apps.automation.organic_service import configure_organic_mode

        if cmd == "/dryrun_on":
            res = configure_organic_mode(
                workspace,
                {"live_publishing_enabled": False},
                actor_user=actor_user,
                actor_role=str(role),
            )
            return {
                "handled": True,
                "ok": bool(res.get("ok")),
                "command": cmd,
                "reply": "DRY_RUN safety enforced (live publishing disabled).",
            }
        # /dryrun_off strictly requires owner role + confirmation phrase
        phrase = " ".join(tokens[1:]).strip()
        confirm_phrase = OrganicContentConfig.LIVE_CONFIRMATION_PHRASE
        if str(role).lower() != WorkspaceMember.Role.OWNER or phrase != confirm_phrase:
            return {
                "handled": True,
                "ok": False,
                "command": cmd,
                "reply": f"Blocked: /dryrun_off requires workspace OWNER and exact phrase '{confirm_phrase}'.",
            }
        res = configure_organic_mode(
            workspace,
            {"live_publishing_enabled": True, "confirmation_phrase": phrase},
            actor_user=actor_user,
            actor_role=str(role),
        )
        return {
            "handled": True,
            "ok": bool(res.get("ok")),
            "command": cmd,
            "reply": "Live Organic publishing authorized." if res.get("ok") else f"Blocked: {res.get('error', 'server DRY_RUN active')}",
        }

    if cmd == "/cancel":
        if not _has_min_role(role, WorkspaceMember.Role.EDITOR):
            return {"handled": True, "ok": False, "command": cmd, "reply": "Insufficient role: editor or higher required."}
        if len(tokens) < 2:
            return {"handled": True, "ok": False, "command": cmd, "reply": "Usage: /cancel <job-or-post-id-prefix>"}
        prefix = tokens[1].strip().lower()
        from apps.automation.models import AutomationJob, OrganicContentPost

        post = next(
            (p for p in OrganicContentPost.objects.filter(workspace=workspace).order_by("-created_at")[:100] if str(p.id).lower().startswith(prefix)),
            None,
        )
        if post:
            if post.status == OrganicContentPost.Status.PUBLISHED and post.platform_post_id:
                return {"handled": True, "ok": False, "command": cmd, "reply": "Cannot cancel an already published post."}
            post.status = OrganicContentPost.Status.SKIPPED
            post.save(update_fields=["status", "updated_at"])
            return {"handled": True, "ok": True, "command": cmd, "reply": f"Cancelled organic post {str(post.id)[:8]}."}

        job = next(
            (j for j in AutomationJob.objects.filter(workspace=workspace).order_by("-created_at")[:100] if str(j.id).lower().startswith(prefix)),
            None,
        )
        if job:
            if job.status == AutomationJob.Status.COMPLETED:
                return {"handled": True, "ok": False, "command": cmd, "reply": "Cannot cancel a completed job."}
            job.status = AutomationJob.Status.CANCELLED
            job.save(update_fields=["status", "updated_at"])
            return {"handled": True, "ok": True, "command": cmd, "reply": f"Cancelled automation job {str(job.id)[:8]}."}

        return {"handled": True, "ok": False, "command": cmd, "reply": f"No matching job or organic post found for '{prefix}'."}

    return {"handled": False, "ok": False, "reply": ""}
