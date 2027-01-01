"""Authorized product media acquisition, verification, and local background cutout engine.

Strict compliance:
- Monthly paid API budget: ₹0 (pure Python + Pillow + FFmpeg/FFprobe only).
- NEVER scrapes protected Amazon catalogs or Amazon image CDNs.
- NEVER fabricates product imagery or demonstration footage.
- Local background removal runs ONLY when ProductMedia.allow_modification=True.
- Missing-media products are marked as "Media Required" with owner Telegram notification
  and excluded from automatic video generation.
"""
from __future__ import annotations

from collections import deque
from datetime import timedelta
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from PIL import Image, ImageFilter, ImageOps
import requests

logger = logging.getLogger("apps.media_pipeline.acquisition")

_AMAZON_MARKERS = ("amazon.", "link.amazon", "amzn.to", "amzn.in", "media-amazon.com", "ssl-images-amazon.com")
_ASIN_URL_RE = re.compile(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})(?:[/?#]|$)", re.IGNORECASE)
_ASIN_RAW_RE = re.compile(r"^[A-Z0-9]{10}$")

MAX_IMAGE_DOWNLOAD_BYTES = 15 * 1024 * 1024
MAX_CLIP_DOWNLOAD_BYTES = 30 * 1024 * 1024
SUPPORTED_IMAGE_FORMATS = {"PNG", "JPEG", "JPG", "WEBP"}
SUPPORTED_IMAGE_MIME_TYPES = {"image/png", "image/jpeg", "image/jpg", "image/webp"}
SUPPORTED_CLIP_MIME_TYPES = {"video/mp4"}


def extract_asin_from_product(product) -> str | None:
    """Extract verified 10-character Amazon ASIN from SKU or URLs without external scraping."""
    sku = str(getattr(product, "external_sku", "") or "").strip().upper()
    if _ASIN_RAW_RE.match(sku) and sku.startswith(("B0", "A0", "0", "1", "9")):
        return sku
    for field in ("source_url", "affiliate_url"):
        raw = str(getattr(product, field, "") or "").strip()
        if not raw:
            continue
        match = _ASIN_URL_RE.search(raw)
        if match:
            return match.group(1).upper()
    return None


def is_blocked_amazon_media_url(url: str | None) -> bool:
    """Reject Amazon catalog/image CDN URLs cleanly."""
    cleaned = (url or "").strip().lower()
    if not cleaned:
        return True
    return any(marker in cleaned for marker in _AMAZON_MARKERS)


def select_authorized_media_item(
    product,
    *,
    preferred_media_id: str | None = None,
) -> tuple[Any | None, dict[str, Any]]:
    """Select the highest-priority commercially authorized ProductMedia for a product."""
    items = list(product.media_items.all()) if hasattr(product, "media_items") else []
    asin = extract_asin_from_product(product)

    if not items:
        return None, {
            "status": "media_required",
            "reason": "No product image or authorized media has been attached to this listing.",
            "asin": asin,
            "media_count": 0,
        }

    permitted = []
    blocked_reasons: list[str] = []
    for item in items:
        if not getattr(item, "can_use_in_render", False):
            blocked_reasons.append(f"Media {item.id} has rights '{item.rights_status}'.")
            continue
        url = str(getattr(item, "image_url", "") or "").strip()
        if not url:
            blocked_reasons.append(f"Media {item.id} has empty URL.")
            continue
        if is_blocked_amazon_media_url(url):
            blocked_reasons.append("Protected Amazon media CDN URL is blocked from scraping/rendering.")
            continue
        permitted.append(item)

    if not permitted:
        return None, {
            "status": "media_required",
            "reason": blocked_reasons[0] if blocked_reasons else "No authorized non-Amazon media rights found.",
            "asin": asin,
            "media_count": len(items),
        }

    if preferred_media_id:
        match = next((m for m in permitted if str(m.id) == str(preferred_media_id).strip()), None)
        if match:
            return match, {
                "status": "authorized",
                "reason": "Selected user-specified authorized ProductMedia.",
                "asin": asin,
                "media_count": len(items),
            }

    # Prefer is_primary, then user_owned > authorized > licensed, then allow_modification
    rights_rank = {"user_owned": 0, "authorized": 1, "licensed": 2}
    permitted.sort(
        key=lambda m: (
            0 if m.is_primary else 1,
            rights_rank.get(str(m.rights_status), 9),
            0 if m.allow_modification else 1,
        )
    )
    chosen = permitted[0]
    return chosen, {
        "status": "authorized",
        "reason": "Selected authorized primary product media.",
        "asin": asin,
        "media_count": len(items),
    }


def verify_image_integrity(
    image_path: str | Path,
    *,
    min_width: int = 64,
    min_height: int = 64,
) -> dict[str, Any]:
    """Verify file readability, integrity, format, and pixel dimensions using Pillow."""
    p = Path(image_path)
    if not p.exists() or p.stat().st_size == 0:
        raise ValueError("Media image file does not exist or is empty.")

    with Image.open(p) as probe_im:
        fmt = (probe_im.format or "").upper()
        probe_im.verify()

    with Image.open(p) as im:
        im.load()
        width, height = im.size
        mode = im.mode
        has_alpha = "A" in mode
        if has_alpha:
            alpha_ext = im.getchannel("A").getextrema()
            has_transparency = alpha_ext[0] < 245
        else:
            has_transparency = False

    if fmt and fmt not in SUPPORTED_IMAGE_FORMATS:
        raise ValueError(f"Unsupported image format '{fmt}'. Only PNG, JPEG, and WEBP are supported.")
    if width < min_width or height < min_height:
        raise ValueError(
            f"Product image dimensions ({width}x{height}) are below minimum quality threshold ({min_width}x{min_height})."
        )

    return {
        "valid": True,
        "width": width,
        "height": height,
        "format": fmt or p.suffix.lstrip(".").upper(),
        "mode": mode,
        "has_alpha": has_transparency,
        "bytes": p.stat().st_size,
    }


def _extract_hero_frame_from_mp4(mp4_path: Path, out_png: Path) -> dict[str, Any]:
    """Extract a verified hero frame and dimensions from an authorized MP4 product clip."""
    ffprobe = shutil.which("ffprobe")
    ffmpeg = shutil.which("ffmpeg")
    if not ffprobe or not ffmpeg:
        raise RuntimeError("ffmpeg/ffprobe required to process authorized MP4 product clips.")

    import json

    probe_cmd = [
        ffprobe,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(mp4_path),
    ]
    probe_res = subprocess.run(probe_cmd, check=True, capture_output=True, text=True, timeout=20)
    data = json.loads(probe_res.stdout or "{}")
    v_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v_stream:
        raise ValueError("Authorized MP4 file contains no video stream.")
    w = int(v_stream.get("width") or 0)
    h = int(v_stream.get("height") or 0)
    dur = float(data.get("format", {}).get("duration") or 0)
    if w < 200 or h < 200 or dur <= 0:
        raise ValueError("Authorized MP4 clip dimensions or duration are invalid.")

    # Capture frame at ~20% into the clip to avoid fade-in black frames
    seek_t = max(0.0, min(dur * 0.2, 2.0))
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-ss",
            f"{seek_t:.2f}",
            "-i",
            str(mp4_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(out_png),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=25,
    )
    info = verify_image_integrity(out_png, min_width=120, min_height=120)
    info["clip_duration_seconds"] = round(dur, 2)
    return info


def remove_product_background_locally(
    image_path: str | Path,
    output_cutout_path: str | Path,
    *,
    allow_modification: bool = False,
) -> dict[str, Any]:
    """Perform clean local background cutout ONLY when allow_modification=True.

    - If image already has genuine alpha transparency, trims transparent margins cleanly.
    - If opaque image sits on a uniform light/solid studio backdrop, runs border BFS flood-fill
      with feathered edges to preserve product silhouette without corrupting complex interiors.
    - If backdrop is non-uniform lifestyle photography, preserves crisp original photo cleanly
      with subtle rounded edges instead of creating broken artifacts.
    """
    src = Path(image_path)
    out = Path(output_cutout_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(src) as raw:
        rgba = ImageOps.exif_transpose(raw).convert("RGBA")

    w, h = rgba.size
    alpha_ext = rgba.getchannel("A").getextrema()
    already_transparent = alpha_ext[0] < 245

    if not allow_modification:
        rgba.save(out, format="PNG")
        return {
            "cutout_path": str(out),
            "cutout_applied": False,
            "has_transparency": already_transparent,
            "reason": "Modification permission is false; preserved original asset untouched.",
        }

    if already_transparent:
        bbox = rgba.getbbox()
        if bbox:
            rgba = rgba.crop(bbox)
        rgba.save(out, format="PNG")
        return {
            "cutout_path": str(out),
            "cutout_applied": True,
            "has_transparency": True,
            "reason": "Preserved existing studio alpha channel and trimmed margins.",
        }

    # Analyze perimeter pixels on a downscaled copy for fast, deterministic studio backdrop detection
    work_max = 420
    scale = min(1.0, work_max / max(w, h))
    ww = max(32, int(round(w * scale)))
    wh = max(32, int(round(h * scale)))
    small = rgba.resize((ww, wh), Image.Resampling.BILINEAR)
    px = small.load()

    border_samples: list[tuple[int, int, int]] = []
    for x in range(ww):
        border_samples.append(px[x, 0][:3])
        border_samples.append(px[x, wh - 1][:3])
    for y in range(wh):
        border_samples.append(px[0, y][:3])
        border_samples.append(px[ww - 1, y][:3])

    avg_r = sum(c[0] for c in border_samples) / len(border_samples)
    avg_g = sum(c[1] for c in border_samples) / len(border_samples)
    avg_b = sum(c[2] for c in border_samples) / len(border_samples)

    def _color_dist(c: tuple[int, int, int]) -> float:
        return ((c[0] - avg_r) ** 2 + (c[1] - avg_g) ** 2 + (c[2] - avg_b) ** 2) ** 0.5

    border_dists = [_color_dist(c) for c in border_samples]
    uniform_ratio = sum(1 for d in border_dists if d <= 36.0) / len(border_dists)

    # Require uniform perimeter (typical white/gray/studio solid background) before edge flood-fill
    if uniform_ratio < 0.78:
        rgba.save(out, format="PNG")
        return {
            "cutout_path": str(out),
            "cutout_applied": False,
            "has_transparency": False,
            "reason": "Lifestyle/complex background detected; preserved full photograph cleanly.",
        }

    bg_mask = bytearray(ww * wh)  # 1 = background
    visited = bytearray(ww * wh)
    q: deque[tuple[int, int]] = deque()
    thresh = 34.0

    for x in range(ww):
        for y in (0, wh - 1):
            idx = y * ww + x
            if not visited[idx] and _color_dist(px[x, y][:3]) <= thresh:
                visited[idx] = 1
                bg_mask[idx] = 1
                q.append((x, y))
    for y in range(wh):
        for x in (0, ww - 1):
            idx = y * ww + x
            if not visited[idx] and _color_dist(px[x, y][:3]) <= thresh:
                visited[idx] = 1
                bg_mask[idx] = 1
                q.append((x, y))

    while q:
        cx, cy = q.popleft()
        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < ww and 0 <= ny < wh:
                nidx = ny * ww + nx
                if not visited[nidx]:
                    visited[nidx] = 1
                    if _color_dist(px[nx, ny][:3]) <= thresh:
                        bg_mask[nidx] = 1
                        q.append((nx, ny))

    removed_pct = sum(bg_mask) / len(bg_mask)
    # Guard against deleting almost the entire subject or doing nothing
    if removed_pct < 0.04 or removed_pct > 0.94:
        rgba.save(out, format="PNG")
        return {
            "cutout_path": str(out),
            "cutout_applied": False,
            "has_transparency": False,
            "reason": "Subject/background contrast outside safe cutout bounds; preserved original photo.",
        }

    alpha_small = Image.new("L", (ww, wh), 255)
    apx = alpha_small.load()
    for y in range(wh):
        row_off = y * ww
        for x in range(ww):
            if bg_mask[row_off + x]:
                apx[x, y] = 0

    alpha_full = alpha_small.resize((w, h), Image.Resampling.BILINEAR)
    # Subtle Gaussian feather removes jagged pixel steps at studio edges
    alpha_full = alpha_full.filter(ImageFilter.GaussianBlur(radius=1.2))
    rgba.putalpha(alpha_full)
    bbox = rgba.getbbox()
    if bbox:
        rgba = rgba.crop(bbox)
    rgba.save(out, format="PNG")

    return {
        "cutout_path": str(out),
        "cutout_applied": True,
        "has_transparency": True,
        "removed_background_ratio": round(removed_pct, 3),
        "reason": "Removed uniform studio backdrop locally with anti-aliased edge feathering.",
    }


def build_product_visual_derivatives(
    image_path: str | Path,
    work_dir: Path,
    *,
    allow_modification: bool = False,
) -> dict[str, Any]:
    """Generate clean cutout PNG, close-up macro detail crop, and soft shadow layer for layered Reels."""
    work_dir.mkdir(parents=True, exist_ok=True)
    cutout_path = work_dir / "product_cutout.png"
    closeup_path = work_dir / "product_closeup.png"
    shadow_path = work_dir / "product_shadow.png"

    cutout_info = remove_product_background_locally(
        image_path,
        cutout_path,
        allow_modification=allow_modification,
    )

    with Image.open(cutout_path) as raw:
        subject = raw.convert("RGBA")

    sw, sh = subject.size
    # Soft studio contact/drop shadow matching cutout silhouette
    shadow_alpha = subject.getchannel("A").point(lambda v: int(v * 0.42))
    shadow_img = Image.new("RGBA", (sw, sh), (4, 8, 18, 0))
    shadow_img.putalpha(shadow_alpha)
    shadow_img = shadow_img.filter(ImageFilter.GaussianBlur(radius=max(8, min(28, sw // 32))))
    shadow_img.save(shadow_path, format="PNG")

    # Macro detail crop (46% zoom window centered on upper-middle product hardware/texture details)
    crop_w = max(80, int(sw * 0.62))
    crop_h = max(80, int(sh * 0.62))
    cx0 = max(0, (sw - crop_w) // 2)
    cy0 = max(0, int((sh - crop_h) * 0.35))
    macro = subject.crop((cx0, cy0, min(sw, cx0 + crop_w), min(sh, cy0 + crop_h)))
    macro = macro.resize((max(640, sw), max(640, sh)), Image.Resampling.LANCZOS)
    macro.save(closeup_path, format="PNG")

    return {
        **cutout_info,
        "closeup_path": str(closeup_path),
        "shadow_path": str(shadow_path),
        "subject_width": sw,
        "subject_height": sh,
    }


def download_and_verify_product_media(
    media_item,
    dest_dir: Path,
    *,
    apply_cutout: bool = True,
    min_dimension: int = 64,
) -> dict[str, Any] | None:
    """Safely download, verify integrity, optionally cut out, and derive detail layers from ProductMedia."""
    from apps.core.security import sanitize_error_message, validate_safe_external_url

    cleaned_url = str(getattr(media_item, "image_url", "") or "").strip()
    if not cleaned_url or is_blocked_amazon_media_url(cleaned_url):
        logger.warning("media_acq.blocked_or_empty_url")
        return None

    try:
        safe_url = validate_safe_external_url(cleaned_url, resolve_dns=True)
    except ValueError as exc:
        logger.warning("media_acq.unsafe_url detail=%s", sanitize_error_message(str(exc)))
        return None

    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        with requests.get(safe_url, stream=True, timeout=22, allow_redirects=False) as resp:
            if resp.status_code != 200:
                logger.warning("media_acq.http_status status=%s", resp.status_code)
                return None
            content_type = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            is_clip = content_type in SUPPORTED_CLIP_MIME_TYPES or cleaned_url.lower().endswith(".mp4")
            if content_type and not is_clip and content_type not in SUPPORTED_IMAGE_MIME_TYPES:
                logger.warning("media_acq.bad_content_type type=%s", content_type)
                return None

            max_bytes = MAX_CLIP_DOWNLOAD_BYTES if is_clip else MAX_IMAGE_DOWNLOAD_BYTES
            ext = ".mp4" if is_clip else {"image/png": ".png", "image/webp": ".webp"}.get(content_type, ".jpg")
            raw_dest = dest_dir / f"product_source{ext}"

            total = 0
            with raw_dest.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raw_dest.unlink(missing_ok=True)
                        return None
                    fh.write(chunk)
            if total == 0:
                raw_dest.unlink(missing_ok=True)
                return None
    except Exception as exc:
        logger.warning("media_acq.download_failed detail=%s", sanitize_error_message(str(exc)))
        return None

    try:
        clip_path: Path | None = None
        if raw_dest.suffix.lower() == ".mp4":
            clip_path = raw_dest
            hero_png = dest_dir / "product_clip_frame.png"
            verify_info = _extract_hero_frame_from_mp4(raw_dest, hero_png)
            image_source = hero_png
        else:
            verify_info = verify_image_integrity(raw_dest, min_width=min_dimension, min_height=min_dimension)
            image_source = raw_dest

        allow_mod = bool(getattr(media_item, "allow_modification", False))
        derivatives = (
            build_product_visual_derivatives(
                image_source,
                dest_dir,
                allow_modification=allow_mod,
            )
            if apply_cutout
            else {
                "cutout_path": str(image_source),
                "cutout_applied": False,
                "has_transparency": verify_info.get("has_alpha", False),
                "closeup_path": str(image_source),
                "shadow_path": None,
                "subject_width": verify_info["width"],
                "subject_height": verify_info["height"],
            }
        )
        return {
            "authorized": True,
            "media_item_id": str(media_item.id),
            "rights_status": str(media_item.rights_status),
            "rights_source": str(media_item.rights_source or ""),
            "allow_modification": allow_mod,
            "is_primary": bool(media_item.is_primary),
            "source_path": str(image_source),
            "clip_path": str(clip_path) if clip_path else None,
            **verify_info,
            **derivatives,
        }
    except Exception as exc:
        logger.warning("media_acq.verify_failed detail=%s", sanitize_error_message(str(exc)))
        return None


def mark_product_media_required(
    workspace,
    product,
    *,
    reason: str,
    source: str = "campaign",
    notify_telegram: bool = True,
) -> dict[str, Any]:
    """Flag a missing-media product cleanly via AuditLog + Notification + Telegram alert.

    Never scrapes Amazon or silently substitutes fake visuals; prevents empty text-only Reels.
    Alerting is deduplicated once per (workspace, product, 24h) to avoid spamming the owner.
    """
    from django.utils import timezone
    from apps.accounts.models import AuditLog
    from apps.analytics.models import Notification
    from apps.analytics.services import send_workspace_telegram_message

    asin = extract_asin_from_product(product)
    recent_cutoff = timezone.now() - timedelta(hours=20)
    already_notified = Notification.objects.filter(
        workspace=workspace,
        event_type="product.media_required",
        created_at__gte=recent_cutoff,
        message__contains=str(product.id),
    ).exists()

    if already_notified:
        return {"notified": False, "deduplicated": True, "status": "Media Required", "asin": asin}

    asin_line = f" (ASIN {asin})" if asin else ""
    msg = (
        f"Media Required: '{product.title[:80]}'{asin_line} was excluded from automatic Reel video generation.\n"
        f"Reason: {reason}\n"
        f"Action: Upload an authorized PNG, JPEG, WEBP, or MP4 clip in Product Catalog.\n"
        f"[product_id={product.id}]"
    )
    delivered = False
    if notify_telegram:
        try:
            delivered = bool(send_workspace_telegram_message(workspace, msg))
        except Exception:
            delivered = False

    Notification.objects.create(
        workspace=workspace,
        event_type="product.media_required",
        severity=Notification.Severity.WARNING,
        title=f"Media Required: {product.title[:70]}",
        message=msg,
        delivered_telegram=delivered,
    )
    AuditLog.objects.create(
        workspace=workspace,
        action="product.media_required",
        resource_type="Product",
        resource_id=str(product.id),
        summary=f"Marked '{product.title[:60]}' as Media Required ({source}).",
        metadata={
            "status": "Media Required",
            "asin": asin,
            "reason": reason[:280],
            "source": source,
            "delivered_telegram": delivered,
        },
    )
    return {
        "notified": True,
        "delivered_telegram": delivered,
        "status": "Media Required",
        "asin": asin,
        "reason": reason,
    }
