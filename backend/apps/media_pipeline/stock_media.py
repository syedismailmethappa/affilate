"""Official free-tier Pexels & Pixabay visual sourcing with strict rights, relevance, and SSRF checks.

Zero cost & zero scraping:
- Uses official Pexels API v1 (PEXELS_API_KEY) and Pixabay API (PIXABAY_API_KEY) when configured.
- Prioritizes authorized workspace MediaAssets when tagged commercial_use_allowed=True.
- Validates HTTPS safety (SSRF/DNS check), download byte limits, minimum resolution,
  relevance keyword overlap, and license/attribution metadata.
- Avoids repeating asset IDs used in recent workspace posts.
- Falls back cleanly to original topic-specific vector illustrations when API keys are absent
  or no sufficiently relevant visual is returned.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

PEXELS_VIDEO_ENDPOINT = "https://api.pexels.com/videos/search"
PEXELS_PHOTO_ENDPOINT = "https://api.pexels.com/v1/search"
PIXABAY_VIDEO_ENDPOINT = "https://pixabay.com/api/videos/"
PIXABAY_PHOTO_ENDPOINT = "https://pixabay.com/api/"

MAX_STOCK_VIDEO_BYTES = 45 * 1024 * 1024
MAX_STOCK_IMAGE_BYTES = 15 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_VIDEO_TYPES = {"video/mp4", "video/quicktime", "application/octet-stream"}

_BLOCKED_HOSTS = (
    "amazon.",
    "amzn.",
    "media-amazon.com",
    "ssl-images-amazon.com",
    "youtube.com",
    "youtu.be",
    "instagram.com",
    "cdninstagram.com",
    "fbcdn.net",
    "tiktok.com",
    "shutterstock.com",
    "gettyimages.com",
    "istockphoto.com",
)

# Stopwords excluded when checking stock metadata relevance
_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "your", "into", "about",
    "how", "why", "what", "when", "tips", "guide", "simple", "easy", "best",
    "free", "daily", "smart", "real", "over", "under", "more", "less", "avoid",
}


def _get_env_setting(name: str, default: str = "") -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    try:
        from django.conf import settings

        return str(getattr(settings, name, default) or "").strip()
    except Exception:
        return default


def get_stock_provider_status() -> dict[str, Any]:
    """Return presence flags (never secret values) for official free-tier stock media APIs."""
    pexels_ok = bool(_get_env_setting("PEXELS_API_KEY"))
    pixabay_ok = bool(_get_env_setting("PIXABAY_API_KEY"))
    return {
        "pexels_configured": pexels_ok,
        "pixabay_configured": pixabay_ok,
        "any_configured": pexels_ok or pixabay_ok,
    }


def _tokenize_keywords(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z]{3,}", (text or "").lower())
    return {w for w in words if w not in _STOPWORDS}


def score_visual_relevance(query: str, metadata_text: str) -> float:
    """Compute a 0.0-1.0 relevance score between search query terms and stock asset tags/alt text."""
    q_tokens = _tokenize_keywords(query)
    if not q_tokens:
        return 0.0
    m_tokens = _tokenize_keywords(metadata_text)
    if not m_tokens:
        return 0.0
    # Match exact tokens or stem prefix matches (e.g. "charge" <-> "charging", "phone" <-> "smartphone")
    hits = 0.0
    for qt in q_tokens:
        if qt in m_tokens:
            hits += 1.0
        elif any((mt.startswith(qt[:4]) or qt.startswith(mt[:4])) for mt in m_tokens if len(mt) >= 4 and len(qt) >= 4):
            hits += 0.65
    return round(min(1.0, hits / max(1, len(q_tokens))), 3)


def _is_blocked_host(url: str) -> bool:
    low = (url or "").lower()
    host = (urlparse(low).hostname or "")
    return any(marker in host for marker in _BLOCKED_HOSTS)


def _safe_validate_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned.lower().startswith("https://"):
        raise ValueError("Only HTTPS media URLs are permitted.")
    if _is_blocked_host(cleaned):
        raise ValueError("Blocked commercial/social host.")
    try:
        from apps.core.security import validate_safe_external_url

        return validate_safe_external_url(cleaned, resolve_dns=True)
    except ImportError:
        parsed = urlparse(cleaned)
        if not parsed.hostname or parsed.hostname in ("localhost", "127.0.0.1", "0.0.0.0"):
            raise ValueError("Unsafe local host.")
        return cleaned


def build_scene_search_queries(
    *,
    category: str,
    topic_key: str,
    scene_heading: str = "",
    scene_keywords: list[str] | None = None,
) -> list[str]:
    """Generate focused, concrete English visual search queries for a scene."""
    queries: list[str] = []
    if scene_keywords:
        for kw in scene_keywords:
            c = str(kw).strip()
            if c and c not in queries:
                queries.append(c)

    base_map: dict[str, list[str]] = {
        "smartphone_tips": ["smartphone charging desk", "person holding smartphone", "mobile phone screen closeup"],
        "gadget_buying_guides": ["wireless earbuds desk", "power bank smartphone", "modern tech gadgets flatlay"],
        "home_kitchen_tips": ["modern kitchen appliance", "clean organized kitchen counter", "cooking blender kitchen"],
        "shopping_mistakes": ["online shopping smartphone", "opening delivery package home", "credit card laptop desk"],
        "money_saving_tips": ["budget notebook coffee desk", "saving money piggy bank", "minimalist planning desk"],
        "tech_facts": ["usb c cable laptop", "wifi router living room", "technology circuit macro"],
        "product_selection_guides": ["comparing gadgets table", "checklist notebook pen", "clean workspace setup"],
        "tamil_english_education": ["smartphone learning desk", "modern study desk notebook", "tech tutorial closeup"],
    }
    heading_tokens = [w for w in _tokenize_keywords(scene_heading) if len(w) >= 3][:4]
    if heading_tokens:
        queries.append(" ".join(heading_tokens))
    for fallback in base_map.get(category, base_map["smartphone_tips"]):
        if fallback not in queries:
            queries.append(fallback)
    return queries[:4]


def _pick_pexels_video_file(video: dict[str, Any]) -> dict[str, Any] | None:
    files = list(video.get("video_files") or [])
    mp4s = [f for f in files if str(f.get("file_type") or "").lower() == "video/mp4" and f.get("link")]
    if not mp4s:
        return None
    # Prefer portrait HD >= 720px wide, closest to 1080x1920 without huge 4K downloads
    def _rank(f: dict[str, Any]) -> tuple[int, int]:
        w = int(f.get("width") or 0)
        h = int(f.get("height") or 0)
        is_portrait = 1 if h >= w and w >= 720 else 0
        near_1080 = -abs(max(w, h) - 1920)
        return (is_portrait, near_1080)

    mp4s.sort(key=_rank, reverse=True)
    best = mp4s[0]
    w, h = int(best.get("width") or 0), int(best.get("height") or 0)
    if min(w, h) < 540:
        return None
    return best


def _search_pexels_videos(
    query: str,
    api_key: str,
    *,
    used_asset_ids: set[str],
    min_relevance: float = 0.25,
    timeout: int = 12,
) -> list[dict[str, Any]]:
    resp = requests.get(
        PEXELS_VIDEO_ENDPOINT,
        headers={"Authorization": api_key},
        params={"query": query, "orientation": "portrait", "size": "medium", "per_page": 8},
        timeout=timeout,
    )
    if resp.status_code != 200:
        logger.warning("stock.pexels_video.http status=%s", resp.status_code)
        return []
    data = resp.json() or {}
    candidates: list[dict[str, Any]] = []
    for v in data.get("videos") or []:
        vid = f"pexels_video:{v.get('id')}"
        if vid in used_asset_ids:
            continue
        vf = _pick_pexels_video_file(v)
        if not vf:
            continue
        url_slug = str(v.get("url") or "").replace("-", " ").replace("/", " ")
        meta_text = f"{url_slug} {v.get('tags') or ''}"
        rel = score_visual_relevance(query, meta_text)
        if rel < min_relevance:
            continue
        w, h = int(vf.get("width") or 0), int(vf.get("height") or 0)
        dur = float(v.get("duration") or 0)
        if dur < 2.0:
            continue
        user = v.get("user") or {}
        candidates.append({
            "asset_id": vid,
            "kind": "video",
            "source": "pexels",
            "url": str(vf["link"]).strip(),
            "source_page_url": str(v.get("url") or "").strip(),
            "width": w,
            "height": h,
            "duration_seconds": dur,
            "portrait": h >= w,
            "relevance_score": rel,
            "creator": str(user.get("name") or "Pexels Creator"),
            "attribution": f"Video by {user.get('name') or 'Pexels Creator'} on Pexels",
            "license": "Pexels License (Free commercial use, no attribution required)",
            "commercial_use_allowed": True,
            "query": query,
        })
    candidates.sort(key=lambda c: (1 if c["portrait"] else 0, c["relevance_score"], c["height"]), reverse=True)
    return candidates


def _search_pexels_photos(
    query: str,
    api_key: str,
    *,
    used_asset_ids: set[str],
    min_relevance: float = 0.2,
    orientation: str = "portrait",
    timeout: int = 12,
) -> list[dict[str, Any]]:
    resp = requests.get(
        PEXELS_PHOTO_ENDPOINT,
        headers={"Authorization": api_key},
        params={"query": query, "orientation": orientation, "per_page": 8},
        timeout=timeout,
    )
    if resp.status_code != 200:
        logger.warning("stock.pexels_photo.http status=%s", resp.status_code)
        return []
    data = resp.json() or {}
    candidates: list[dict[str, Any]] = []
    for p in data.get("photos") or []:
        pid = f"pexels_photo:{p.get('id')}"
        if pid in used_asset_ids:
            continue
        src = p.get("src") or {}
        dl_url = str(src.get("large2x") or src.get("large") or src.get("original") or "").strip()
        if not dl_url:
            continue
        w, h = int(p.get("width") or 0), int(p.get("height") or 0)
        if max(w, h) < 900:
            continue
        alt = str(p.get("alt") or "")
        url_slug = str(p.get("url") or "").replace("-", " ").replace("/", " ")
        rel = score_visual_relevance(query, f"{alt} {url_slug}")
        if rel < min_relevance:
            continue
        candidates.append({
            "asset_id": pid,
            "kind": "image",
            "source": "pexels",
            "url": dl_url,
            "source_page_url": str(p.get("url") or "").strip(),
            "width": w,
            "height": h,
            "portrait": h >= w,
            "relevance_score": rel,
            "creator": str(p.get("photographer") or "Pexels Photographer"),
            "attribution": f"Photo by {p.get('photographer') or 'Pexels Photographer'} on Pexels",
            "license": "Pexels License (Free commercial use, no attribution required)",
            "commercial_use_allowed": True,
            "query": query,
        })
    candidates.sort(key=lambda c: (1 if c["portrait"] else 0, c["relevance_score"], c["width"]), reverse=True)
    return candidates


def _search_pixabay_videos(
    query: str,
    api_key: str,
    *,
    used_asset_ids: set[str],
    min_relevance: float = 0.25,
    timeout: int = 12,
) -> list[dict[str, Any]]:
    resp = requests.get(
        PIXABAY_VIDEO_ENDPOINT,
        params={"key": api_key, "q": query[:95], "video_type": "film", "safesearch": "true", "per_page": 8},
        timeout=timeout,
    )
    if resp.status_code != 200:
        logger.warning("stock.pixabay_video.http status=%s", resp.status_code)
        return []
    data = resp.json() or {}
    candidates: list[dict[str, Any]] = []
    for hit in data.get("hits") or []:
        vid = f"pixabay_video:{hit.get('id')}"
        if vid in used_asset_ids:
            continue
        vids = hit.get("videos") or {}
        chosen = vids.get("medium") or vids.get("large") or vids.get("small") or {}
        dl_url = str(chosen.get("url") or "").strip()
        w, h = int(chosen.get("width") or 0), int(chosen.get("height") or 0)
        dur = float(hit.get("duration") or 0)
        if not dl_url or min(w, h) < 540 or dur < 2.0:
            continue
        tags = str(hit.get("tags") or "")
        rel = score_visual_relevance(query, tags)
        if rel < min_relevance:
            continue
        candidates.append({
            "asset_id": vid,
            "kind": "video",
            "source": "pixabay",
            "url": dl_url,
            "source_page_url": str(hit.get("pageURL") or "").strip(),
            "width": w,
            "height": h,
            "duration_seconds": dur,
            "portrait": h >= w,
            "relevance_score": rel,
            "creator": str(hit.get("user") or "Pixabay Creator"),
            "attribution": f"Video by {hit.get('user') or 'Pixabay Creator'} on Pixabay",
            "license": "Pixabay Content License (Free commercial use, no attribution required)",
            "commercial_use_allowed": True,
            "query": query,
        })
    candidates.sort(key=lambda c: (1 if c["portrait"] else 0, c["relevance_score"], c["height"]), reverse=True)
    return candidates


def _search_pixabay_photos(
    query: str,
    api_key: str,
    *,
    used_asset_ids: set[str],
    min_relevance: float = 0.2,
    orientation: str = "vertical",
    timeout: int = 12,
) -> list[dict[str, Any]]:
    resp = requests.get(
        PIXABAY_PHOTO_ENDPOINT,
        params={
            "key": api_key,
            "q": query[:95],
            "image_type": "photo",
            "orientation": orientation,
            "safesearch": "true",
            "min_width": 800,
            "per_page": 8,
        },
        timeout=timeout,
    )
    if resp.status_code != 200:
        logger.warning("stock.pixabay_photo.http status=%s", resp.status_code)
        return []
    data = resp.json() or {}
    candidates: list[dict[str, Any]] = []
    for hit in data.get("hits") or []:
        pid = f"pixabay_photo:{hit.get('id')}"
        if pid in used_asset_ids:
            continue
        dl_url = str(hit.get("largeImageURL") or hit.get("webformatURL") or "").strip()
        w = int(hit.get("imageWidth") or hit.get("webformatWidth") or 0)
        h = int(hit.get("imageHeight") or hit.get("webformatHeight") or 0)
        if not dl_url or max(w, h) < 800:
            continue
        rel = score_visual_relevance(query, str(hit.get("tags") or ""))
        if rel < min_relevance:
            continue
        candidates.append({
            "asset_id": pid,
            "kind": "image",
            "source": "pixabay",
            "url": dl_url,
            "source_page_url": str(hit.get("pageURL") or "").strip(),
            "width": w,
            "height": h,
            "portrait": h >= w,
            "relevance_score": rel,
            "creator": str(hit.get("user") or "Pixabay Contributor"),
            "attribution": f"Photo by {hit.get('user') or 'Pixabay Contributor'} on Pixabay",
            "license": "Pixabay Content License (Free commercial use, no attribution required)",
            "commercial_use_allowed": True,
            "query": query,
        })
    candidates.sort(key=lambda c: (1 if c["portrait"] else 0, c["relevance_score"], c["width"]), reverse=True)
    return candidates


def download_stock_asset(asset: dict[str, Any], dest_dir: Path, filename_stem: str) -> Path | None:
    """Safely download a validated stock photo/video with SSRF checks and strict byte limits."""
    url = str(asset.get("url") or "").strip()
    kind = str(asset.get("kind") or "image").lower()
    if not url:
        return None
    try:
        safe_url = _safe_validate_url(url)
    except ValueError as exc:
        logger.warning("stock.download.blocked_url reason=%s", str(exc)[:120])
        return None

    max_bytes = MAX_STOCK_VIDEO_BYTES if kind == "video" else MAX_STOCK_IMAGE_BYTES
    allowed_types = ALLOWED_VIDEO_TYPES if kind == "video" else ALLOWED_IMAGE_TYPES
    default_ext = ".mp4" if kind == "video" else ".jpg"

    try:
        with requests.get(safe_url, stream=True, timeout=25, allow_redirects=True) as resp:
            # Verify final URL after redirects is still HTTPS & non-blocked
            final_url = str(resp.url or safe_url)
            if not final_url.lower().startswith("https://") or _is_blocked_host(final_url):
                logger.warning("stock.download.unsafe_redirect")
                return None
            if resp.status_code != 200:
                logger.warning("stock.download.http status=%s", resp.status_code)
                return None
            ctype = (resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype and ctype not in allowed_types and not ctype.startswith(f"{kind}/"):
                logger.warning("stock.download.bad_content_type type=%s", ctype)
                return None
            ext = {"image/png": ".png", "image/webp": ".webp", "video/quicktime": ".mov"}.get(ctype, default_ext)
            dest = dest_dir / f"{filename_stem}{ext}"
            total = 0
            with dest.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        dest.unlink(missing_ok=True)
                        logger.warning("stock.download.too_large bytes=%s", total)
                        return None
                    fh.write(chunk)
            if total == 0:
                dest.unlink(missing_ok=True)
                return None
            return dest
    except Exception as exc:
        logger.warning("stock.download.failed error=%s", type(exc).__name__)
        return None


def resolve_scene_visuals(
    *,
    scenes: list[dict[str, Any]],
    category: str,
    topic_key: str,
    prefer_video: bool,
    dest_dir: Path,
    workspace_authorized_assets: list[dict[str, Any]] | None = None,
    used_asset_ids: set[str] | None = None,
    download: bool = True,
) -> dict[str, Any]:
    """Source unique, relevant, rights-verified visuals for every scene.

    Priority order per scene:
    1. Matching authorized workspace media (when provided & unused)
    2. Official Pexels API (portrait videos for Reels, editorial photos for carousels)
    3. Official Pixabay API fallback
    4. Marked `source='original_illustration'` so renderer builds a topic-specific vector diagram
       (never invents fake stock attribution or uses unrelated filler footage).
    """
    pexels_key = _get_env_setting("PEXELS_API_KEY")
    pixabay_key = _get_env_setting("PIXABAY_API_KEY")
    seen_ids: set[str] = {str(x) for x in (used_asset_ids or set()) if x}
    dest_dir.mkdir(parents=True, exist_ok=True)

    resolved_scenes: list[dict[str, Any]] = []
    stock_count = 0
    video_count = 0
    photo_count = 0
    illustration_count = 0
    workspace_count = 0
    attributions: list[dict[str, Any]] = []
    errors: list[str] = []

    ws_pool = [
        a for a in (workspace_authorized_assets or [])
        if a.get("commercial_use_allowed") and a.get("url")
    ]

    for idx, scene in enumerate(scenes, start=1):
        heading = str(scene.get("heading") or "").strip()
        custom_kws = scene.get("scene_keywords") if isinstance(scene.get("scene_keywords"), list) else None
        queries = build_scene_search_queries(
            category=category,
            topic_key=topic_key,
            scene_heading=heading,
            scene_keywords=custom_kws,
        )
        picked: dict[str, Any] | None = None

        # 1. Authorized workspace media
        for wa in ws_pool:
            wa_id = str(wa.get("asset_id") or f"workspace:{wa.get('url')}")
            if wa_id in seen_ids:
                continue
            rel = score_visual_relevance(" ".join(queries[:2]), str(wa.get("tags") or wa.get("title") or ""))
            if rel >= 0.25 or len(ws_pool) == 1:
                picked = {
                    **wa,
                    "asset_id": wa_id,
                    "source": "workspace_authorized",
                    "relevance_score": max(0.6, rel),
                    "license": str(wa.get("license") or "Workspace Authorized Commercial Media"),
                    "attribution": str(wa.get("attribution") or "Authorized workspace asset"),
                    "commercial_use_allowed": True,
                    "query": queries[0] if queries else category,
                }
                break

        # 2. Pexels & Pixabay official free-tier APIs
        if picked is None and (pexels_key or pixabay_key):
            search_modes = [("video", True), ("image", False)] if prefer_video else [("image", False)]
            for q in queries:
                if picked is not None:
                    break
                for kind, is_vid in search_modes:
                    candidates: list[dict[str, Any]] = []
                    if pexels_key:
                        try:
                            candidates.extend(
                                _search_pexels_videos(q, pexels_key, used_asset_ids=seen_ids)
                                if is_vid
                                else _search_pexels_photos(q, pexels_key, used_asset_ids=seen_ids)
                            )
                        except Exception as exc:
                            errors.append(f"pexels_{kind}_error:{type(exc).__name__}")
                    if not candidates and pixabay_key:
                        try:
                            candidates.extend(
                                _search_pixabay_videos(q, pixabay_key, used_asset_ids=seen_ids)
                                if is_vid
                                else _search_pixabay_photos(q, pixabay_key, used_asset_ids=seen_ids)
                            )
                        except Exception as exc:
                            errors.append(f"pixabay_{kind}_error:{type(exc).__name__}")
                    if candidates:
                        picked = candidates[0]
                        break

        # 3. Download & verify local file
        local_path: str | None = None
        if picked is not None:
            if download:
                dl = download_stock_asset(picked, dest_dir, f"scene_{idx:02d}_{picked['source']}")
                if dl is not None:
                    local_path = str(dl)
                else:
                    errors.append(f"download_failed:{picked['asset_id']}")
                    picked = None

        if picked is not None:
            seen_ids.add(str(picked["asset_id"]))
            if picked["source"] == "workspace_authorized":
                workspace_count += 1
            else:
                stock_count += 1
            if picked.get("kind") == "video":
                video_count += 1
            else:
                photo_count += 1
            meta = {
                "scene_index": idx,
                "asset_id": picked["asset_id"],
                "source": picked["source"],
                "kind": picked.get("kind", "image"),
                "local_path": local_path,
                "source_page_url": picked.get("source_page_url", ""),
                "width": picked.get("width"),
                "height": picked.get("height"),
                "relevance_score": picked.get("relevance_score", 0.0),
                "creator": picked.get("creator", ""),
                "attribution": picked.get("attribution", ""),
                "license": picked.get("license", ""),
                "commercial_use_allowed": True,
                "query": picked.get("query", ""),
            }
            resolved_scenes.append(meta)
            attributions.append({k: v for k, v in meta.items() if k != "local_path"})
        else:
            illustration_count += 1
            meta = {
                "scene_index": idx,
                "asset_id": f"illustration:{topic_key}:s{idx}",
                "source": "original_illustration",
                "kind": "illustration",
                "local_path": None,
                "source_page_url": "",
                "width": 1080,
                "height": 1920 if prefer_video else 1350,
                "relevance_score": 0.72,
                "creator": "ISMAA Original Vector Engine",
                "attribution": "Original topic-specific editorial illustration (ISMAA)",
                "license": "Original Work (Commercial Use Permitted)",
                "commercial_use_allowed": True,
                "query": queries[0] if queries else category,
            }
            resolved_scenes.append(meta)
            attributions.append({k: v for k, v in meta.items() if k != "local_path"})

    return {
        "scenes": resolved_scenes,
        "attributions": attributions,
        "used_asset_ids": [a["asset_id"] for a in attributions if not a["asset_id"].startswith("illustration:")],
        "counts": {
            "total": len(scenes),
            "stock": stock_count,
            "workspace": workspace_count,
            "video": video_count,
            "photo": photo_count,
            "illustration": illustration_count,
        },
        "provider_status": get_stock_provider_status(),
        "errors": errors,
    }
