"""Production media rendering worker CLI for GitHub Actions & background runners.

Usage:
    PYTHONPATH=. python -m apps.media_pipeline.worker --mode image --job-id <uuid> [--worker-id <id>]
    PYTHONPATH=. python -m apps.media_pipeline.worker --mode video --project-id <uuid> [--job-id <uuid>] [--worker-id <id>]
    PYTHONPATH=. python -m apps.media_pipeline.worker --mode video --job-id <uuid> [--worker-id <id>]

Notes:
- Caller MUST run `python -m apps.media_pipeline.preflight` before invoking this worker so failed
  preflights leave jobs safely unclaimed in the queue.
- Never scrapes Amazon or downloads unauthorized media URLs.
- Never prints tokens, database URLs, API keys, or secrets in logs.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
import threading
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger("apps.media_pipeline.worker")

MAX_IMAGE_DOWNLOAD_BYTES = 15 * 1024 * 1024
MAX_AUDIO_DOWNLOAD_BYTES = 20 * 1024 * 1024
HEARTBEAT_INTERVAL_SECONDS = 30
DEFAULT_LEASE_SECONDS = 300
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_AUDIO_TYPES = {
    "audio/mpeg",
    "audio/mp3",
    "audio/wav",
    "audio/x-wav",
    "audio/mp4",
    "audio/aac",
    "audio/x-m4a",
    "audio/ogg",
}
_AMAZON_MARKERS = ("amazon.", "link.amazon", "amzn.to", "amzn.in", "media-amazon.com", "ssl-images-amazon.com")
_BLOCKED_MUSIC_HOSTS = (
    "youtube.com",
    "youtu.be",
    "googlevideo.com",
    "instagram.com",
    "cdninstagram.com",
    "fbcdn.net",
    "tiktok.com",
    "spotify.com",
    "soundcloud.com",
)

_MODULE_DIR = Path(__file__).resolve().parent
_REPO_FONTS_DIR = _MODULE_DIR.parent.parent / "assets" / "fonts"
_ROOT_FONTS_DIR = _MODULE_DIR.parent.parent.parent / "assets" / "fonts"
repo_fonts_dir = _REPO_FONTS_DIR


def _resolve_worker_fonts_dir() -> Path | None:
    """Resolve valid font directory relative to module/repository or system."""
    for candidate in (_REPO_FONTS_DIR, _ROOT_FONTS_DIR):
        if candidate.exists() and candidate.is_dir():
            return candidate
    try:
        from apps.media_pipeline.image_renderer import get_resolved_fonts_dir
        resolved = get_resolved_fonts_dir()
        if resolved:
            return resolved
    except Exception:
        pass
    return _REPO_FONTS_DIR if _REPO_FONTS_DIR.exists() else None


def _resolve_worker_font_path(script: str = "ta") -> str | None:
    """Resolve primary font path for cinematic rendering across Ubuntu and Windows."""
    try:
        from apps.media_pipeline.image_renderer import get_default_font_path
        font = get_default_font_path(script, bold=False)
        if font:
            return font
    except Exception:
        pass
    for fdir in (_REPO_FONTS_DIR, _ROOT_FONTS_DIR):
        if fdir.exists():
            target = fdir / ("NotoSansTamil-Regular.ttf" if script == "ta" else "NotoSans-Regular.ttf")
            if target.exists():
                return str(target)
    return None


def _bootstrap_django() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    from django.apps import apps
    if not apps.ready:
        django.setup()


def _is_verified_deal(product) -> bool:
    """Return True only when an actual verified discount or active offer expiry exists."""
    from django.utils import timezone

    has_verified_drop = (
        bool(product.original_price_verified)
        and product.original_price is not None
        and product.current_price is not None
        and Decimal(product.original_price) > Decimal(product.current_price)
        and Decimal(product.current_price) > 0
    )
    has_active_expiry = bool(product.offer_expires_at and product.offer_expires_at > timezone.now())
    return has_verified_drop or has_active_expiry


def _select_authorized_product_media(product):
    """Select the primary or first authorized product media item, or None if rights are unverified."""
    items = list(product.media_items.all())
    authorized = [m for m in items if m.can_use_in_render and (m.image_url or "").strip()]
    if not authorized:
        return None
    primary = next((m for m in authorized if m.is_primary), None)
    return primary or authorized[0]


def _download_authorized_image(image_url: str, dest_dir: Path) -> Path | None:
    """Download an authorized product image safely (SSRF-checked, size-bounded, no Amazon scraping)."""
    from apps.core.security import sanitize_error_message, validate_safe_external_url

    cleaned_url = (image_url or "").strip()
    if not cleaned_url:
        return None
    low = cleaned_url.lower()
    if any(marker in low for marker in _AMAZON_MARKERS):
        logger.warning("worker.media.blocked_amazon_host")
        return None

    try:
        safe_url = validate_safe_external_url(cleaned_url, resolve_dns=True)
    except ValueError as exc:
        logger.warning("worker.media.unsafe_url detail=%s", sanitize_error_message(str(exc)))
        return None

    try:
        with requests.get(safe_url, stream=True, timeout=20, allow_redirects=False) as resp:
            if resp.status_code != 200:
                logger.warning("worker.media.download_http status=%s", resp.status_code)
                return None
            content_type = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if content_type and content_type not in ALLOWED_IMAGE_TYPES:
                logger.warning("worker.media.bad_content_type type=%s", content_type)
                return None
            ext = {"image/png": ".png", "image/webp": ".webp"}.get(content_type, ".jpg")
            dest = dest_dir / f"product_source{ext}"
            total = 0
            with dest.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_IMAGE_DOWNLOAD_BYTES:
                        logger.warning("worker.media.file_too_large")
                        dest.unlink(missing_ok=True)
                        return None
                    fh.write(chunk)
            if total == 0:
                dest.unlink(missing_ok=True)
                return None
            return dest
    except Exception as exc:
        logger.warning("worker.media.download_failed detail=%s", sanitize_error_message(str(exc)))
        return None


def _download_authorized_audio(audio_url: str, dest_dir: Path) -> Path | None:
    """Download a workspace-uploaded commercially licensed soundtrack safely (no YT/IG scraping)."""
    from apps.core.security import sanitize_error_message, validate_safe_external_url

    cleaned_url = (audio_url or "").strip()
    if not cleaned_url:
        return None
    low = cleaned_url.lower()
    if any(marker in low for marker in _BLOCKED_MUSIC_HOSTS + _AMAZON_MARKERS):
        logger.warning("worker.audio.blocked_copyrighted_host")
        return None

    try:
        safe_url = validate_safe_external_url(cleaned_url, resolve_dns=True)
    except ValueError as exc:
        logger.warning("worker.audio.unsafe_url detail=%s", sanitize_error_message(str(exc)))
        return None

    try:
        with requests.get(safe_url, stream=True, timeout=25, allow_redirects=False) as resp:
            if resp.status_code != 200:
                logger.warning("worker.audio.download_http status=%s", resp.status_code)
                return None
            content_type = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if content_type and content_type not in ALLOWED_AUDIO_TYPES and not content_type.startswith("audio/"):
                logger.warning("worker.audio.bad_content_type type=%s", content_type)
                return None
            ext = {
                "audio/wav": ".wav",
                "audio/x-wav": ".wav",
                "audio/mp4": ".m4a",
                "audio/x-m4a": ".m4a",
                "audio/aac": ".aac",
                "audio/ogg": ".ogg",
            }.get(content_type, ".mp3")
            dest = dest_dir / f"soundtrack_uploaded{ext}"
            total = 0
            with dest.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_AUDIO_DOWNLOAD_BYTES:
                        logger.warning("worker.audio.file_too_large")
                        dest.unlink(missing_ok=True)
                        return None
                    fh.write(chunk)
            if total == 0:
                dest.unlink(missing_ok=True)
                return None
            return dest
    except Exception as exc:
        logger.warning("worker.audio.download_failed detail=%s", sanitize_error_message(str(exc)))
        return None


def _get_brand_kit_dict(workspace) -> dict[str, str]:
    from apps.accounts.models import BrandKit

    kit = BrandKit.objects.filter(workspace=workspace).first()
    if not kit:
        return {
            "store_name": workspace.name,
            "logo_url": "",
            "primary_color": "#10B981",
            "secondary_color": "#2563EB",
            "background_color": "#060D1A",
        }
    return {
        "store_name": kit.store_name or workspace.name,
        "logo_url": (kit.logo_url or "").strip(),
        "primary_color": kit.primary_color or "#10B981",
        "secondary_color": kit.secondary_color or "#2563EB",
        "background_color": kit.background_color or "#060D1A",
    }


def _verified_original_price_text(product) -> str | None:
    """Return formatted original price ONLY when verified and legally displayable."""
    if getattr(product, "is_amazon_product", False) and not getattr(product, "is_price_authorized", False):
        return None
    if (
        bool(product.original_price_verified)
        and product.original_price is not None
        and product.current_price is not None
        and Decimal(product.original_price) > Decimal(product.current_price)
        and Decimal(product.current_price) > 0
    ):
        return f"{product.currency} {product.original_price}"
    return None


def _extract_verified_specs(product, draft=None, *, max_items: int = 6) -> list[str]:
    if draft and isinstance(draft.features_summary, list) and draft.features_summary:
        return [str(s).strip() for s in draft.features_summary if str(s).strip()][:max_items]
    raw_desc = (product.description or "").strip()
    if not raw_desc:
        return []
    parts = [p.strip() for p in raw_desc.replace("\n", ",").split(",") if p.strip()]
    return [p for p in parts if len(p) >= 3][:max_items]


class _LeaseHeartbeat:
    """Background daemon renewing job lease and recording progress during long renders."""

    def __init__(self, job_id: str | None, worker_id: str, lease_seconds: int = DEFAULT_LEASE_SECONDS):
        self.job_id = job_id
        self.worker_id = worker_id
        self.lease_seconds = lease_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.job_id:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)

    def _run(self) -> None:
        from apps.automation.queue import heartbeat_job

        while not self._stop.wait(HEARTBEAT_INTERVAL_SECONDS):
            try:
                heartbeat_job(self.job_id, self.worker_id, lease_seconds=self.lease_seconds)
            except Exception:
                pass


def _update_progress(job_id: str | None, worker_id: str, pct: int, stage: str) -> None:
    if not job_id:
        return
    from apps.automation.queue import heartbeat_job

    try:
        heartbeat_job(
            job_id,
            worker_id,
            lease_seconds=DEFAULT_LEASE_SECONDS,
            progress_pct=pct,
            stage=stage,
        )
    except Exception:
        pass


def _attach_rendered_asset_to_draft_and_post(
    asset,
    *,
    workspace,
    draft_id: str | None = None,
    scheduled_post_id: str | None = None,
    job=None,
) -> dict[str, Any] | None:
    """Link a completed MediaAsset back to its ContentDraft metadata and ScheduledPost safely.

    When Autopilot V6 is enabled, validates and automatically schedules the completed
    image or Reel even if scheduled_post_id was initially null. Never alters
    draft.approval_status or scheduled_post.is_dry_run.
    """
    from django.db import transaction
    from apps.automation.models import ScheduledPost
    from apps.content.models import ContentDraft

    attached_post_id: str | None = None
    attached_draft_id: str | None = str(draft_id) if draft_id else None
    with transaction.atomic():
        if draft_id:
            draft = ContentDraft.objects.select_for_update().filter(id=draft_id, workspace=workspace).first()
            if draft:
                meta = dict(draft.advantages_limitations) if isinstance(draft.advantages_limitations, dict) else {}
                meta["media_asset_id"] = str(asset.id)
                draft.advantages_limitations = meta
                draft.save(update_fields=["advantages_limitations", "updated_at"])

        if scheduled_post_id:
            post = ScheduledPost.objects.select_for_update().filter(id=scheduled_post_id, workspace=workspace).first()
            if post and post.status not in (ScheduledPost.Status.PUBLISHED, ScheduledPost.Status.SKIPPED):
                post.media_asset = asset
                post.save(update_fields=["media_asset", "updated_at"])
                attached_post_id = str(post.id)

    try:
        from apps.automation.autopilot_v6 import (
            finalize_autopilot_v6_rendered_creative,
            is_autopilot_v6_enabled,
        )

        if is_autopilot_v6_enabled(workspace):
            draft_obj = (
                ContentDraft.objects.select_related("product").filter(id=attached_draft_id, workspace=workspace).first()
                if attached_draft_id
                else None
            )
            post_obj = (
                ScheduledPost.objects.select_related("workspace", "product", "draft", "media_asset")
                .filter(id=attached_post_id, workspace=workspace)
                .first()
                if attached_post_id
                else None
            )
            return finalize_autopilot_v6_rendered_creative(
                workspace,
                asset=asset,
                draft=draft_obj,
                scheduled_post=post_obj,
                job=job,
            )
    except Exception as exc:
        logger.warning("worker.autopilot_v6_finalize_skipped detail=%s", exc)
    return None


def execute_image_render_job(job, worker_id: str) -> dict[str, Any]:
    """Execute a claimed RENDER_IMAGE AutomationJob, upload PNG to Cloudinary, and persist MediaAsset."""
    from apps.commerce.models import Product
    from apps.content.models import ContentDraft, MediaAsset
    from apps.media_pipeline.cloudinary_storage import upload_media_asset
    from apps.media_pipeline.image_renderer import SIZES, render_promotional_graphic

    started = time.monotonic()
    payload = dict(job.payload or {})
    product_id = payload.get("product_id")
    if not product_id:
        raise ValueError("RENDER_IMAGE job payload is missing product_id.")

    product = (
        Product.objects.filter(id=product_id, workspace=job.workspace)
        .select_related("network", "account", "workspace")
        .prefetch_related("media_items", "price_history")
        .first()
    )
    if not product:
        raise ValueError("Product not found in target workspace.")

    draft = None
    draft_id = payload.get("draft_id")
    if draft_id:
        draft = ContentDraft.objects.filter(id=draft_id, workspace=job.workspace).first()

    format_type = str(payload.get("format_type") or "1080x1080")
    if format_type not in SIZES:
        raise ValueError(f"Unsupported format_type: {format_type}")
    preset_key = str(payload.get("preset_key") or "featured_product")
    language = "ta" if str(payload.get("language") or "en") == "ta" else "en"
    disclosure = (
        (draft.affiliate_disclosure if draft and draft.affiliate_disclosure else "")
        or (job.workspace.affiliate_disclosure_ta if language == "ta" else job.workspace.affiliate_disclosure_en)
    )

    brand = _get_brand_kit_dict(job.workspace)
    media_item = _select_authorized_product_media(product)
    has_rights = media_item is not None
    if not has_rights and job.workspace.block_render_without_media_rights:
        raise PermissionError("Workspace policy blocks rendering without authorized product media.")

    _update_progress(str(job.id), worker_id, 20, "downloading_media")

    with tempfile.TemporaryDirectory(prefix="affiliatepilot_img_") as tmp_dir:
        tmp = Path(tmp_dir)
        image_path = _download_authorized_image(media_item.image_url, tmp) if media_item else None
        out_png = tmp / f"render_{job.id}.png"

        _update_progress(str(job.id), worker_id, 45, "rendering_image")
        verified_deal = _is_verified_deal(product)
        bg_config = payload.get("background_config") if isinstance(payload.get("background_config"), dict) else None
        recent_bg_ids = [
            str((a.codec_info or {}).get("background_preset_id") or "")
            for a in MediaAsset.objects.filter(workspace=job.workspace, asset_type=MediaAsset.AssetType.IMAGE).order_by("-created_at")[:8]
            if (a.codec_info or {}).get("background_preset_id")
        ]
        render_info = render_promotional_graphic(
            output_path=out_png,
            format_type=format_type,
            preset_key=preset_key,
            product_title=product.title,
            merchant=product.merchant,
            price_text=product.public_price_display,
            original_price_text=_verified_original_price_text(product),
            disclosure=disclosure,
            has_media_rights=bool(image_path is not None),
            block_without_rights=bool(job.workspace.block_render_without_media_rights),
            product_image_path=image_path,
            brand_name=brand["store_name"],
            brand_primary_color=brand["primary_color"],
            brand_secondary_color=brand["secondary_color"],
            brand_bg_color=brand["background_color"],
            specs=_extract_verified_specs(product, draft, max_items=4),
            is_verified_deal=verified_deal,
            language=language,
            category=product.get_category_display() if hasattr(product, "get_category_display") else product.category,
            background_config=bg_config,
            recent_background_ids=recent_bg_ids,
        )

        _update_progress(str(job.id), worker_id, 75, "uploading_cloudinary")
        folder = f"affiliatepilot/{job.workspace.slug}/images"
        upload_res = upload_media_asset(out_png, resource_type="image", folder=folder)

    bg_meta = render_info.get("background_engine") or {}
    asset = MediaAsset.objects.create(
        workspace=job.workspace,
        product=product,
        asset_type=MediaAsset.AssetType.IMAGE,
        storage_url=upload_res["secure_url"],
        cloudinary_public_id=upload_res["public_id"],
        width=render_info["width"],
        height=render_info["height"],
        codec_info={
            "format": upload_res.get("format") or "png",
            "bytes": upload_res.get("bytes"),
            "preset_key": preset_key,
            "format_type": format_type,
            "language": language,
            "raqm_enabled": render_info["raqm_enabled"],
            "font_diagnostics": render_info.get("font_diagnostics"),
            "header_label": render_info["header_label"],
            "is_verified_deal": render_info["is_verified_deal"],
            **({"background_preset_id": bg_meta.get("preset_id"), "background_preset_label": bg_meta.get("preset_label"), "background_mode": bg_meta.get("mode"), "background_engine": bg_meta} if bg_meta else {}),
        },
        used_text_only_fallback=render_info["used_text_only_fallback"],
        verified_by_ffprobe=False,
    )

    _attach_rendered_asset_to_draft_and_post(
        asset,
        workspace=job.workspace,
        draft_id=str(draft.id) if draft else payload.get("draft_id"),
        scheduled_post_id=payload.get("scheduled_post_id"),
        job=job,
    )

    elapsed = round(time.monotonic() - started, 2)
    return {
        "stage": "completed",
        "progress_pct": 100,
        "media_asset_id": str(asset.id),
        "storage_url": asset.storage_url,
        "cloudinary_public_id": asset.cloudinary_public_id,
        "width": asset.width,
        "height": asset.height,
        "used_text_only_fallback": asset.used_text_only_fallback,
        **({"background_preset_id": bg_meta.get("preset_id"), "background_preset_label": bg_meta.get("preset_label")} if bg_meta else {}),
        "execution_seconds": elapsed,
    }


def execute_video_render(
    *,
    project_id: str | None = None,
    job=None,
    worker_id: str = "video-worker",
) -> dict[str, Any]:
    """Execute vertical 1080x1920 H.264/AAC 30 FPS Reel render.

    Defaults to MUSIC-ONLY tech product showcase mode (zero TTS API calls, zero speech subtitles,
    beat-synchronized scene transitions, smooth zoom/pan/parallax motion, fade-in/out instrumental).
    Legacy narration mode runs ONLY when job payload explicitly sets music_only=False.
    """
    from apps.content.models import MediaAsset, VideoProject
    from apps.media_pipeline.cloudinary_storage import upload_media_asset
    from apps.media_pipeline.media_acquisition import (
        download_and_verify_product_media,
        mark_product_media_required,
        select_authorized_media_item,
    )
    from apps.media_pipeline.cinematic_storyboard import (
        RENDERER_VERSION as CINEMATIC_RENDERER_VERSION,
        render_cinematic_storyboard_layers,
    )
    from apps.media_pipeline.image_renderer import (
        render_reel_storyboard_frames,
        render_tech_showcase_frames,
    )
    from apps.media_pipeline.music_library import (
        resolve_music_mood_to_style,
        select_soundtrack_for_product,
        synthesize_instrumental_wav,
    )
    from apps.media_pipeline.subtitles import build_ass, build_srt
    from apps.media_pipeline.templates_library import resolve_cinematic_template
    from apps.media_pipeline.tts_service import synthesize_narration
    from apps.media_pipeline.video_renderer import (
        LEGACY_RENDERER_VERSION,
        get_ffmpeg_version,
        get_git_commit_sha,
        render_cinematic_layered_reel,
        render_dynamic_reel,
        render_music_showcase_reel,
    )

    started = time.monotonic()
    render_run_id = uuid.uuid4().hex[:12]
    payload = dict(job.payload or {}) if job else {}
    resolved_project_id = project_id or payload.get("project_id")
    if not resolved_project_id:
        raise ValueError("Missing VideoProject project_id for video render.")

    qs = VideoProject.objects.select_related(
        "workspace",
        "product",
        "product__network",
        "product__account",
        "draft",
    ).prefetch_related("product__media_items", "product__price_history")
    if job is not None:
        qs = qs.filter(workspace=job.workspace)
    project = qs.filter(id=resolved_project_id).first()
    if not project:
        raise ValueError("VideoProject not found in workspace.")

    product = project.product
    workspace = project.workspace
    language = "ta" if project.language == "ta" else "en"
    music_only = bool(payload.get("music_only", True))
    preset_key = str(payload.get("preset_key") or "electronics_spotlight")
    animation_style = str(payload.get("animation_style") or "cinematic_zoom")
    requested_music_style = str(payload.get("music_style") or "auto")
    requested_track_id = str(payload.get("music_track_id") or "").strip() or None
    music_volume = max(0.05, min(1.0, float(payload.get("music_volume", 0.75) or 0.75)))
    target_duration = max(15.0, min(25.0, float(payload.get("duration_target_seconds") or project.duration_target_seconds or 20.0)))

    disclosure = (
        (project.draft.affiliate_disclosure if project.draft and project.draft.affiliate_disclosure else "")
        or (workspace.affiliate_disclosure_ta if language == "ta" else workspace.affiliate_disclosure_en)
    )
    brand = _get_brand_kit_dict(workspace)
    media_item, media_diag = select_authorized_media_item(product)
    if not media_item:
        mark_product_media_required(workspace, product, reason=media_diag.get("reason", "Missing authorized product media."), source="worker")
        if workspace.block_render_without_media_rights or payload.get("require_authorized_media", True):
            project.render_status = VideoProject.RenderStatus.FAILED
            project.error_reason = f"Media Required: {media_diag.get('reason', 'Missing authorized product media.')}"
            project.save(update_fields=["render_status", "error_reason", "updated_at"])
            raise PermissionError(project.error_reason)

    project.render_status = VideoProject.RenderStatus.RENDERING
    project.error_reason = ""
    project.save(update_fields=["render_status", "error_reason", "updated_at"])

    job_id_str = str(job.id) if job else None

    try:
        with tempfile.TemporaryDirectory(prefix="affiliatepilot_reel_") as tmp_dir:
            tmp = Path(tmp_dir)
            _update_progress(job_id_str, worker_id, 15, "downloading_media")
            
            image_path = _download_authorized_image(media_item.image_url, tmp) if media_item else None
            authorized_image_paths: list[Path] = []
            if image_path:
                authorized_image_paths.append(image_path)
            # Support real multi-angle shots when additional authorized product photos exist
            if media_item and hasattr(product, "media_items"):
                for extra_mi in product.media_items.all().order_by("created_at"):
                    if len(authorized_image_paths) >= 4:
                        break
                    if str(getattr(extra_mi, "id", "")) == str(getattr(media_item, "id", "")):
                        continue
                    extra_rights = str(getattr(extra_mi, "rights_status", "") or "").lower()
                    extra_url = str(getattr(extra_mi, "image_url", "") or "").strip()
                    if extra_rights in ("authorized", "licensed", "user_owned") and extra_url:
                        dl = _download_authorized_image(extra_url, tmp)
                        if dl and dl not in authorized_image_paths:
                            authorized_image_paths.append(dl)
            closeup_path = None
            shadow_path = None
            if image_path and getattr(media_item, "allow_modification", False):
                try:
                    from apps.media_pipeline.media_acquisition import build_product_visual_derivatives
                    derivatives = build_product_visual_derivatives(image_path, tmp, allow_modification=True)
                    closeup_path = Path(derivatives["closeup_path"]) if derivatives.get("closeup_path") else image_path
                    shadow_path = Path(derivatives["shadow_path"]) if derivatives.get("shadow_path") else None
                    if derivatives.get("cutout_path"):
                        cutout_p = Path(derivatives["cutout_path"])
                        image_path = cutout_p
                        if authorized_image_paths:
                            authorized_image_paths[0] = cutout_p
                except Exception as exc:
                    logger.warning("worker.media.derivatives_failed detail=%s", exc)

            if music_only:
                # --------------------------------------------------------------
                # MUSIC-ONLY CINEMATIC TECH PRODUCT SHOWCASE (layered RGBA compositor)
                # --------------------------------------------------------------
                _update_progress(job_id_str, worker_id, 30, "selecting_soundtrack")
                uploaded_assets = list(
                    MediaAsset.objects.filter(
                        workspace=workspace,
                        asset_type=MediaAsset.AssetType.AUDIO,
                    ).order_by("-created_at")[:50]
                )
                uploaded_tracks = []
                for ua in uploaded_assets:
                    ci = ua.codec_info or {}
                    if ci.get("kind") != "music_track":
                        continue
                    uploaded_tracks.append(
                        {
                            "id": str(ua.id),
                            "title": ci.get("title") or "Workspace Track",
                            "style": ci.get("style") or "upbeat_tech",
                            "bpm": ci.get("bpm"),
                            "storage_url": ua.storage_url,
                            "license_type": ci.get("license_type") or "",
                            "rights_source": ci.get("rights_source") or "",
                            "commercial_use_allowed": bool(ci.get("commercial_use_allowed")),
                        }
                    )

                last_video = (
                    MediaAsset.objects.filter(
                        workspace=workspace,
                        asset_type=MediaAsset.AssetType.VIDEO,
                    )
                    .exclude(codec_info={})
                    .order_by("-created_at")
                    .first()
                )
                last_used_track_id = (
                    str((last_video.codec_info or {}).get("music_track_id") or "").strip() or None
                    if last_video
                    else None
                )

                # Support music mood resolution
                resolved_style = resolve_music_mood_to_style(payload.get("music_mood") or requested_music_style)
                selected_track = select_soundtrack_for_product(
                    category=product.category,
                    requested_style=resolved_style,
                    requested_track_id=requested_track_id,
                    uploaded_tracks=uploaded_tracks,
                    last_used_track_id=last_used_track_id,
                )

                audio_path: Path | None = None
                if selected_track.get("source") == "uploaded_licensed" and selected_track.get("storage_url"):
                    audio_path = _download_authorized_audio(str(selected_track["storage_url"]), tmp)
                if audio_path is None:
                    synth_id = (
                        str(selected_track["id"])
                        if str(selected_track.get("id", "")).startswith("builtin:")
                        else select_soundtrack_for_product(
                            category=product.category,
                            requested_style=selected_track.get("style") or resolved_style,
                            last_used_track_id=last_used_track_id,
                        )["id"]
                    )
                    synth_out = tmp / "instrumental.wav"
                    synth_info = synthesize_instrumental_wav(
                        track_id=synth_id,
                        duration_seconds=target_duration,
                        output_path=synth_out,
                    )
                    audio_path = synth_out
                    selected_track = {
                        **selected_track,
                        "id": synth_info["track_id"],
                        "title": synth_info["title"],
                        "style": synth_info["style"],
                        "bpm": synth_info["bpm"],
                        "source": "builtin_original",
                    }

                use_cinematic_layers = bool(
                    payload.get("layered_composition") is True
                    or payload.get("template_id")
                    or payload.get("renderer_version") == CINEMATIC_RENDERER_VERSION
                )
                ffmpeg_version = get_ffmpeg_version()
                git_commit_sha = get_git_commit_sha()
                mp4_path = tmp / f"reel_{project.id}_{render_run_id}.mp4"
                if use_cinematic_layers:
                    _update_progress(job_id_str, worker_id, 50, "rendering_cinematic_layers")
                    from apps.media_pipeline.templates_library import (
                        resolve_cinematic_template,
                        resolve_graphic_to_video_template,
                    )
                    from apps.media_pipeline.motion_engine import (
                        normalize_motion_config,
                        resolve_motion_style,
                        select_motion_style,
                    )

                    graphic_tpl_key = str(
                        payload.get("graphic_template_id")
                        or preset_key
                        or payload.get("template_id")
                        or "cinematic_tech"
                    )
                    resolved_graphic_tpl = resolve_graphic_to_video_template(
                        preset_key=graphic_tpl_key,
                        template_id=str(payload.get("template_id") or "") or None,
                    )
                    resolved_tpl = resolve_cinematic_template(
                        str(payload.get("template_id") or resolved_graphic_tpl.get("cinematic_template_id") or preset_key or "cinematic_tech_reveal")
                    )
                    template_id = str(resolved_tpl["id"])
                    bg_config = payload.get("background_config") if isinstance(payload.get("background_config"), dict) else None
                    recent_videos_qs = list(
                        MediaAsset.objects.filter(workspace=workspace, asset_type=MediaAsset.AssetType.VIDEO).order_by("-created_at")[:10]
                    )
                    recent_bg_ids = [
                        str((v.codec_info or {}).get("background_preset_id") or "")
                        for v in recent_videos_qs
                        if (v.codec_info or {}).get("background_preset_id")
                    ]
                    recent_motion_ids = [
                        str((v.codec_info or {}).get("motion_style") or (v.codec_info or {}).get("animation_style") or "")
                        for v in recent_videos_qs
                        if (v.codec_info or {}).get("motion_style") or (v.codec_info or {}).get("animation_style")
                    ]
                    raw_motion_cfg = payload.get("motion_config") if isinstance(payload.get("motion_config"), dict) else None
                    motion_cfg = normalize_motion_config(raw_motion_cfg) if raw_motion_cfg else {
                        "mode": "manual",
                        "style": animation_style,
                        "speed": 1.0,
                        "intensity": 0.75,
                    }
                    if motion_cfg["mode"] == "auto":
                        picked_motion = select_motion_style(
                            category=product.category,
                            recent_styles=recent_motion_ids[:8],
                        )
                        motion_style_id = str(picked_motion["id"])
                    elif motion_cfg["mode"] == "random":
                        picked_motion = select_motion_style(
                            category=product.category,
                            recent_styles=recent_motion_ids[:8],
                            randomize=True,
                        )
                        motion_style_id = str(picked_motion["id"])
                    else:
                        motion_style_id = str(resolve_motion_style(motion_cfg.get("style") or animation_style)["id"])
                    motion_cfg["style"] = motion_style_id
                    animation_style = motion_style_id

                    brand_logo_path = (
                        _download_authorized_image(brand["logo_url"], tmp)
                        if brand.get("logo_url")
                        else None
                    )

                    storyboard = render_cinematic_storyboard_layers(
                        output_dir=tmp / f"cinematic_layers_{render_run_id}",
                        template_id=template_id,
                        preset_key=resolved_graphic_tpl["id"],
                        product_title=product.title,
                        merchant=product.merchant,
                        price_text=product.public_price_display,
                        original_price_text=_verified_original_price_text(product),
                        disclosure=disclosure,
                        has_media_rights=bool(image_path is not None or authorized_image_paths),
                        block_without_rights=bool(workspace.block_render_without_media_rights),
                        product_image_path=image_path,
                        product_closeup_path=closeup_path,
                        product_shadow_path=shadow_path,
                        product_image_paths=authorized_image_paths,
                        motion_style=motion_style_id,
                        font_path=_resolve_worker_font_path("ta"),
                        brand_name=brand["store_name"],
                        brand_logo_path=brand_logo_path,
                        brand_primary_color=payload.get("brand_primary_color") or brand["primary_color"],
                        brand_secondary_color=brand["secondary_color"],
                        brand_bg_color=brand["background_color"],
                        specs=_extract_verified_specs(product, project.draft, max_items=5),
                        is_verified_deal=_is_verified_deal(product),
                        language=language,
                        category=product.get_category_display() if hasattr(product, "get_category_display") else product.category,
                        scene_overrides=payload.get("scene_overrides"),
                        background_config=bg_config,
                        recent_background_ids=recent_bg_ids,
                    )

                    _update_progress(job_id_str, worker_id, 72, "rendering_layered_video")
                    probe = render_cinematic_layered_reel(
                        scene_layers=storyboard["scenes"],
                        music_audio_path=audio_path,
                        output_mp4_path=mp4_path,
                        total_duration=target_duration,
                        bpm=int(selected_track.get("bpm") or 120),
                        animation_style=motion_style_id,
                        music_volume=music_volume,
                        motion_config=motion_cfg,
                    )
                    renderer_version = str(storyboard.get("renderer_version") or CINEMATIC_RENDERER_VERSION)
                    template_label = str(storyboard.get("template_label") or resolved_graphic_tpl.get("label") or resolved_tpl.get("label") or "")
                    template_geometry = str(storyboard.get("template_geometry") or resolved_graphic_tpl.get("geometry") or resolved_tpl.get("geometry") or "")
                    graphic_template_id = str(storyboard.get("graphic_template_id") or resolved_graphic_tpl["id"])
                    layer_hashes = storyboard.get("layer_hashes") or {}
                    bg_engine_meta = storyboard.get("background_engine") or {}
                    motion_engine_meta = {
                        "motion_style": motion_style_id,
                        "motion_mode": motion_cfg["mode"],
                        "motion_speed": motion_cfg["speed"],
                        "motion_intensity": motion_cfg["intensity"],
                        "motion_composition": storyboard.get("motion_composition"),
                        "multi_angle_count": storyboard.get("multi_angle_count", len(authorized_image_paths)),
                        "verified_counters_count": storyboard.get("verified_counters_count", 0),
                    }
                else:
                    _update_progress(job_id_str, worker_id, 50, "rendering_storyboard_frames")
                    storyboard = render_tech_showcase_frames(
                        output_dir=tmp / f"showcase_frames_{render_run_id}",
                        preset_key=preset_key,
                        product_title=product.title,
                        merchant=product.merchant,
                        price_text=product.public_price_display,
                        disclosure=disclosure,
                        has_media_rights=bool(image_path is not None),
                        product_image_path=image_path,
                        brand_name=brand["store_name"],
                        specs=_extract_verified_specs(product, project.draft, max_items=4),
                        language=language,
                        category=product.get_category_display() if hasattr(product, "get_category_display") else product.category,
                    )

                    _update_progress(job_id_str, worker_id, 72, "rendering_showcase_reel")
                    probe = render_music_showcase_reel(
                        scene_paths=[s["path"] for s in storyboard["scenes"]],
                        music_audio_path=audio_path,
                        output_mp4_path=mp4_path,
                        total_duration=target_duration,
                        bpm=int(selected_track.get("bpm") or 120),
                        animation_style=animation_style,
                        music_volume=music_volume,
                    )
                    renderer_version = LEGACY_RENDERER_VERSION
                    graphic_template_id = preset_key
                    template_label = ""
                    template_geometry = ""
                    layer_hashes = {}
                    bg_engine_meta = {}
                    motion_engine_meta = {}

                srt_text = ""
                ass_text = ""
                normalized_script = ""
                extra_codec_info = {
                    "music_only": True,
                    "tts_skipped": True,
                    "subtitles_burned": False,
                    "music_style": selected_track.get("style"),
                    "music_track_id": selected_track.get("id"),
                    "music_track_title": selected_track.get("title"),
                    "music_source": selected_track.get("source"),
                    "music_volume": music_volume,
                    "bpm": selected_track.get("bpm"),
                    "animation_style": animation_style,
                    **motion_engine_meta,
                    "renderer_version": probe.get("renderer_version") or renderer_version,
                    "template_id": storyboard.get("template_id"),
                    "graphic_template_id": graphic_template_id,
                    "template_label": template_label,
                    "template_geometry": template_geometry,
                    "layered_composition": use_cinematic_layers,
                    "has_transitions": bool(probe.get("has_transitions")),
                    "beat_synced": bool(probe.get("beat_synced")),
                    "ffmpeg_version": probe.get("ffmpeg_version") or ffmpeg_version,
                    "git_commit_sha": probe.get("git_commit_sha") or git_commit_sha,
                    "render_run_id": render_run_id,
                    "layer_hashes": layer_hashes,
                    **(
                        {
                            "background_preset_id": bg_engine_meta.get("preset_id"),
                            "background_preset_label": bg_engine_meta.get("preset_label"),
                            "background_mode": bg_engine_meta.get("mode"),
                            "background_primary_color": bg_engine_meta.get("primary_color"),
                            "background_secondary_color": bg_engine_meta.get("secondary_color"),
                            "background_gradient_intensity": bg_engine_meta.get("gradient_intensity"),
                            "background_spotlight_position": bg_engine_meta.get("spotlight_position"),
                            "background_blur": bg_engine_meta.get("bg_blur"),
                            "background_is_light": bg_engine_meta.get("is_light"),
                            "scene_background_ids": bg_engine_meta.get("scene_background_ids"),
                        }
                        if bg_engine_meta
                        else {}
                    ),
                    "structure": storyboard.get("structure"),
                    **(
                        {"ugc_prompt_spec": payload["ugc_prompt_spec"]}
                        if payload.get("ugc_prompt_spec")
                        else {}
                    ),
                }
            else:
                # --------------------------------------------------------------
                # LEGACY NARRATION MODE (explicit opt-in music_only=False)
                # --------------------------------------------------------------
                _update_progress(job_id_str, worker_id, 30, "synthesizing_tts")
                audio_path = tmp / "narration.mp3"
                tts_info = synthesize_narration(
                    script=project.narration_script,
                    language=language,
                    voice_name=project.voice_name,
                    output_audio_path=audio_path,
                )
                actual_duration = float(tts_info["duration_seconds"])
                normalized_script = tts_info["normalized_script"]

                _update_progress(job_id_str, worker_id, 45, "generating_subtitles")
                srt_text = build_srt(normalized_script, actual_duration, language=language)
                ass_text = build_ass(normalized_script, actual_duration, language=language)
                ass_path = tmp / "captions.ass"
                ass_path.write_text(ass_text, encoding="utf-8")

                _update_progress(job_id_str, worker_id, 55, "rendering_storyboard")
                storyboard = render_reel_storyboard_frames(
                    output_dir=tmp / "scenes",
                    preset_key=preset_key,
                    product_title=product.title,
                    merchant=product.merchant,
                    price_text=product.public_price_display,
                    original_price_text=_verified_original_price_text(product),
                    disclosure=disclosure,
                    has_media_rights=bool(image_path is not None),
                    block_without_rights=bool(workspace.block_render_without_media_rights),
                    product_image_path=image_path,
                    brand_name=brand["store_name"],
                    brand_primary_color=brand["primary_color"],
                    brand_secondary_color=brand["secondary_color"],
                    brand_bg_color=brand["background_color"],
                    specs=_extract_verified_specs(product, project.draft, max_items=6),
                    is_verified_deal=_is_verified_deal(product),
                    language=language,
                    category=product.get_category_display() if hasattr(product, "get_category_display") else product.category,
                )
                scene_paths = [s["path"] for s in storyboard["scenes"]]

                _update_progress(job_id_str, worker_id, 70, "rendering_video")
                mp4_path = tmp / f"reel_{project.id}.mp4"
                probe = render_dynamic_reel(
                    scene_paths=scene_paths,
                    narration_audio_path=audio_path,
                    ass_subtitle_path=ass_path,
                    output_mp4_path=mp4_path,
                    total_duration=actual_duration,
                    fonts_dir=_resolve_worker_fonts_dir(),
                )
                extra_codec_info = {
                    "music_only": False,
                    "tts_skipped": False,
                    "subtitles_burned": True,
                    "voice_name": project.voice_name,
                    "tts_provider": tts_info["provider"],
                    "narration_duration_seconds": actual_duration,
                    "renderer_version": "legacy_narrated_v1",
                    "layered_composition": False,
                    "render_run_id": render_run_id,
                    "ffmpeg_version": get_ffmpeg_version(),
                    "git_commit_sha": get_git_commit_sha(),
                }

            _update_progress(job_id_str, worker_id, 88, "uploading_cloudinary")
            folder = f"affiliatepilot/{workspace.slug}/reels"
            upload_res = upload_media_asset(mp4_path, resource_type="video", folder=folder)

        asset = MediaAsset.objects.create(
            workspace=workspace,
            product=product,
            asset_type=MediaAsset.AssetType.VIDEO,
            storage_url=upload_res["secure_url"],
            cloudinary_public_id=upload_res["public_id"],
            width=probe["width"],
            height=probe["height"],
            duration_seconds=probe["duration_seconds"],
            codec_info={
                **probe,
                **extra_codec_info,
                "language": language,
                "scene_count": storyboard["scene_count"],
                "font_diagnostics": storyboard.get("font_diagnostics"),
                "format": upload_res.get("format") or "mp4",
            },
            used_text_only_fallback=storyboard["used_text_only_fallback"],
            verified_by_ffprobe=True,
        )

        project.normalized_script = normalized_script
        project.srt_content = srt_text
        project.ass_content = ass_text
        project.video_asset = asset
        project.render_status = VideoProject.RenderStatus.COMPLETED
        project.error_reason = ""
        project.save(
            update_fields=[
                "normalized_script",
                "srt_content",
                "ass_content",
                "video_asset",
                "render_status",
                "error_reason",
                "updated_at",
            ]
        )

        _attach_rendered_asset_to_draft_and_post(
            asset,
            workspace=workspace,
            draft_id=str(project.draft_id) if project.draft_id else payload.get("draft_id"),
            scheduled_post_id=payload.get("scheduled_post_id"),
            job=job,
        )

        elapsed = round(time.monotonic() - started, 2)
        return {
            "stage": "completed",
            "progress_pct": 100,
            "project_id": str(project.id),
            "media_asset_id": str(asset.id),
            "storage_url": asset.storage_url,
            "cloudinary_public_id": asset.cloudinary_public_id,
            "width": asset.width,
            "height": asset.height,
            "duration_seconds": asset.duration_seconds,
            "music_only": music_only,
            "verified_by_ffprobe": True,
            "used_text_only_fallback": asset.used_text_only_fallback,
            "renderer_version": extra_codec_info.get("renderer_version"),
            "template_id": extra_codec_info.get("template_id"),
            "graphic_template_id": extra_codec_info.get("graphic_template_id"),
            "template_label": extra_codec_info.get("template_label"),
            "template_geometry": extra_codec_info.get("template_geometry"),
            "layered_composition": extra_codec_info.get("layered_composition"),
            "has_transitions": extra_codec_info.get("has_transitions"),
            "music_track_id": extra_codec_info.get("music_track_id"),
            "music_track_title": extra_codec_info.get("music_track_title"),
            "animation_style": extra_codec_info.get("animation_style"),
            "motion_style": extra_codec_info.get("motion_style"),
            "motion_mode": extra_codec_info.get("motion_mode"),
            "motion_speed": extra_codec_info.get("motion_speed"),
            "motion_intensity": extra_codec_info.get("motion_intensity"),
            "multi_angle_count": extra_codec_info.get("multi_angle_count"),
            "verified_counters_count": extra_codec_info.get("verified_counters_count"),
            "ffmpeg_version": extra_codec_info.get("ffmpeg_version"),
            "git_commit_sha": extra_codec_info.get("git_commit_sha"),
            "render_run_id": extra_codec_info.get("render_run_id"),
            "layer_hashes": extra_codec_info.get("layer_hashes"),
            "background_preset_id": extra_codec_info.get("background_preset_id"),
            "background_preset_label": extra_codec_info.get("background_preset_label"),
            "background_mode": extra_codec_info.get("background_mode"),
            "scene_background_ids": extra_codec_info.get("scene_background_ids"),
            "execution_seconds": elapsed,
        }
    except Exception as exc:
        from apps.core.security import sanitize_error_message

        project.render_status = VideoProject.RenderStatus.FAILED
        project.error_reason = sanitize_error_message(str(exc))
        project.save(update_fields=["render_status", "error_reason", "updated_at"])
        raise


def _collect_organic_v2_context(workspace, exclude_post_id=None) -> dict:
    """Gather recent stock asset IDs, last music track ID, and authorized workspace MediaAssets."""
    from apps.automation.models import OrganicContentPost
    from apps.content.models import MediaAsset

    recent_qs = OrganicContentPost.objects.filter(workspace=workspace).order_by("-updated_at")
    if exclude_post_id is not None:
        recent_qs = recent_qs.exclude(id=exclude_post_id)

    recent_asset_ids: set[str] = set()
    last_used_track_id: str | None = None
    for diag in recent_qs.values_list("diagnostics", flat=True)[:12]:
        if not isinstance(diag, dict):
            continue
        v2_media = diag.get("v2_media")
        if isinstance(v2_media, dict):
            for aid in v2_media.get("used_asset_ids") or []:
                s = str(aid or "").strip()
                if s:
                    recent_asset_ids.add(s)
        if last_used_track_id is None:
            v2_audio = diag.get("v2_audio")
            if isinstance(v2_audio, dict) and v2_audio.get("music_track_id"):
                last_used_track_id = str(v2_audio["music_track_id"]).strip() or None

    authorized_assets: list[dict] = []
    media_qs = (
        MediaAsset.objects.filter(
            workspace=workspace,
            asset_type__in=[MediaAsset.AssetType.IMAGE, MediaAsset.AssetType.VIDEO],
        )
        .exclude(storage_url="")
        .order_by("-created_at")[:30]
    )
    for asset in media_qs:
        info = asset.codec_info if isinstance(asset.codec_info, dict) else {}
        rights_status = str(info.get("rights_status") or "").strip().lower()
        allowed = bool(
            info.get("commercial_use_allowed")
            or rights_status in ("authorized", "licensed", "user_owned")
        )
        if not allowed:
            continue
        url = str(asset.storage_url or "").strip()
        if not url.startswith("https://"):
            continue
        authorized_assets.append(
            {
                "id": f"workspace:{asset.id}",
                "asset_id": f"workspace:{asset.id}",
                "kind": "video" if asset.asset_type == MediaAsset.AssetType.VIDEO else "image",
                "url": url,
                "source_page_url": str(info.get("source_page_url") or url),
                "width": asset.width or 1080,
                "height": asset.height or (1920 if asset.asset_type == MediaAsset.AssetType.VIDEO else 1350),
                "duration_seconds": asset.duration_seconds,
                "title": str(info.get("title") or info.get("alt") or ""),
                "keywords": info.get("keywords") or info.get("tags") or [],
                "tags": info.get("tags") or info.get("keywords") or [],
                "source": "workspace_authorized",
                "license": str(info.get("license") or "workspace_authorized"),
                "license_url": str(info.get("license_url") or ""),
                "commercial_use_allowed": True,
                "attribution": str(info.get("attribution") or workspace.name or "Workspace Media"),
            }
        )
    authorized_assets.sort(key=lambda a: 1 if "cloudinary.com" in a["url"].lower() else 0, reverse=True)
    return {
        "recent_asset_ids": recent_asset_ids,
        "last_used_track_id": last_used_track_id,
        "workspace_authorized_assets": authorized_assets,
    }


def _merge_post_diagnostics_atomic(post, updates: dict) -> dict:
    """Merge V2 metadata into OrganicContentPost.diagnostics without clobbering notifications or media_history."""
    from django.db import transaction
    from apps.automation.models import OrganicContentPost

    with transaction.atomic():
        locked = (
            OrganicContentPost.objects.select_for_update()
            .filter(pk=post.pk)
            .first()
        )
        base = dict(locked.diagnostics) if (locked and isinstance(locked.diagnostics, dict)) else {}
        if isinstance(post.diagnostics, dict):
            # Preserve any existing notifications/media_history keys present in DB first.
            merged = dict(post.diagnostics)
            for k, v in base.items():
                merged[k] = v
        else:
            merged = base
        for key, value in updates.items():
            merged[key] = value
        if locked is not None:
            locked.diagnostics = merged
            locked.save(update_fields=["diagnostics", "updated_at"])
        post.diagnostics = merged
        return merged


class StaleGenerationSupersededError(RuntimeError):
    """Raised when a newer organic regeneration job exists so an older worker never overwrites newer state."""


def _assert_latest_organic_generation(job, post) -> int | None:
    """Verify job has not been superseded by a newer organic generation; raise StaleGenerationSupersededError if stale."""
    from apps.automation.queue import (
        _get_job_generation_number,
        find_newer_organic_job,
    )

    newer = find_newer_organic_job(job)
    if newer is not None:
        raise StaleGenerationSupersededError(
            f"Organic job {job.id} superseded by newer generation job {newer.id}."
        )
    job_gen = _get_job_generation_number(job.payload if job else {})
    post_diag = post.diagnostics if isinstance(post.diagnostics, dict) else {}
    raw_post_regen = post_diag.get("regeneration_count")
    try:
        post_regen = int(raw_post_regen) if raw_post_regen is not None else 0
    except (TypeError, ValueError):
        post_regen = 0
    expected_gen = job_gen if job_gen is not None else 0
    if post_regen > expected_gen:
        raise StaleGenerationSupersededError(
            f"Organic job {job.id} (generation={expected_gen}) superseded by post regeneration #{post_regen}."
        )
    return job_gen


def _execute_organic_render_job(job, worker_id: str) -> dict:
    """Render an independent OrganicContentPost via centralized renderer selection (default V3) & upload to Cloudinary."""
    import tempfile
    from pathlib import Path
    from datetime import datetime, timedelta, timezone as dt_timezone
    from django.db import transaction
    from apps.automation.models import OrganicContentConfig, OrganicContentPost
    from apps.automation.organic_planner import evaluate_organic_quality_gate
    from apps.automation.organic_service import ensure_effective_organic_preferences, normalize_organic_preferences
    from apps.automation.renderer_selection import (
        ORGANIC_RENDERER_V1,
        ORGANIC_RENDERER_V2,
        ORGANIC_RENDERER_V3,
        resolve_organic_renderer_selection,
    )
    from apps.automation.queue import (
        classify_failure,
        defer_job_for_provider,
        defer_job_for_quota,
    )
    from apps.media_pipeline.cloudinary_storage import upload_media_asset
    from apps.media_pipeline.image_renderer import check_raqm_support
    from apps.media_pipeline.organic_renderer import (
        render_organic_carousel_jpegs,
        render_organic_reel_mp4,
        render_organic_slide_jpeg,
    )
    from apps.media_pipeline.organic_renderer_v2 import (
        RENDERER_VERSION_V2,
        render_organic_carousel_v2,
        render_organic_reel_v2,
    )
    from apps.media_pipeline.organic_renderer_v3 import (
        RENDERER_VERSION_V3,
        render_organic_carousel_v3,
        render_organic_reel_v3,
    )

    payload = job.payload or {}
    post_id = payload.get("organic_post_id")
    if not post_id:
        raise ValueError("Organic render job missing payload.organic_post_id.")
    post = OrganicContentPost.objects.filter(id=post_id, workspace=job.workspace).first()
    if not post:
        raise ValueError(f"OrganicContentPost {post_id} not found.")

    job_generation = _assert_latest_organic_generation(job, post)

    cfg = OrganicContentConfig.objects.filter(workspace=job.workspace).first()
    brand_name = cfg.brand_name if cfg else "ISMAA"
    ig_handle = cfg.instagram_handle if cfg else "ismaa_products24l7"
    prefs = (
        ensure_effective_organic_preferences(cfg, persist=True)
        if cfg
        else normalize_organic_preferences(payload.get("rendering_preferences"))
    )
    selection = resolve_organic_renderer_selection(config=cfg, preferences=prefs, payload=payload)
    requested_renderer = selection["requested_renderer_version"]
    target_executed = selection["executed_renderer_version"]
    retry_reason = str(payload.get("retry_reason") or ("regeneration" if payload.get("regenerate") else ""))

    post.status = OrganicContentPost.Status.RENDERING
    post.failure_classification = ""
    post.next_eligible_at = None
    post.save(update_fields=["status", "failure_classification", "next_eligible_at", "updated_at"])

    v2_ctx = _collect_organic_v2_context(job.workspace, exclude_post_id=post.id)
    slides_input = list(post.script_slides or [])
    if not slides_input:
        slides_input = [{"heading": post.topic_title, "body": post.hook, "voiceover_text": post.hook}]
    style_id = str(
        payload.get("design_style")
        or (slides_input[0].get("design_style") if isinstance(slides_input[0], dict) else "")
        or "obsidian_editorial"
    )
    existing_diag = post.diagnostics if isinstance(post.diagnostics, dict) else {}
    existing_v2_media = existing_diag.get("v2_media") if isinstance(existing_diag.get("v2_media"), dict) else {}
    saved_selections = (
        None
        if payload.get("regenerate")
        else (existing_diag.get("scene_selections") or existing_v2_media.get("scene_selections") or None)
    )

    started = time.monotonic()
    v2_quality: dict = {}
    v2_media_diag: dict = {}
    v2_audio_diag: dict = {}
    renderer_version = target_executed
    urls: list[str] = []
    media_format = "jpeg"
    width, height = 1080, 1350
    duration_seconds = None
    audio_verified: bool | None = None
    subtitle_verified: bool | None = None
    sub_diag: dict = {}

    try:
        with tempfile.TemporaryDirectory(prefix="organic_render_") as tmp_dir:
            tmp = Path(tmp_dir)

            if requested_renderer == ORGANIC_RENDERER_V1:
                renderer_version = ORGANIC_RENDERER_V1
                if post.content_format == OrganicContentPost.Format.REEL:
                    rendered_v1 = render_organic_reel_mp4(
                        slides=slides_input,
                        output_path=tmp / "organic_reel_v1.mp4",
                        category=post.category,
                        brand_name=brand_name,
                        instagram_handle=ig_handle,
                    )
                    uploaded = upload_media_asset(
                        rendered_v1["path"],
                        resource_type="video",
                        folder="affiliatepilot/organic",
                    )
                    urls = [uploaded["secure_url"]]
                    media_format = "mp4"
                    width, height = 1080, 1920
                    duration_seconds = rendered_v1.get("duration_seconds")
                elif post.content_format == OrganicContentPost.Format.CAROUSEL:
                    v1_slides = render_organic_carousel_jpegs(
                        slides=slides_input,
                        output_dir=tmp / "slides_v1",
                        category=post.category,
                        brand_name=brand_name,
                        instagram_handle=ig_handle,
                    )
                    for item in v1_slides:
                        uploaded = upload_media_asset(
                            item["path"],
                            resource_type="image",
                            folder="affiliatepilot/organic",
                        )
                        urls.append(uploaded["secure_url"])
                else:
                    v1_single = render_organic_slide_jpeg(
                        slide=slides_input[0],
                        output_path=tmp / "single_v1.jpg",
                        category=post.category,
                        brand_name=brand_name,
                        instagram_handle=ig_handle,
                    )
                    uploaded = upload_media_asset(
                        v1_single["path"],
                        resource_type="image",
                        folder="affiliatepilot/organic",
                    )
                    urls = [uploaded["secure_url"]]
            else:
                use_v3 = requested_renderer != ORGANIC_RENDERER_V2
                reel_fn = render_organic_reel_v3 if use_v3 else render_organic_reel_v2
                carousel_fn = render_organic_carousel_v3 if use_v3 else render_organic_carousel_v2
                default_exec = RENDERER_VERSION_V3 if use_v3 else RENDERER_VERSION_V2

                if post.content_format == OrganicContentPost.Format.REEL:
                    out_file = tmp / ("organic_reel_v3.mp4" if use_v3 else "organic_reel_v2.mp4")
                    rendered = reel_fn(
                        slides=slides_input,
                        output_path=out_file,
                        category=post.category,
                        topic_key=post.topic_key or "general",
                        topic_title=post.topic_title or "",
                        language=post.language or "en",
                        style_id=style_id,
                        brand_name=brand_name,
                        instagram_handle=ig_handle,
                        hook_text=post.hook or post.topic_title,
                        cta_text=post.cta_text or "",
                        workspace_authorized_assets=v2_ctx["workspace_authorized_assets"],
                        recent_asset_ids=v2_ctx["recent_asset_ids"],
                        saved_scene_selections=saved_selections,
                        workspace_id=str(job.workspace_id),
                        post_id=str(post.id),
                        last_used_track_id=v2_ctx["last_used_track_id"],
                        voice_mode=str(payload.get("voice_mode") or prefs.get("voice_mode") or "voiceover"),
                        voice_gender=str(payload.get("voice_gender") or prefs.get("voice_gender") or "female"),
                        voice_speed=float(payload.get("voice_speed") or prefs.get("voice_speed") or 1.0),
                        reel_duration_target_seconds=float(
                            payload.get("reel_duration_target_seconds")
                            or prefs.get("reel_duration_target_seconds")
                            or 22
                        ),
                        require_real_visuals=True,
                    )
                    v2_quality = dict(rendered.get("quality") or {})
                    v2_media_diag = dict(rendered.get("visuals") or {})
                    sub_diag = dict(rendered.get("subtitles") or v2_quality.get("subtitle_validation") or {})
                    v2_audio_diag = {
                        "tts": dict(rendered.get("tts") or {}),
                        "mix": dict(rendered.get("audio_mix") or {}),
                        "music_track_id": (rendered.get("audio_mix") or {}).get("music_track_id"),
                        "subtitles": sub_diag,
                    }
                    renderer_version = str(rendered.get("renderer_version") or default_exec)
                    style_id = str(rendered.get("style_id") or style_id)
                    audio_verified = rendered.get("audio_verified")
                    if audio_verified is None and "audio_verified" in v2_quality:
                        audio_verified = bool(v2_quality.get("audio_verified"))
                    subtitle_verified = rendered.get("subtitle_verified")
                    if subtitle_verified is None and "subtitle_verified" in v2_quality:
                        subtitle_verified = bool(v2_quality.get("subtitle_verified"))

                    uploaded = upload_media_asset(
                        rendered["path"],
                        resource_type="video",
                        folder="affiliatepilot/organic",
                    )
                    urls = [uploaded["secure_url"]]
                    media_format = "mp4"
                    width, height = 1080, 1920
                    duration_seconds = rendered.get("duration_seconds")
                elif post.content_format == OrganicContentPost.Format.CAROUSEL:
                    rendered_car = carousel_fn(
                        slides=slides_input,
                        output_dir=tmp / "slides_out",
                        category=post.category,
                        topic_key=post.topic_key or "general",
                        topic_title=post.topic_title or "",
                        language=post.language or "en",
                        style_id=style_id,
                        brand_name=brand_name,
                        instagram_handle=ig_handle,
                        workspace_authorized_assets=v2_ctx["workspace_authorized_assets"],
                        recent_asset_ids=v2_ctx["recent_asset_ids"],
                        saved_scene_selections=saved_selections,
                        workspace_id=str(job.workspace_id),
                        post_id=str(post.id),
                        require_real_visuals=True,
                    )
                    v2_quality = dict(rendered_car.get("quality") or {})
                    v2_media_diag = dict(rendered_car.get("visuals") or {})
                    renderer_version = str(rendered_car.get("renderer_version") or default_exec)
                    style_id = str(rendered_car.get("style_id") or style_id)
                    for item in rendered_car.get("slides") or []:
                        uploaded = upload_media_asset(
                            item["path"],
                            resource_type="image",
                            folder="affiliatepilot/organic",
                        )
                        urls.append(uploaded["secure_url"])
                else:
                    single_slide = slides_input[0]
                    rendered_img = carousel_fn(
                        slides=[single_slide],
                        output_dir=tmp / "single_out",
                        category=post.category,
                        topic_key=post.topic_key or "general",
                        topic_title=post.topic_title or "",
                        language=post.language or "en",
                        style_id=style_id,
                        brand_name=brand_name,
                        instagram_handle=ig_handle,
                        workspace_authorized_assets=v2_ctx["workspace_authorized_assets"],
                        recent_asset_ids=v2_ctx["recent_asset_ids"],
                        saved_scene_selections=saved_selections,
                        workspace_id=str(job.workspace_id),
                        post_id=str(post.id),
                        require_real_visuals=True,
                    )
                    v2_quality = dict(rendered_img.get("quality") or {})
                    v2_media_diag = dict(rendered_img.get("visuals") or {})
                    renderer_version = str(rendered_img.get("renderer_version") or default_exec)
                    style_id = str(rendered_img.get("style_id") or style_id)
                    first_slide = (rendered_img.get("slides") or [None])[0]
                    if not first_slide:
                        raise RuntimeError(f"Organic {requested_renderer} single image render produced no output.")
                    uploaded = upload_media_asset(
                        first_slide["path"],
                        resource_type="image",
                        folder="affiliatepilot/organic",
                    )
                    urls = [uploaded["secure_url"]]
    except StaleGenerationSupersededError:
        raise
    except Exception as exc:
        from apps.core.security import sanitize_error_message

        safe_err = sanitize_error_message(str(exc), max_length=400)
        partial_vis = getattr(exc, "partial_visuals", None)
        is_rate_limited = bool(isinstance(partial_vis, dict) and partial_vis.get("rate_limited"))
        classification = "rate_limited" if is_rate_limited else classify_failure(type(exc).__name__, safe_err)

        next_eligible_dt = None
        if isinstance(partial_vis, dict) and partial_vis.get("next_eligible_at"):
            try:
                parsed = datetime.fromisoformat(str(partial_vis["next_eligible_at"]))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=dt_timezone.utc)
                next_eligible_dt = parsed
            except Exception:
                next_eligible_dt = None
        if classification == "rate_limited" and next_eligible_dt is None:
            next_eligible_dt = datetime.now(dt_timezone.utc) + timedelta(minutes=15)

        if classification == "rate_limited":
            post.last_error = safe_err
            post.status = OrganicContentPost.Status.WAITING_FOR_PROVIDER
            post.failure_classification = "rate_limited"
            post.next_eligible_at = next_eligible_dt
            post.save(update_fields=["last_error", "status", "failure_classification", "next_eligible_at", "updated_at"])
            defer_job_for_provider(
                job,
                next_eligible_at=next_eligible_dt,
                reason=safe_err,
                error_class=type(exc).__name__,
            )
        elif classification == "quota_exhausted":
            next_q = datetime.now(dt_timezone.utc) + timedelta(hours=1)
            post.last_error = safe_err
            post.status = OrganicContentPost.Status.WAITING_FOR_QUOTA
            post.failure_classification = "quota_exhausted"
            post.next_eligible_at = next_q
            post.save(update_fields=["last_error", "status", "failure_classification", "next_eligible_at", "updated_at"])
            defer_job_for_quota(
                job,
                next_eligible_at=next_q,
                reason=safe_err,
                error_class=type(exc).__name__,
            )
        else:
            post.retry_count = int(post.retry_count or 0) + 1
            post.last_error = safe_err
            post.failure_classification = classification
            post.next_eligible_at = None
            exhausted = post.retry_count >= int(post.max_retries or 3)
            if exhausted and classification in ("approval_required", "rights_blocked", "configuration_error"):
                post.status = OrganicContentPost.Status.NEEDS_REVIEW
            elif exhausted:
                post.status = OrganicContentPost.Status.FAILED
            else:
                post.status = OrganicContentPost.Status.PREVIEW
            post.save(
                update_fields=[
                    "retry_count",
                    "last_error",
                    "failure_classification",
                    "next_eligible_at",
                    "status",
                    "updated_at",
                ]
            )

        elapsed_fail = round(time.monotonic() - started, 2)
        patch_diag: dict[str, Any] = {
            "requested_renderer_version": requested_renderer,
            "executed_renderer_version": renderer_version,
            "style_id": style_id,
            "worker_id": worker_id,
            "render_duration": elapsed_fail,
            "retry_reason": retry_reason or classification,
            "v2_renderer": {
                "version": renderer_version,
                "requested_version": requested_renderer,
                "worker_id": worker_id,
                "style_id": style_id,
                "last_failure": safe_err,
                "failure_classification": classification,
                "next_eligible_at": next_eligible_dt.isoformat() if next_eligible_dt else None,
                "raqm_enabled": check_raqm_support(),
            },
        }
        if isinstance(partial_vis, dict):
            p_counts = partial_vis.get("counts") or {}
            p_unique = int(partial_vis.get("unique_media_count") or len(partial_vis.get("used_asset_ids") or []) or 0)
            p_dups = int(partial_vis.get("duplicate_rejections") or p_counts.get("duplicate_rejections") or 0)
            patch_diag["media_source_counts"] = p_counts
            patch_diag["unique_media_count"] = p_unique
            patch_diag["duplicate_rejections"] = p_dups
            patch_diag["scene_selections"] = partial_vis.get("scene_selections") or []
            patch_diag["v2_media"] = {
                "counts": p_counts,
                "attributions": partial_vis.get("attributions") or [],
                "scene_selections": partial_vis.get("scene_selections") or [],
                "used_asset_ids": partial_vis.get("used_asset_ids") or [],
                "unique_media_count": p_unique,
                "duplicate_rejections": p_dups,
                "provider_status": partial_vis.get("provider_status") or {},
                "provider_diagnostics": partial_vis.get("provider_diagnostics") or {},
                "rate_limited": is_rate_limited,
                "rate_limited_providers": partial_vis.get("rate_limited_providers") or [],
                "next_eligible_at": partial_vis.get("next_eligible_at"),
                "errors": partial_vis.get("errors") or [],
            }
        _merge_post_diagnostics_atomic(post, patch_diag)
        raise

    with transaction.atomic():
        locked_post = OrganicContentPost.objects.select_for_update().get(pk=post.pk)
        _assert_latest_organic_generation(job, locked_post)
        locked_post.media_urls = urls
        locked_post.media_format = media_format
        locked_post.media_width = width
        locked_post.media_height = height
        locked_post.duration_seconds = duration_seconds
        gate = evaluate_organic_quality_gate(
            locked_post,
            require_media=True,
            v2_validation=v2_quality if requested_renderer != ORGANIC_RENDERER_V1 else None,
        )
        locked_post.quality_passed = gate["passed"]
        locked_post.quality_errors = gate["errors"]
        locked_post.quality_score = gate["score"]
        locked_post.status = OrganicContentPost.Status.READY if gate["passed"] else OrganicContentPost.Status.FAILED
        locked_post.failure_classification = "" if gate["passed"] else "media_validation_failed"
        locked_post.next_eligible_at = None
        locked_post.last_error = "" if gate["passed"] else "; ".join(gate["errors"])[:400]
        locked_post.save(
            update_fields=[
                "media_urls",
                "media_format",
                "media_width",
                "media_height",
                "duration_seconds",
                "quality_passed",
                "quality_errors",
                "quality_score",
                "status",
                "failure_classification",
                "next_eligible_at",
                "last_error",
                "updated_at",
            ]
        )
        post = locked_post
    elapsed = round(time.monotonic() - started, 2)
    counts = v2_media_diag.get("counts") or {}
    unique_media_count = int(
        v2_media_diag.get("unique_media_count")
        or counts.get("unique_media")
        or len(v2_media_diag.get("used_asset_ids") or [])
        or 0
    )
    duplicate_rejections = int(
        v2_media_diag.get("duplicate_rejections")
        or counts.get("duplicate_rejections")
        or 0
    )
    quality_results = {
        **v2_quality,
        "gate_passed": gate["passed"],
        "gate_score": gate["score"],
        "gate_errors": gate["errors"],
        "gate_warnings": gate.get("warnings") or [],
    }
    _merge_post_diagnostics_atomic(
        post,
        {
            "requested_renderer_version": requested_renderer,
            "executed_renderer_version": renderer_version,
            "style_id": style_id,
            "design_style": style_id,
            "media_source_counts": counts,
            "unique_media_count": unique_media_count,
            "duplicate_rejections": duplicate_rejections,
            "scene_selections": v2_media_diag.get("scene_selections") or [],
            "quality_results": quality_results,
            "audio_verified": audio_verified,
            "subtitle_verified": subtitle_verified,
            "render_duration": elapsed,
            "worker_id": worker_id,
            "retry_reason": retry_reason,
            "v2_renderer": {
                "version": renderer_version,
                "requested_version": requested_renderer,
                "worker_id": worker_id,
                "style_id": style_id,
                "regenerated": bool(payload.get("regenerate")),
                "execution_seconds": elapsed,
            },
            "v2_media": {
                "counts": counts,
                "attributions": v2_media_diag.get("attributions") or [],
                "scene_selections": v2_media_diag.get("scene_selections") or [],
                "used_asset_ids": v2_media_diag.get("used_asset_ids") or [],
                "unique_media_count": unique_media_count,
                "duplicate_rejections": duplicate_rejections,
                "provider_status": v2_media_diag.get("provider_status") or {},
                "provider_diagnostics": v2_media_diag.get("provider_diagnostics") or {},
                "errors": v2_media_diag.get("errors") or [],
            },
            "v2_audio": v2_audio_diag,
            "v2_quality": quality_results,
        },
    )
    return {
        "organic_post_id": str(post.id),
        "media_urls": urls,
        "media_format": media_format,
        "quality_passed": gate["passed"],
        "quality_score": gate["score"],
        "duration_seconds": duration_seconds,
        "requested_renderer_version": requested_renderer,
        "executed_renderer_version": renderer_version,
        "renderer_version": renderer_version,
        "style_id": style_id,
        "audio_verified": audio_verified,
        "subtitle_verified": subtitle_verified,
        "unique_media_count": unique_media_count,
        "duplicate_rejections": duplicate_rejections,
        "execution_seconds": elapsed,
    }


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description="AffiliatePilot AI media render worker")
    parser.add_argument("--mode", choices=["image", "video"], required=True)
    parser.add_argument("--job-id", default="", help="AutomationJob UUID")
    parser.add_argument("--project-id", default="", help="VideoProject UUID (for video mode)")
    parser.add_argument("--worker-id", default=f"worker-{os.getpid()}")
    args = parser.parse_args(argv)

    job_id = args.job_id.strip() or None
    project_id = args.project_id.strip() or None
    worker_id = args.worker_id.strip()[:120] or f"worker-{os.getpid()}"

    if args.mode == "image" and not job_id:
        logger.error("worker.error reason=missing_job_id")
        return 2
    if args.mode == "video" and not job_id and not project_id:
        logger.error("worker.error reason=missing_job_or_project_id")
        return 2

    _bootstrap_django()
    from apps.automation.models import AutomationJob
    from apps.automation.queue import claim_job_by_id, complete_job, record_job_failure
    from apps.core.security import sanitize_error_message

    job = None
    if job_id:
        job = claim_job_by_id(job_id, worker_id=worker_id, lease_seconds=DEFAULT_LEASE_SECONDS)
        if not job:
            existing = AutomationJob.objects.filter(id=job_id).first()
            if not existing:
                logger.error("worker.error reason=job_not_found job_id=%s", job_id)
                return 2
            logger.warning(
                "worker.skip reason=job_not_claimable job_id=%s status=%s",
                job_id,
                existing.status,
            )
            return 0 if existing.status == AutomationJob.Status.COMPLETED else 3

    hb = _LeaseHeartbeat(str(job.id) if job else None, worker_id)
    hb.start()
    try:
        if job and isinstance(job.payload, dict) and job.payload.get("mode") == "organic":
            result = _execute_organic_render_job(job, worker_id)
        elif args.mode == "image":
            result = execute_image_render_job(job, worker_id)
        else:
            result = execute_video_render(project_id=project_id, job=job, worker_id=worker_id)

        if job:
            complete_job(str(job.id), worker_id, result)
        logger.info(
            "worker.completed mode=%s job_id=%s project_id=%s asset_id=%s renderer=%s template=%s run=%s git=%s ffmpeg=%s text_only=%s duration=%s elapsed=%ss",
            args.mode,
            job_id or "",
            result.get("project_id", project_id or ""),
            result.get("media_asset_id", ""),
            result.get("renderer_version", ""),
            result.get("template_id", ""),
            result.get("render_run_id", ""),
            result.get("git_commit_sha", ""),
            result.get("ffmpeg_version", ""),
            result.get("used_text_only_fallback", ""),
            result.get("duration_seconds", ""),
            result.get("execution_seconds", ""),
        )
        return 0
    except StaleGenerationSupersededError as stale_exc:
        if job:
            from apps.automation.queue import _mark_job_superseded, find_newer_organic_job

            newer = find_newer_organic_job(job)
            job.refresh_from_db()
            if job.status in (AutomationJob.Status.QUEUED, AutomationJob.Status.RUNNING):
                _mark_job_superseded(job, winner_job=newer)
        logger.info(
            "worker.superseded mode=%s job_id=%s reason=%s",
            args.mode,
            job_id or "",
            sanitize_error_message(str(stale_exc), max_length=240),
        )
        return 0
    except Exception as exc:
        safe_reason = sanitize_error_message(str(exc))
        deferred_exit = False
        if job:
            job.refresh_from_db()
            if job.status in (
                AutomationJob.Status.WAITING_FOR_PROVIDER,
                AutomationJob.Status.WAITING_FOR_QUOTA,
                AutomationJob.Status.NEEDS_REVIEW,
            ):
                deferred_exit = True
                logger.info(
                    "worker.deferred mode=%s job_id=%s status=%s next_eligible_at=%s reason=%s",
                    args.mode,
                    job_id or "",
                    job.status,
                    job.next_eligible_at,
                    safe_reason,
                )
            else:
                record_job_failure(job, type(exc).__name__, safe_reason)
        if not deferred_exit:
            logger.error(
                "worker.failed mode=%s job_id=%s project_id=%s error_class=%s reason=%s",
                args.mode,
                job_id or "",
                project_id or "",
                type(exc).__name__,
                safe_reason,
            )
            return 1
        return 0
    finally:
        hb.stop()


if __name__ == "__main__":
    sys.exit(main())
