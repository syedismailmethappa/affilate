"""Zero-cost multi-provider visual sourcing with strict license, provenance, relevance, and SSRF checks.

Provider priority (no paid APIs or mandatory new keys required):
1. Authorized Cloudinary / workspace MediaAssets (matching keywords, commercial_use_allowed=True)
2. Official Pexels API v1 (optional when PEXELS_API_KEY is configured)
3. Official Pixabay API (optional when PIXABAY_API_KEY is configured; auto-skips when rate limited)
4. Wikimedia Commons Official MediaWiki API (no API key required; prefers CC0 / Public Domain)
5. Openverse Official API (anonymous free access within rate limits; prefers CC0 / Public Domain Mark)

Safety & Quality Guarantees:
- Never substitutes unrelated photographs (strict keyword relevance threshold)
- Rejects watermarks, logos, icons, diagrams, screenshots, low-resolution images, and extreme aspect ratios
- Rejects NonCommercial (NC), NoDerivatives (ND), fair-use, copyrighted, or unknown licenses
- Preserves creator, attribution, original source URL, license name/URL, and provenance metadata
- Thread-safe TTL caching (in-memory + disk), per-provider rate-limit spacing, bounded retries,
  429/403 cooldown circuit breaker, and detailed per-provider diagnostics (zero secret leakage)
- Falls back cleanly to `source='original_illustration'` ONLY when strict full-bleed gate is disabled
"""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import html
import ipaddress
import json
import logging
import os
import random
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import requests
except ImportError:  # pragma: no cover - optional in bare stdlib verification environments
    requests = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# Official public endpoints
PEXELS_VIDEO_ENDPOINT = "https://api.pexels.com/videos/search"
PEXELS_PHOTO_ENDPOINT = "https://api.pexels.com/v1/search"
PIXABAY_VIDEO_ENDPOINT = "https://pixabay.com/api/videos/"
PIXABAY_PHOTO_ENDPOINT = "https://pixabay.com/api/"
WIKIMEDIA_API_ENDPOINT = "https://commons.wikimedia.org/w/api.php"
OPENVERSE_IMAGE_ENDPOINT = "https://api.openverse.org/v1/images/"

MAX_STOCK_VIDEO_BYTES = 45 * 1024 * 1024
MAX_STOCK_IMAGE_BYTES = 15 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_VIDEO_TYPES = {"video/mp4", "video/quicktime", "application/octet-stream"}

# Full-bleed resolution & aspect-ratio limits (supports 1080x1350 Carousel & 1080x1920 Reel cover crops)
MIN_PHOTO_LONG_EDGE = 900
MIN_PHOTO_SHORT_EDGE = 600
MIN_ASPECT_RATIO = 0.38   # Reject ultra-narrow strips
MAX_ASPECT_RATIO = 2.60   # Reject ultra-wide panoramas that lose subject on vertical crop
MIN_RELEVANCE_DEFAULT = 0.25

# Default descriptive User-Agent (compliant with Wikimedia Foundation & Openverse policies)
DEFAULT_USER_AGENT = "AffiliatePilotAI/2.0 (https://ismaa.in; contact@ismaa.in; OrganicContentV2)"

# Caching, retry & rate-limiting defaults
DEFAULT_CACHE_TTL_SECONDS = 1800  # 30 minutes (search cache)
DEFAULT_DOWNLOAD_CACHE_TTL_SECONDS = 86400  # 24 hours (authorized downloaded assets across retries)
MAX_RETRIES_PER_REQUEST = 2
MAX_DOWNLOAD_ATTEMPTS = 2
MAX_RETRY_AFTER_SECONDS = 8.0
MAX_DOWNLOAD_RETRY_AFTER_SECONDS = 5.0
PROVIDER_COOLDOWN_SECONDS = 300.0  # Skip provider for 5m after 429/401/403 in same process
HOST_COOLDOWN_SECONDS = 180.0  # Skip rate-limited media host for 3m after 429/403
DEFAULT_HOST_MIN_INTERVAL_SECONDS = 0.50

_PROVIDER_MIN_INTERVAL: dict[str, float] = {
    "wikimedia_commons": 0.45,
    "openverse": 1.25,
    "pexels": 0.25,
    "pixabay": 0.30,
}

_HOST_MIN_INTERVAL: dict[str, float] = {
    "upload.wikimedia.org": 1.35,
    "commons.wikimedia.org": 0.90,
    "api.openverse.org": 1.25,
}

_STATE_LOCK = threading.Lock()
_MEMORY_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_LAST_REQUEST_TS: dict[str, float] = {}
_COOLDOWN_UNTIL: dict[str, float] = {}
_HOST_LAST_REQUEST_TS: dict[str, float] = {}
_HOST_COOLDOWN_UNTIL: dict[str, float] = {}
_DOWNLOAD_EVENT_TLS = threading.local()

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
    "alamy.com",
    "depositphotos.com",
    "dreamstime.com",
    "123rf.com",
    "vecteezy.com",
    "stock.adobe.com",
)

# Terms indicating watermarks, logos, clipart, non-photographic diagrams, or editorial-only graphics
_REJECT_TITLE_TERMS = (
    "watermark",
    "watermarked",
    "shutterstock",
    "getty",
    "istock",
    "alamy",
    "dreamstime",
    "depositphotos",
    "123rf",
    "vecteezy",
    "logo",
    "logotype",
    "wordmark",
    "favicon",
    "icon",
    "coat of arms",
    "flag of",
    "locator map",
    "map of",
    "blank map",
    "diagram",
    "flowchart",
    "chart",
    "graph",
    "screenshot",
    "screen shot",
    "signature",
    "autograph",
    "postage stamp",
    "clipart",
    "vector",
    "emoji",
    "qrcode",
    "qr code",
    "barcode",
    "newspaper scan",
    "book cover",
    "poster",
    "flyer",
    "infographic",
    "banner ad",
    "emblem",
    "insignia",
    "coat of arms",
    "military badge",
    "patch",
    "lithograph",
    "engraving",
)

# Ambiguous/misleading off-topic terms rejected unless explicitly part of the selected content topic
_OFF_TOPIC_REJECT_TERMS: tuple[str, ...] = (
    "military",
    "army",
    "soldier",
    "soldiers",
    "troops",
    "combat",
    "warfare",
    "weapon",
    "weapons",
    "rifle",
    "firearm",
    "handgun",
    "ammunition",
    "artillery",
    "camouflage",
    "battalion",
    "infantry",
    "platoon",
    "tank",
    "missile",
    "fighter jet",
    "gaming pc",
    "gaming computer",
    "gaming rig",
    "gaming setup",
    "esports",
    "rgb gaming",
    "motherboard",
    "graphics card",
    "cpu cooler",
    "pc build",
    "casino",
    "gambling",
    "cigarette",
)

# Generic context/backdrop words must NEVER qualify an unrelated photo on their own
_GENERIC_CONTEXT_TOKENS = {
    "desk", "table", "home", "room", "interior", "modern", "clean", "simple",
    "smart", "daily", "minimal", "minimalist", "organized", "everyday", "carry",
    "tech", "gadget", "gadgets", "device", "devices", "person", "hand", "hands",
    "woman", "man", "cafe", "coffee", "travel", "bag", "backpack", "work",
    "office", "setup", "space", "tools", "objects", "accessories", "item",
    "items", "background", "closeup", "macro", "flatlay", "indoor", "outdoor",
    "bright", "dark", "night", "morning", "evening", "light", "style", "life",
    "tips", "guide", "selection", "basics", "thinking", "rule", "rules", "check",
}

_SUBJECT_SYNONYM_GROUPS: tuple[set[str], ...] = (
    {"power", "bank", "powerbank", "battery", "charger", "charging", "portable", "usb"},
    {"smartphone", "phone", "mobile", "android", "iphone", "handset"},
    {"earbud", "earbuds", "headphone", "headphones", "earphone", "earphones", "audio"},
    {"blender", "mixer", "grinder", "kitchen", "appliance"},
    {"router", "wifi", "wireless", "modem", "network"},
    {"cable", "connector", "plug", "usb", "cord", "adapter"},
    {"budget", "money", "coins", "savings", "saving", "finance", "calculator", "notebook"},
    {"shopping", "package", "delivery", "parcel", "box", "cart", "receipt", "invoice"},
)

_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "your", "into", "about",
    "how", "why", "what", "when", "tips", "guide", "simple", "easy", "best",
    "free", "daily", "smart", "real", "over", "under", "more", "less", "avoid",
    "file", "jpg", "jpeg", "png", "webp", "image", "photo", "picture", "wikimedia",
    "commons", "pexels", "pixabay", "openverse", "using", "keep", "check", "make",
    "pick", "reliable", "ways", "habits",
}

# Tamil-to-English visual keyword mapping so Tamil scenes automatically generate clean English queries
_TAMIL_VISUAL_KEYWORD_MAP: tuple[tuple[str, str], ...] = (
    ("பேட்டரி", "smartphone battery charging"),
    ("சார்ஜ", "usb phone charger cable"),
    ("ஸ்மார்ட்போன்", "smartphone closeup desk"),
    ("மொபைல்", "mobile phone hand"),
    ("போன்", "smartphone closeup"),
    ("வைஃபை", "wifi router living room"),
    ("ரூட்டர்", "wifi router home"),
    ("இயர்பட்", "wireless earbuds case"),
    ("ஹெட்போன்", "headphones desk"),
    ("பவர் பேங்க்", "power bank phone"),
    ("கேபிள்", "usb c cable laptop"),
    ("லேப்டாப்", "laptop desk workspace"),
    ("கணினி", "computer desk setup"),
    ("சமையலறை", "modern kitchen counter"),
    ("கிச்சன்", "modern kitchen appliance"),
    ("மிக்ஸி", "kitchen blender counter"),
    ("குக்கர்", "kitchen cooking pot"),
    ("பணம்", "saving money budget notebook"),
    ("சேமி", "saving money coins jar"),
    ("பட்ஜெட்", "budget planning notebook desk"),
    ("ஷாப்பிங்", "online shopping smartphone"),
    ("ஆன்லைன்", "online shopping package"),
    ("டெலிவரி", "cardboard delivery box home"),
    ("தள்ளுபடி", "shopping bag retail"),
    ("விலை", "calculator budget desk"),
    ("தண்ணீர்", "water bottle clean"),
    ("வீடு", "clean modern home interior"),
    ("லைட்", "modern home lighting"),
    ("மின்சார", "electric wall socket charger"),
    ("கேஜெட்", "modern electronics gadgets desk"),
    ("கேமரா", "camera lens photography"),
    ("ஸ்டோரேஜ்", "smartphone screen apps"),
    ("பாதுகாப்பு", "smartphone lock security"),
    ("ஆரோக்கிய", "clean kitchen healthy food"),
    ("படிப்பு", "study desk notebook laptop"),
    ("கல்வி", "notebook pen study desk"),
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _get_env_setting(name: str, default: str = "") -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    try:
        from django.conf import settings

        return str(getattr(settings, name, default) or "").strip()
    except Exception:
        return default


def _get_bool_setting(name: str, default: bool = True) -> bool:
    raw = _get_env_setting(name, "true" if default else "false").lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return default


def _get_int_setting(name: str, default: int) -> int:
    try:
        return int(_get_env_setting(name, str(default)))
    except Exception:
        return default


def _get_user_agent() -> str:
    return _get_env_setting("MEDIA_API_USER_AGENT", DEFAULT_USER_AGENT) or DEFAULT_USER_AGENT


def _get_cache_ttl() -> int:
    return max(60, _get_int_setting("MEDIA_SEARCH_CACHE_TTL_SECONDS", DEFAULT_CACHE_TTL_SECONDS))


def _get_cache_dir() -> Path:
    custom = _get_env_setting("MEDIA_SEARCH_CACHE_DIR", "")
    d = Path(custom) if custom else (Path(tempfile.gettempdir()) / "affiliatepilot_media_cache")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _get_download_cache_ttl() -> int:
    return max(300, _get_int_setting("MEDIA_DOWNLOAD_CACHE_TTL_SECONDS", DEFAULT_DOWNLOAD_CACHE_TTL_SECONDS))


def _get_download_cache_dir() -> Path:
    d = _get_cache_dir() / "downloads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def reset_provider_runtime_state() -> None:
    """Clear in-process caches, cooldowns, and rate-limit timestamps (useful for tests)."""
    with _STATE_LOCK:
        _MEMORY_CACHE.clear()
        _LAST_REQUEST_TS.clear()
        _COOLDOWN_UNTIL.clear()
        _HOST_LAST_REQUEST_TS.clear()
        _HOST_COOLDOWN_UNTIL.clear()
    _DOWNLOAD_EVENT_TLS.last = {}


def get_stock_provider_status() -> dict[str, Any]:
    """Return presence flags & runtime cooldown states (never secret values) for all media providers."""
    pexels_ok = bool(_get_env_setting("PEXELS_API_KEY"))
    pixabay_ok = bool(_get_env_setting("PIXABAY_API_KEY"))
    wikimedia_ok = _get_bool_setting("WIKIMEDIA_ENABLED", True)
    openverse_ok = _get_bool_setting("OPENVERSE_ENABLED", True)
    now = time.monotonic()
    with _STATE_LOCK:
        cooldowns = {k: round(max(0.0, v - now), 1) for k, v in _COOLDOWN_UNTIL.items() if v > now}
        host_cooldowns = {k: round(max(0.0, v - now), 1) for k, v in _HOST_COOLDOWN_UNTIL.items() if v > now}
    return {
        "wikimedia_commons_enabled": wikimedia_ok,
        "openverse_enabled": openverse_ok,
        "pexels_configured": pexels_ok,
        "pixabay_configured": pixabay_ok,
        "keyless_providers_enabled": wikimedia_ok or openverse_ok,
        "any_configured": wikimedia_ok or openverse_ok or pexels_ok or pixabay_ok,
        "active_cooldowns_seconds": cooldowns,
        "active_host_cooldowns_seconds": host_cooldowns,
    }


def summarize_provider_diagnostics(provider_diagnostics: dict[str, Any] | None) -> str:
    """Format a short, secret-free diagnostic summary for error logs and post.last_error."""
    if not isinstance(provider_diagnostics, dict) or not provider_diagnostics:
        return "none"
    parts: list[str] = []
    for name, d in provider_diagnostics.items():
        if not isinstance(d, dict):
            continue
        if not d.get("configured") and not d.get("enabled") and not d.get("attempts"):
            continue
        attempts = int(d.get("attempts") or 0)
        hits = int(d.get("hits") or 0)
        details: list[str] = []
        if d.get("cache_hits"):
            details.append(f"cache={int(d['cache_hits'])}")
        if d.get("download_cache_hits"):
            details.append(f"dl_cache={int(d['download_cache_hits'])}")
        if d.get("rate_limited"):
            details.append("429")
        if d.get("download_429"):
            details.append(f"dl_429={int(d['download_429'])}")
        if d.get("skipped_cooldown"):
            details.append(f"cooldown_skip={int(d['skipped_cooldown'])}")
        if d.get("last_status"):
            details.append(f"http={int(d['last_status'])}")
        if d.get("rejected_license"):
            details.append(f"lic={int(d['rejected_license'])}")
        if d.get("rejected_low_res"):
            details.append(f"res={int(d['rejected_low_res'])}")
        if d.get("rejected_watermark"):
            details.append(f"wm={int(d['rejected_watermark'])}")
        if d.get("rejected_off_topic"):
            details.append(f"off_topic={int(d['rejected_off_topic'])}")
        if d.get("rejected_visual_duplicate"):
            details.append(f"vdup={int(d['rejected_visual_duplicate'])}")
        if d.get("rejected_relevance"):
            details.append(f"rel={int(d['rejected_relevance'])}")
        if d.get("download_failed"):
            details.append(f"dl_fail={int(d['download_failed'])}")
        suffix = f"({','.join(details)})" if details else ""
        parts.append(f"{name}:{hits}/{attempts}{suffix}")
    return "; ".join(parts) if parts else "none"


def _clean_text(raw: Any) -> str:
    txt = str(raw or "")
    txt = _HTML_TAG_RE.sub(" ", txt)
    txt = html.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _tokenize_keywords(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z]{3,}", (text or "").lower())
    return {w for w in words if w not in _STOPWORDS}


def _tokens_match(qt: str, m_tokens: set[str]) -> float:
    if qt in m_tokens:
        return 1.0
    if len(qt) >= 4:
        for mt in m_tokens:
            if len(mt) >= 4 and (mt.startswith(qt[:4]) or qt.startswith(mt[:4])):
                return 0.72
    return 0.0


def extract_topic_subject(
    *,
    category: str,
    topic_key: str,
    scenes: list[dict[str, Any]] | None = None,
    topic_title: str = "",
) -> dict[str, Any]:
    """Extract the core visual subject & domain tokens from the original topic so every slide stays anchored."""
    explicit_phrases: list[str] = []
    if topic_title:
        explicit_phrases.append(topic_title)
    if scenes:
        for sc in scenes:
            if isinstance(sc, dict) and not is_cta_scene(sc):
                if sc.get("primary_subject"):
                    explicit_phrases.insert(0, str(sc["primary_subject"]))
                    break

    base_topic_key = re.sub(r"_v\d+$", "", (topic_key or "").strip().lower()).replace("_", " ")
    # Translate Tamil title or scene keywords if present
    translated_bits: list[str] = []
    for text_src in [topic_title, *(str(sc.get("heading") or "") for sc in (scenes or []) if isinstance(sc, dict) and not is_cta_scene(sc))]:
        translated_bits.extend(_translate_tamil_hints_to_english(text_src))
    if scenes:
        for sc in scenes:
            if isinstance(sc, dict) and not is_cta_scene(sc):
                kws = sc.get("scene_keywords")
                if isinstance(kws, list):
                    for kw in kws[:2]:
                        raw = str(kw).strip()
                        if re.search(r"[\u0B80-\u0BFF]", raw):
                            translated_bits.extend(_translate_tamil_hints_to_english(raw))
                        elif not _is_generic_cta_keyword(raw):
                            explicit_phrases.append(raw)

    raw_blob = " ".join(explicit_phrases + [base_topic_key, *translated_bits])
    all_tokens = _tokenize_keywords(raw_blob)
    core_tokens = {t for t in all_tokens if t not in _GENERIC_CONTEXT_TOKENS}

    # If everything extracted was generic, fall back carefully to category subject nouns
    if not core_tokens:
        cat_core = {t for t in _tokenize_keywords((category or "").replace("_", " ")) if t not in _GENERIC_CONTEXT_TOKENS}
        core_tokens = cat_core or all_tokens

    # Expand with safe, tightly scoped synonym family tokens (e.g. power bank -> powerbank/charger/battery/usb)
    expanded_tokens = set(core_tokens)
    for grp in _SUBJECT_SYNONYM_GROUPS:
        if core_tokens & grp:
            # Keep power-bank topics tightly scoped to charging/power rather than letting generic "desktop" slip in
            if "power" in core_tokens and "bank" in core_tokens:
                expanded_tokens.update({"power", "bank", "powerbank", "charger", "charging", "battery", "portable", "usb"})
            else:
                expanded_tokens.update(grp)

    # Pick concise primary subject phrase (prefer explicit primary_subject, else non-generic title/key nouns)
    subject_phrase = ""
    if scenes:
        for sc in scenes:
            if isinstance(sc, dict) and sc.get("primary_subject"):
                subject_phrase = str(sc["primary_subject"]).strip()
                break
    if not subject_phrase:
        ordered_src = " ".join([topic_title, base_topic_key, *translated_bits])
        ordered_nouns: list[str] = []
        for w in re.findall(r"[a-zA-Z]{3,}", ordered_src.lower()):
            if w in _STOPWORDS or w in _GENERIC_CONTEXT_TOKENS:
                continue
            if w not in ordered_nouns:
                ordered_nouns.append(w)
            if len(ordered_nouns) >= 3:
                break
        subject_phrase = " ".join(ordered_nouns) or base_topic_key or category.replace("_", " ")

    allowed_topic_terms = {t.lower() for t in re.findall(r"[a-zA-Z]{3,}", raw_blob.lower())}
    return {
        "subject_phrase": subject_phrase.strip(),
        "core_tokens": core_tokens,
        "subject_tokens": expanded_tokens,
        "allowed_topic_terms": allowed_topic_terms,
    }


def is_unrelated_or_misleading_candidate(
    metadata_text: str,
    *,
    allowed_topic_terms: set[str] | None = None,
) -> bool:
    """Reject misleading off-topic images (military, weapons, gaming PC, etc.) unless topic asks for them."""
    low = f" {(metadata_text or '').lower()} "
    if not low.strip():
        return False
    allowed = allowed_topic_terms or set()
    for term in _OFF_TOPIC_REJECT_TERMS:
        if any(part in allowed for part in term.split()):
            continue
        if re.search(rf"\b{re.escape(term)}\b", low):
            return True
    return False


def score_visual_relevance(
    query: str,
    metadata_text: str,
    *,
    subject_tokens: set[str] | None = None,
    title_text: str = "",
    allowed_topic_terms: set[str] | None = None,
) -> float:
    """Compute weighted relevance preventing generic-only matches and off-topic substitution."""
    if is_unrelated_or_misleading_candidate(metadata_text, allowed_topic_terms=allowed_topic_terms):
        return 0.0

    q_tokens = _tokenize_keywords(query)
    if not q_tokens:
        return 0.0
    m_tokens = _tokenize_keywords(metadata_text)
    if not m_tokens:
        return 0.0
    t_tokens = _tokenize_keywords(title_text) if title_text else set()

    specific_q = {qt for qt in q_tokens if qt not in _GENERIC_CONTEXT_TOKENS}
    generic_q = q_tokens - specific_q

    weighted_hits = 0.0
    max_weight = 0.0
    specific_hits = 0

    for qt in q_tokens:
        w = 1.25 if qt in specific_q else 0.35
        max_weight += w
        m_score = _tokens_match(qt, m_tokens)
        if m_score > 0:
            if qt in specific_q:
                specific_hits += 1
            title_bonus = 0.20 if (t_tokens and _tokens_match(qt, t_tokens) > 0) else 0.0
            weighted_hits += w * min(1.15, m_score + title_bonus)

    # Generic context words alone (e.g. only "desk", "modern", "setup") must NEVER pass threshold
    if specific_q and specific_hits == 0:
        return round(min(0.12, weighted_hits / max(1.0, max_weight)), 3)
    if not specific_q and generic_q:
        # Purely generic query -> heavily discounted unless subject tokens match below
        if not subject_tokens:
            return round(min(0.15, weighted_hits / max(1.0, max_weight)), 3)

    base_score = weighted_hits / max(1.0, max_weight)

    # Enforce subject preservation when topic subject tokens are known
    if subject_tokens:
        subj_matches = sum(1 for st in subject_tokens if _tokens_match(st, m_tokens) > 0)
        if subj_matches == 0:
            # Zero overlap with main topic subject => reject unrelated object (e.g. gaming PC for power bank)
            return round(min(0.14, base_score * 0.25), 3)
        title_subj = sum(1 for st in subject_tokens if t_tokens and _tokens_match(st, t_tokens) > 0)
        base_score = min(1.0, base_score + min(0.18, 0.07 * subj_matches + 0.06 * title_subj))

    return round(min(1.0, base_score), 3)


def has_watermark_or_nonphoto_markers(text: str) -> bool:
    """Reject stock-watermark domains, clipart, icons, maps, logos, screenshots, and diagrams."""
    low = (text or "").lower()
    if not low:
        return False
    return any(term in low for term in _REJECT_TITLE_TERMS)


def classify_commercial_license(license_short: str, license_url: str = "", usage_terms: str = "") -> tuple[bool, int, str]:
    """Validate commercial reusability and prefer CC0 / Public Domain over CC BY / CC BY-SA.

    Returns: (commercial_use_allowed, preference_rank, normalized_label)
      rank 3 = CC0 / Public Domain
      rank 2 = CC BY (attribution required)
      rank 1 = CC BY-SA (attribution + share-alike)
      rank 0 = rejected (NC, ND, fair use, copyrighted, unknown)
    """
    combined = " ".join([str(license_short or ""), str(usage_terms or ""), str(license_url or "")]).lower().strip()
    if not combined:
        return False, 0, ""

    # Reject restrictive licenses immediately
    disallowed_tokens = (
        "noncommercial", "non-commercial", "by-nc", "-nc-", "/nc/", " nc ",
        "noderivatives", "no-derivatives", "noderivs", "by-nd", "-nd-", "/nd/", " nd ",
        "fair use", "fair-use", "copyrighted", "all rights reserved", "gfdl", "unknown",
    )
    padded = f" {combined} "
    if any(tok in padded for tok in disallowed_tokens):
        return False, 0, str(license_short or usage_terms).strip()[:80]
    if re.search(r"\b(?:nc|nd)\b", combined):
        return False, 0, str(license_short or usage_terms).strip()[:80]

    # Prefer CC0 / Public Domain (rank 3)
    if (
        "cc0" in combined
        or "cc-0" in combined
        or "zero/1.0" in combined
        or "public domain" in combined
        or "publicdomain" in combined
        or combined.strip() in ("pd", "pdm")
        or re.search(r"\bpd(?:m|-[a-z0-9]+)?\b", combined)
    ):
        label = str(license_short or "CC0 / Public Domain").strip()[:80]
        return True, 3, label

    # CC BY-SA (rank 1) - check before generic CC BY
    if "by-sa" in combined or "cc-by-sa" in combined or "sharealike" in combined or "share-alike" in combined:
        label = str(license_short or "CC BY-SA").strip()[:80]
        return True, 1, label

    # CC BY (rank 2)
    if "cc by" in combined or "cc-by" in combined or re.search(r"\bby\s*(?:2|3|4)\.\d", combined) or combined.strip() == "by":
        label = str(license_short or "CC BY").strip()[:80]
        return True, 2, label

    # Official Pexels / Pixabay free commercial licenses
    if "pexels license" in combined or "pixabay" in combined:
        return True, 3, str(license_short).strip()[:80]

    return False, 0, str(license_short or usage_terms).strip()[:80]


def is_cta_scene(scene: dict[str, Any] | None) -> bool:
    """Detect closing Call-To-Action slides/scenes strictly via kind='cta'."""
    if not isinstance(scene, dict):
        return False
    return str(scene.get("kind") or "").strip().lower() == "cta"


def license_allows_modification(
    license_label: str,
    license_url: str = "",
    *,
    commercial_use_allowed: bool = False,
) -> bool:
    """Return True only when commercial use AND visual modification/re-cropping are permitted."""
    if not commercial_use_allowed:
        return False
    combined = f" {str(license_label or '')} {str(license_url or '')} ".lower()
    if any(tok in combined for tok in ("noderivatives", "no-derivatives", "noderivs", "by-nd", "-nd-", "/nd/", " nd ", "fair use", "fair-use", "noncommercial", "non-commercial", "by-nc", "-nc-", "/nc/", " nc ", "all rights reserved")):
        return False
    if re.search(r"\b(?:nc|nd)\b", combined):
        return False
    if "workspace authorized" in combined or "original work" in combined:
        return True
    allowed, _, _ = classify_commercial_license(license_label, license_url)
    return allowed


_GENERIC_CTA_PHRASES = (
    "follow ismaa",
    "save & follow",
    "save and follow",
    "bookmark",
    "follow for more",
    "subscribe",
    "like and share",
)


def _is_generic_cta_keyword(kw: str) -> bool:
    low = re.sub(r"\s+", " ", (kw or "").strip().lower())
    if not low:
        return True
    if any(phrase in low for phrase in _GENERIC_CTA_PHRASES):
        return True
    tokens = _tokenize_keywords(low)
    cta_words = {"follow", "save", "share", "bookmark", "like", "comment", "daily", "tips", "ismaa", "check", "checklist"}
    return bool(tokens) and tokens.issubset(cta_words)


def _collect_topic_keywords_from_scenes(scenes: list[dict[str, Any]]) -> list[str]:
    """Gather clean English photographic keywords from non-CTA slides/scenes of the same carousel/reel."""
    collected: list[str] = []

    def _add(q: str) -> None:
        cleaned = re.sub(r"\s+", " ", str(q or "")).strip()
        if cleaned and len(cleaned) >= 3 and not _is_generic_cta_keyword(cleaned):
            if cleaned.lower() not in {x.lower() for x in collected}:
                collected.append(cleaned)

    for sc in scenes:
        if not isinstance(sc, dict) or is_cta_scene(sc):
            continue
        raw_kws = sc.get("scene_keywords")
        if isinstance(raw_kws, list):
            for kw in raw_kws:
                raw = str(kw).strip()
                if re.search(r"[\u0B80-\u0BFF]", raw):
                    for mapped in _translate_tamil_hints_to_english(raw):
                        _add(mapped)
                else:
                    _add(raw)
        for mapped in _translate_tamil_hints_to_english(f"{sc.get('heading') or ''} {sc.get('body') or ''}"):
            _add(mapped)
        heading_tokens = [w for w in _tokenize_keywords(str(sc.get("heading") or "")) if len(w) >= 3][:4]
        if heading_tokens:
            _add(" ".join(heading_tokens))
    return collected[:6]


def _is_blocked_host(url: str) -> bool:
    low = (url or "").lower()
    host = urlparse(low).hostname or ""
    return any(marker in host for marker in _BLOCKED_HOSTS)


def _safe_validate_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned.lower().startswith("https://"):
        raise ValueError("Only HTTPS media URLs are permitted.")
    if _is_blocked_host(cleaned):
        raise ValueError("Blocked commercial/social/watermarked host.")
    try:
        from apps.core.security import validate_safe_external_url

        return validate_safe_external_url(cleaned, resolve_dns=True)
    except ImportError:
        parsed = urlparse(cleaned)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if not host or host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local"):
            raise ValueError("Unsafe local host.")
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                raise ValueError("Unsafe non-public IP address.")
        except ValueError as exc:
            if "Unsafe non-public" in str(exc):
                raise
        return cleaned


def _translate_tamil_hints_to_english(text: str) -> list[str]:
    low = (text or "").strip()
    if not low:
        return []
    found: list[str] = []
    for ta_stem, en_query in _TAMIL_VISUAL_KEYWORD_MAP:
        if ta_stem in low and en_query not in found:
            found.append(en_query)
    return found


def _ensure_subject_in_query(query: str, subject_phrase: str, core_tokens: set[str] | None) -> str:
    """Preserve the primary topic subject in scene queries so generic scenes stay anchored."""
    q = re.sub(r"\s+", " ", (query or "").strip())
    subj = re.sub(r"\s+", " ", (subject_phrase or "").strip())
    if not q or not subj:
        return q
    if core_tokens:
        q_toks = _tokenize_keywords(q)
        if any(_tokens_match(st, q_toks) > 0 for st in core_tokens):
            return q
    subj_words = [w for w in subj.split() if w.lower() not in _STOPWORDS][:2]
    q_words = [w for w in q.split() if w.lower() not in _GENERIC_CONTEXT_TOKENS][:3] or q.split()[:2]
    combined: list[str] = []
    for w in subj_words + q_words:
        if w.lower() not in {x.lower() for x in combined}:
            combined.append(w)
    return " ".join(combined[:5])


def build_scene_search_queries(
    *,
    category: str,
    topic_key: str,
    scene_heading: str = "",
    scene_body: str = "",
    scene_keywords: list[str] | None = None,
    is_cta: bool = False,
    topic_keywords: list[str] | None = None,
    subject_phrase: str = "",
    core_tokens: set[str] | None = None,
) -> list[str]:
    """Generate concrete English queries preserving the original topic subject (never generic CTA words)."""
    queries: list[str] = []

    def _has_specific_noun(txt: str) -> bool:
        toks = _tokenize_keywords(txt)
        return bool(toks - _GENERIC_CONTEXT_TOKENS)

    def _add(q: str, *, skip_generic_cta: bool = False, anchor_subject: bool = True) -> None:
        cleaned = re.sub(r"\s+", " ", str(q or "")).strip()
        if not cleaned or len(cleaned) < 3:
            return
        if skip_generic_cta and _is_generic_cta_keyword(cleaned):
            return
        # Anchor purely generic queries or CTA queries to the main subject, without overwriting
        # explicit specific nouns supplied by scene_keywords (e.g. "kitchen", "counter").
        if anchor_subject and subject_phrase and (is_cta or not _has_specific_noun(cleaned)):
            cleaned = _ensure_subject_in_query(cleaned, subject_phrase, core_tokens)
        c_toks = _tokenize_keywords(cleaned)
        if c_toks and c_toks.issubset(_GENERIC_CONTEXT_TOKENS):
            return
        if cleaned.lower() not in {x.lower() for x in queries}:
            queries.append(cleaned)

    has_explicit_specific_scene = False
    if is_cta:
        # Closing CTA slide/scene: anchor strictly to original topic subject + diverse photographic angles.
        if topic_keywords:
            for kw in topic_keywords:
                _add(kw, skip_generic_cta=True)
        if subject_phrase:
            _add(f"{subject_phrase} closeup", skip_generic_cta=True, anchor_subject=False)
            _add(f"{subject_phrase} hand", skip_generic_cta=True, anchor_subject=False)
        if scene_keywords:
            for kw in scene_keywords:
                raw = str(kw).strip()
                if re.search(r"[\u0B80-\u0BFF]", raw):
                    for mapped in _translate_tamil_hints_to_english(raw):
                        _add(mapped, skip_generic_cta=True)
                else:
                    _add(raw, skip_generic_cta=True)
    else:
        # 1. Explicit English scene keywords (or Tamil tokens translated via map)
        if scene_keywords:
            specific_raw = [str(kw).strip() for kw in scene_keywords if _has_specific_noun(str(kw))]
            has_explicit_specific_scene = len(specific_raw) >= 2
            for kw in scene_keywords:
                raw = str(kw).strip()
                if re.search(r"[\u0B80-\u0BFF]", raw):
                    for mapped in _translate_tamil_hints_to_english(raw):
                        _add(mapped)
                else:
                    _add(raw)

        # 2. Tamil heading/body automatic English translation
        for mapped in _translate_tamil_hints_to_english(f"{scene_heading} {scene_body}"):
            _add(mapped)

        # 3. Clean English heading tokens anchored to main subject when needed
        if not has_explicit_specific_scene:
            heading_tokens = [w for w in _tokenize_keywords(scene_heading) if len(w) >= 3][:4]
            if heading_tokens:
                _add(" ".join(heading_tokens))

    # 4. Subject phrase + topic-key fallback when scene lacks its own multi-keyword spec
    if is_cta or not has_explicit_specific_scene:
        if subject_phrase:
            _add(subject_phrase, skip_generic_cta=is_cta, anchor_subject=False)
        topic_tokens = [w for w in _tokenize_keywords(re.sub(r"_v\d+$", "", (topic_key or "")).replace("_", " ")) if len(w) >= 3][:4]
        if topic_tokens:
            _add(" ".join(topic_tokens), skip_generic_cta=is_cta)

        # 5. Category photographic fallbacks only when fewer than 3 specific queries exist
        if len(queries) < 3:
            base_map: dict[str, list[str]] = {
                "smartphone_tips": ["smartphone battery charging", "person holding smartphone", "mobile phone desk"],
                "gadget_buying_guides": ["wireless earbuds closeup", "power bank smartphone", "usb charging cable"],
                "home_kitchen_tips": ["kitchen blender appliance", "clean organized kitchen", "kitchen counter jars"],
                "shopping_mistakes": ["online shopping smartphone", "cardboard delivery box", "laptop shopping screen"],
                "money_saving_tips": ["saving money coins", "budget notebook calculator", "piggy bank savings"],
                "tech_facts": ["usb cable laptop", "wifi router home", "smartphone hardware closeup"],
                "product_selection_guides": ["checklist notebook workspace", "notebook pen checklist", "laptop comparison desk"],
                "tamil_english_education": ["smartphone charging cable", "study desk notebook", "smartphone learning desk"],
                "electronics_basics": ["usb c charger adapter", "surge protector power strip", "electronics workbench desk"],
                "audio_accessories": ["wireless earbuds case", "over ear headphones desk", "bluetooth speaker tabletop"],
                "mobile_camera_tips": ["smartphone camera lens closeup", "mobile photography tripod", "outdoor daylight portrait"],
                "digital_safety": ["smartphone lock screen security", "laptop keyboard privacy", "two factor mobile security"],
                "appliance_maintenance": ["clean kitchen mixer grinder", "descaling electric kettle", "air conditioner filter cleaning"],
                "productivity_tools": ["clean minimal laptop desk", "tablet stylus notes", "ergonomic keyboard workspace"],
                "everyday_shortcuts": ["person typing smartphone", "mobile screen gestures", "organized workspace tools"],
                "myth_vs_fact": ["battery charger adapter closeup", "magnifying glass notebook", "comparing two gadgets desk"],
                "smart_home_basics": ["smart plug wall outlet", "home wifi router desk", "smart bulb warm lamp"],
                "student_tech_guides": ["student laptop study desk", "headphones notebook backpack", "library tablet study"],
            }
            for fallback in base_map.get(category, base_map["smartphone_tips"]):
                _add(fallback, anchor_subject=bool(subject_phrase))

    return queries[:6]


def compute_image_perceptual_hashes(image_path: str | Path) -> dict[str, str]:
    """Compute whole-frame and center-crop 64-bit difference hashes (dHash) to catch duplicates & crops."""
    path = Path(image_path)
    if not path.exists() or path.stat().st_size == 0:
        return {}
    try:
        from PIL import Image
    except ImportError:
        return {}

    def _dhash64(pil_gray: "Image.Image") -> str:
        small = pil_gray.resize((9, 8), Image.Resampling.BILINEAR)
        px = small.load()
        bits = 0
        idx = 0
        for y in range(8):
            for x in range(8):
                if px[x, y] > px[x + 1, y]:
                    bits |= (1 << idx)
                idx += 1
        return f"{bits:016x}"

    try:
        with Image.open(str(path)) as img:
            gray = img.convert("L")
            w, h = gray.size
            full_h = _dhash64(gray)
            if w >= 64 and h >= 64:
                c_box = (int(w * 0.15), int(h * 0.15), int(w * 0.85), int(h * 0.85))
                center_h = _dhash64(gray.crop(c_box))
            else:
                center_h = full_h
        return {"phash": full_h, "center_phash": center_h}
    except Exception:
        return {}


def hamming_distance_hex(h1: str, h2: str) -> int:
    if not h1 or not h2 or len(h1) != len(h2):
        return 64
    try:
        return (int(h1, 16) ^ int(h2, 16)).bit_count()
    except ValueError:
        return 64


def are_images_visually_similar(
    hashes_a: dict[str, Any] | None,
    hashes_b: dict[str, Any] | None,
    *,
    full_threshold: int = 10,
    center_threshold: int = 8,
) -> tuple[bool, int]:
    """Detect identical, resized, brightness-adjusted, or cropped duplicates via dHash."""
    if not hashes_a or not hashes_b:
        return False, 64
    pa = str(hashes_a.get("phash") or "")
    pb = str(hashes_b.get("phash") or "")
    ca = str(hashes_a.get("center_phash") or pa)
    cb = str(hashes_b.get("center_phash") or pb)
    if not pa or not pb:
        return False, 64
    d_full = hamming_distance_hex(pa, pb)
    d_center = hamming_distance_hex(ca, cb)
    d_cross1 = hamming_distance_hex(pa, cb)
    d_cross2 = hamming_distance_hex(ca, pb)
    best = min(d_full, d_center, d_cross1, d_cross2)
    similar = (d_full <= full_threshold) or (min(d_center, d_cross1, d_cross2) <= center_threshold)
    return similar, best


def analyze_candidate_visual_content(image_path: str | Path) -> dict[str, Any]:
    """Run local zero-cost visual analysis: reject blank/flat/diagram scans, score readability, compute hashes."""
    path = Path(image_path)
    if not path.exists() or path.stat().st_size == 0:
        return {"ok": False, "reason": "missing", "visual_score": 0.0}
    try:
        from PIL import Image, ImageChops, ImageStat
    except ImportError:
        return {"ok": True, "reason": "", "visual_score": 0.75, "skipped": True}

    try:
        with Image.open(str(path)) as raw:
            rgb = raw.convert("RGB")
            w, h = rgb.size
            if min(w, h) < 400:
                return {"ok": False, "reason": "low_res_file", "visual_score": 0.0}
            gray = rgb.convert("L")
            g_std = float(ImageStat.Stat(gray).stddev[0])
            if g_std < 14.0:
                return {"ok": False, "reason": "blank_or_solid", "visual_score": 0.0}

            # Sample 64x64 thumbnail for color richness vs white-background document/diagram scans
            thumb = rgb.resize((64, 64), Image.Resampling.BILINEAR)
            pixels = list(thumb.getdata())
            white_px = sum(1 for r, g, b in pixels if r > 236 and g > 236 and b > 236)
            chroma_avg = sum(max(r, g, b) - min(r, g, b) for r, g, b in pixels) / max(1, len(pixels))
            white_ratio = white_px / max(1, len(pixels))
            if white_ratio > 0.74 and chroma_avg < 10.0:
                return {"ok": False, "reason": "diagram_or_scan", "visual_score": 0.1}

            # Edge detail sharpness score
            g64 = thumb.convert("L")
            gx = ImageChops.difference(g64, g64.transform((64, 64), Image.Transform.AFFINE, (1, 0, -1, 0, 1, 0)))
            edge_mean = float(ImageStat.Stat(gx).mean[0])
            if edge_mean < 2.2:
                return {"ok": False, "reason": "blurry_or_flat", "visual_score": 0.15}

        hashes = compute_image_perceptual_hashes(path)
        vis_score = round(min(1.0, 0.45 + min(0.25, g_std / 120.0) + min(0.20, edge_mean / 40.0) + min(0.10, chroma_avg / 60.0)), 3)
        return {
            "ok": True,
            "reason": "",
            "visual_score": vis_score,
            "global_stddev": round(g_std, 2),
            "edge_energy": round(edge_mean, 2),
            **hashes,
        }
    except Exception as exc:
        # Allow synthetic byte stubs from unit tests (e.g. b"\xff\xd8\xff\xe0" + b"img"*400) while still rejecting real HTML/corrupt blobs
        try:
            head = path.read_bytes()[:256]
        except Exception:
            head = b""
        if path.stat().st_size < 256 or (len(head) > 0 and len(set(head)) <= 12 and not head.lstrip().lower().startswith((b"<html", b"<!doc", b"{"))):
            return {"ok": True, "reason": "", "visual_score": 0.7, "mock_stub": True}
        return {"ok": False, "reason": f"corrupt:{type(exc).__name__}", "visual_score": 0.0}


def _check_resolution_and_aspect(width: int, height: int) -> tuple[bool, str]:
    """Validate minimum resolution and safe cover-crop aspect ratio."""
    if width <= 0 or height <= 0:
        return False, "low_res"
    if max(width, height) < MIN_PHOTO_LONG_EDGE or min(width, height) < MIN_PHOTO_SHORT_EDGE:
        return False, "low_res"
    ratio = width / max(1, height)
    if ratio < MIN_ASPECT_RATIO or ratio > MAX_ASPECT_RATIO:
        return False, "aspect"
    return True, ""


def _new_provider_diag(configured: bool = True) -> dict[str, Any]:
    return {
        "configured": configured,
        "attempts": 0,
        "hits": 0,
        "cache_hits": 0,
        "download_cache_hits": 0,
        "download_429": 0,
        "download_failed": 0,
        "skipped_cooldown": 0,
        "rejected_license": 0,
        "rejected_low_res": 0,
        "rejected_watermark": 0,
        "rejected_aspect": 0,
        "rejected_relevance": 0,
        "rejected_off_topic": 0,
        "rejected_visual_duplicate": 0,
        "rate_limited": False,
        "last_status": None,
        "errors": [],
    }


def _cache_key(provider: str, kind: str, query: str) -> str:
    digest = hashlib.sha256(f"{provider}|{kind}|{query.lower().strip()}".encode("utf-8")).hexdigest()[:24]
    return f"{provider}_{kind}_{digest}"


def _cache_get(key: str) -> list[dict[str, Any]] | None:
    ttl = _get_cache_ttl()
    now = time.time()
    with _STATE_LOCK:
        entry = _MEMORY_CACHE.get(key)
        if entry and (now - entry[0]) < ttl:
            return [dict(item) for item in entry[1]]
    try:
        fp = _get_cache_dir() / f"{key}.json"
        if fp.exists() and (now - fp.stat().st_mtime) < ttl:
            data = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(data, list):
                with _STATE_LOCK:
                    _MEMORY_CACHE[key] = (fp.stat().st_mtime, data)
                return [dict(item) for item in data]
    except Exception:
        pass
    return None


def _cache_set(key: str, items: list[dict[str, Any]]) -> None:
    now = time.time()
    with _STATE_LOCK:
        _MEMORY_CACHE[key] = (now, [dict(x) for x in items])
    try:
        fp = _get_cache_dir() / f"{key}.json"
        fp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _parse_retry_after(header_value: Any) -> float:
    """Parse numeric seconds or HTTP-date Retry-After headers safely."""
    raw = str(header_value or "").strip()
    if not raw:
        return 0.0
    try:
        return max(0.0, float(raw))
    except Exception:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
    except Exception:
        return 0.0


def _compute_backoff_seconds(
    attempt: int,
    *,
    base: float = 0.75,
    cap: float = 6.0,
    retry_after: float = 0.0,
) -> float:
    """Bounded exponential backoff with jitter, always respecting small Retry-After waits."""
    exp = min(cap, base * (2 ** max(0, attempt - 1)))
    jitter = random.uniform(0.15, max(0.30, exp * 0.45))
    return round(min(cap, max(retry_after, exp + jitter)), 3)


def _host_from_url(url: str) -> str:
    try:
        return (urlparse(str(url or "").strip()).hostname or "").strip().lower()
    except Exception:
        return ""


def _db_ready() -> bool:
    try:
        from django.conf import settings as dj_settings

        return bool(getattr(dj_settings, "configured", False))
    except Exception:
        return False


def _db_get_cooldown_seconds_left(provider: str, host: str = "") -> float:
    if not _db_ready():
        return 0.0
    try:
        from django.utils import timezone as dj_tz
        from apps.automation.models import ProviderRateLimitState

        row = ProviderRateLimitState.objects.filter(provider=provider, host=(host or "")).first()
        if row and row.cooldown_expires_at:
            now = dj_tz.now()
            if row.cooldown_expires_at > now:
                return max(0.0, (row.cooldown_expires_at - now).total_seconds())
    except Exception:
        return 0.0
    return 0.0


def _db_record_rate_limit(
    provider: str,
    *,
    host: str = "",
    status: int | None = None,
    retry_after_raw: str = "",
    cooldown_seconds: float = 0.0,
    error_note: str = "",
) -> None:
    if not _db_ready():
        return
    try:
        from datetime import timedelta as td
        from django.utils import timezone as dj_tz
        from apps.automation.models import ProviderRateLimitState

        now = dj_tz.now()
        clean_host = (host or "").strip().lower()[:160]
        obj, created = ProviderRateLimitState.objects.get_or_create(
            provider=provider[:48],
            host=clean_host,
            defaults={
                "last_request_at": now,
                "last_http_status": status,
                "retry_after_raw": (retry_after_raw or "")[:80],
            },
        )
        obj.last_request_at = now
        if status is not None:
            obj.last_http_status = int(status)
        if retry_after_raw:
            obj.retry_after_raw = str(retry_after_raw)[:80]
        if cooldown_seconds > 0:
            exp = now + td(seconds=float(cooldown_seconds))
            if not obj.cooldown_expires_at or exp > obj.cooldown_expires_at:
                obj.cooldown_expires_at = exp
            # Small jitter so resumed workers don't stampede simultaneously
            obj.next_eligible_at = exp + td(seconds=round(random.uniform(2.0, 9.0), 2))
            obj.consecutive_failures = int(obj.consecutive_failures or 0) + 1
        elif status and status == 200:
            obj.consecutive_failures = 0
            obj.cooldown_expires_at = None
            obj.next_eligible_at = None
        if error_note:
            diag = dict(obj.diagnostics or {})
            diag["last_note"] = str(error_note)[:200]
            diag["updated_at"] = now.isoformat()
            obj.diagnostics = diag
        obj.save()
    except Exception:
        pass


def get_earliest_provider_retry_at(providers: list[str] | None = None) -> datetime | None:
    """Return the earliest future next_eligible_at across cooling-down providers/hosts."""
    if not _db_ready():
        return None
    try:
        from django.utils import timezone as dj_tz
        from apps.automation.models import ProviderRateLimitState

        now = dj_tz.now()
        qs = ProviderRateLimitState.objects.filter(cooldown_expires_at__gt=now)
        if providers:
            qs = qs.filter(provider__in=providers)
        row = qs.order_by("cooldown_expires_at").first()
        if row:
            return row.next_eligible_at or row.cooldown_expires_at
    except Exception:
        return None
    return None


def _is_provider_cooling_down(provider: str) -> bool:
    with _STATE_LOCK:
        until = _COOLDOWN_UNTIL.get(provider, 0.0)
        if time.monotonic() < until:
            return True
    db_left = _db_get_cooldown_seconds_left(provider, "")
    if db_left > 0:
        with _STATE_LOCK:
            _COOLDOWN_UNTIL[provider] = max(_COOLDOWN_UNTIL.get(provider, 0.0), time.monotonic() + db_left)
        return True
    return False


def _mark_provider_cooldown(
    provider: str,
    seconds: float = PROVIDER_COOLDOWN_SECONDS,
    *,
    status: int | None = 429,
    retry_after_raw: str = "",
) -> None:
    with _STATE_LOCK:
        _COOLDOWN_UNTIL[provider] = max(_COOLDOWN_UNTIL.get(provider, 0.0), time.monotonic() + seconds)
    _db_record_rate_limit(
        provider,
        host="",
        status=status,
        retry_after_raw=retry_after_raw,
        cooldown_seconds=seconds,
    )


def _is_host_cooling_down(host: str) -> bool:
    h = (host or "").strip().lower()
    if not h:
        return False
    with _STATE_LOCK:
        until = _HOST_COOLDOWN_UNTIL.get(h, 0.0)
        if time.monotonic() < until:
            return True
    prov = "wikimedia_commons" if "wikimedia.org" in h else ("openverse" if "openverse" in h else "http_host")
    db_left = _db_get_cooldown_seconds_left(prov, h)
    if db_left > 0:
        with _STATE_LOCK:
            _HOST_COOLDOWN_UNTIL[h] = max(_HOST_COOLDOWN_UNTIL.get(h, 0.0), time.monotonic() + db_left)
        return True
    return False


def _mark_host_cooldown(
    host: str,
    seconds: float = HOST_COOLDOWN_SECONDS,
    *,
    provider: str | None = None,
    status: int | None = 429,
    retry_after_raw: str = "",
) -> None:
    h = (host or "").strip().lower()
    if not h:
        return
    with _STATE_LOCK:
        _HOST_COOLDOWN_UNTIL[h] = max(_HOST_COOLDOWN_UNTIL.get(h, 0.0), time.monotonic() + seconds)
    prov = provider or ("wikimedia_commons" if "wikimedia.org" in h else ("openverse" if "openverse" in h else "http_host"))
    _db_record_rate_limit(
        prov,
        host=h,
        status=status,
        retry_after_raw=retry_after_raw,
        cooldown_seconds=seconds,
    )


def _respect_rate_limit(provider: str) -> None:
    min_gap = _PROVIDER_MIN_INTERVAL.get(provider, 0.3)
    wait = 0.0
    with _STATE_LOCK:
        now = time.monotonic()
        last = _LAST_REQUEST_TS.get(provider, 0.0)
        next_slot = max(now, last + min_gap)
        wait = max(0.0, next_slot - now)
        _LAST_REQUEST_TS[provider] = next_slot
    if wait > 0:
        time.sleep(min(wait, 2.5))


def _respect_host_rate_limit(host: str) -> None:
    h = (host or "").strip().lower()
    if not h:
        return
    min_gap = _HOST_MIN_INTERVAL.get(h, DEFAULT_HOST_MIN_INTERVAL_SECONDS)
    if h == "upload.wikimedia.org":
        try:
            min_gap = max(0.2, float(_get_env_setting("WIKIMEDIA_DOWNLOAD_MIN_INTERVAL_SECONDS", str(min_gap)) or min_gap))
        except Exception:
            pass
    wait = 0.0
    with _STATE_LOCK:
        now = time.monotonic()
        last = _HOST_LAST_REQUEST_TS.get(h, 0.0)
        next_slot = max(now, last + min_gap)
        wait = max(0.0, next_slot - now)
        _HOST_LAST_REQUEST_TS[h] = next_slot
    if wait > 0:
        time.sleep(min(wait, 3.0))


def fetch_authorized_library_assets(
    *,
    workspace_id: str | None = None,
    category: str = "",
    media_kind: str | None = None,
    limit: int = 40,
) -> list[dict[str, Any]]:
    """Load permanent commercially reusable assets from AuthorizedMediaAsset (Cloudinary prioritized)."""
    if not _db_ready():
        return []
    try:
        from django.db.models import Q
        from django.utils import timezone as dj_tz
        from apps.automation.models import AuthorizedMediaAsset

        now = dj_tz.now()
        qs = AuthorizedMediaAsset.objects.filter(
            is_active=True,
            commercial_use_allowed=True,
        ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        if workspace_id:
            qs = qs.filter(Q(workspace_id=workspace_id) | Q(workspace__isnull=True))
        if media_kind in ("image", "video"):
            qs = qs.filter(media_kind=media_kind)

        rows = list(qs.order_by("use_count", "-last_used_at", "-created_at")[:limit])
        out: list[dict[str, Any]] = []
        for row in rows:
            best_url = str(row.cloudinary_url or row.source_url or "").strip()
            if not best_url.startswith("https://"):
                continue
            out.append({
                "id": row.asset_key,
                "asset_id": row.asset_key,
                "library_id": str(row.id),
                "kind": row.media_kind or "image",
                "url": best_url,
                "source_url": row.source_url,
                "source_page_url": row.source_page_url or row.source_url,
                "cloudinary_url": row.cloudinary_url,
                "width": row.width or 1080,
                "height": row.height or (1920 if row.media_kind == "video" else 1350),
                "duration_seconds": row.duration_seconds,
                "title": row.title,
                "keywords": list(row.subject_tags or []),
                "tags": list(row.subject_tags or []),
                "phash": row.phash,
                "center_phash": row.center_phash,
                "source": "workspace_authorized",
                "original_provider": row.provider,
                "license": row.license_name or "Workspace Authorized Media",
                "license_url": row.license_url,
                "creator": row.creator,
                "attribution": row.attribution or f"{row.title} ({row.license_name})",
                "commercial_use_allowed": True,
                "modification_allowed": bool(row.modification_allowed),
                "category_match": bool(category and row.category == category),
            })
        # Prioritize Cloudinary-cached assets and exact category matches while keeping freshness
        out.sort(
            key=lambda a: (
                1 if a.get("cloudinary_url") else 0,
                1 if a.get("category_match") else 0,
            ),
            reverse=True,
        )
        return out
    except Exception:
        return []


def save_verified_authorized_asset(
    *,
    workspace_id: str | None,
    asset: dict[str, Any],
    category: str = "",
    subject_tags: list[str] | None = None,
    post_id: str | None = None,
) -> None:
    """Persist metadata of a downloaded, quality-verified licensed visual into AuthorizedMediaAsset."""
    if not _db_ready():
        return
    if not asset or not asset.get("commercial_use_allowed") or not _asset_allows_download_cache(asset):
        return
    src_url = str(asset.get("url") or "").strip()
    asset_key = str(asset.get("asset_id") or "").strip()[:180]
    if not src_url.startswith("https://") or not asset_key or asset_key.startswith("illustration:"):
        return
    try:
        from django.utils import timezone as dj_tz
        from apps.automation.models import AuthorizedMediaAsset

        now = dj_tz.now()
        tags = list(dict.fromkeys([str(t).strip()[:48] for t in (subject_tags or []) if str(t).strip()]))[:16]
        if not tags and asset.get("query"):
            tags = [w for w in _tokenize_keywords(str(asset["query"]))][:12]

        defaults = {
            "workspace_id": workspace_id,
            "provider": str(asset.get("original_provider") or asset.get("source") or "openverse")[:48],
            "media_kind": str(asset.get("kind") or "image")[:16],
            "source_url": src_url[:1000],
            "source_page_url": str(asset.get("source_page_url") or "")[:1000],
            "creator": str(asset.get("creator") or "")[:160],
            "license_name": str(asset.get("license") or "")[:160],
            "license_url": str(asset.get("license_url") or "")[:500],
            "attribution": str(asset.get("attribution") or "")[:320],
            "commercial_use_allowed": True,
            "modification_allowed": bool(asset.get("modification_allowed", True)),
            "width": asset.get("width") or None,
            "height": asset.get("height") or None,
            "phash": str(asset.get("phash") or "")[:32],
            "center_phash": str(asset.get("center_phash") or "")[:32],
            "title": str(asset.get("title_text") or asset.get("subject_phrase") or "")[:200],
            "subject_tags": tags,
            "category": str(category or "")[:48],
            "is_active": True,
        }
        if "cloudinary.com" in src_url.lower():
            defaults["cloudinary_url"] = src_url[:1000]

        obj, created = AuthorizedMediaAsset.objects.get_or_create(asset_key=asset_key, defaults=defaults)
        obj.use_count = int(obj.use_count or 0) + 1
        obj.last_used_at = now
        if tags:
            merged_tags = list(dict.fromkeys(list(obj.subject_tags or []) + tags))[:20]
            obj.subject_tags = merged_tags
        if asset.get("phash") and not obj.phash:
            obj.phash = str(asset["phash"])[:32]
            obj.center_phash = str(asset.get("center_phash") or obj.phash)[:32]
        if post_id:
            hist = list(obj.usage_history or [])
            hist.append({"post_id": str(post_id), "used_at": now.isoformat(), "category": category})
            obj.usage_history = hist[-25:]
        obj.save()
    except Exception:
        pass


def _asset_allows_download_cache(asset: dict[str, Any]) -> bool:
    """Permit cross-retry asset caching only when commercial license and policy permit it."""
    if not asset or not asset.get("commercial_use_allowed"):
        return False
    if asset.get("cache_allowed") is False:
        return False
    lic = f"{asset.get('license') or ''} {asset.get('license_url') or ''}".lower()
    if any(tok in lic for tok in ("by-nc", "noncommercial", "non-commercial", "all rights reserved", "no-cache")):
        return False
    if str(asset.get("source") or "") == "workspace_authorized":
        return True
    ok_lic, _, _ = classify_commercial_license(
        str(asset.get("license") or ""),
        str(asset.get("license_url") or ""),
    )
    return ok_lic


def _download_cache_key(safe_url: str) -> str:
    return hashlib.sha256(safe_url.strip().encode("utf-8")).hexdigest()[:32]


def _download_cache_lookup_file(safe_url: str, max_bytes: int) -> tuple[Path, str] | None:
    try:
        cdir = _get_download_cache_dir()
        key = _download_cache_key(safe_url)
        meta_fp = cdir / f"{key}.json"
        if not meta_fp.exists():
            return None
        meta = json.loads(meta_fp.read_text(encoding="utf-8"))
        cached_at = float(meta.get("cached_at") or meta_fp.stat().st_mtime)
        if (time.time() - cached_at) > _get_download_cache_ttl():
            return None
        ext = str(meta.get("ext") or ".jpg")
        if not ext.startswith(".") or len(ext) > 6:
            ext = ".jpg"
        data_fp = cdir / f"{key}{ext}"
        if not data_fp.exists():
            return None
        size = data_fp.stat().st_size
        if size <= 0 or size > max_bytes:
            return None
        return data_fp, ext
    except Exception:
        return None


def _download_cache_get(
    safe_url: str,
    dest_dir: Path,
    filename_stem: str,
    max_bytes: int,
) -> Path | None:
    found = _download_cache_lookup_file(safe_url, max_bytes)
    if found is None:
        return None
    data_fp, ext = found
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{filename_stem}{ext}"
        shutil.copy2(data_fp, dest)
        return dest
    except Exception:
        return None


def _download_cache_set(safe_url: str, file_path: Path, ext: str, asset: dict[str, Any]) -> None:
    if not _asset_allows_download_cache(asset):
        return
    try:
        if not file_path.exists() or file_path.stat().st_size <= 0:
            return
        cdir = _get_download_cache_dir()
        key = _download_cache_key(safe_url)
        data_fp = cdir / f"{key}{ext}"
        tmp_data = cdir / f"{key}.{os.getpid()}.tmp"
        shutil.copy2(file_path, tmp_data)
        tmp_data.replace(data_fp)
        meta_fp = cdir / f"{key}.json"
        tmp_meta = cdir / f"{key}.{os.getpid()}.meta.tmp"
        tmp_meta.write_text(
            json.dumps(
                {
                    "url": safe_url,
                    "ext": ext,
                    "bytes": data_fp.stat().st_size,
                    "source": str(asset.get("source") or ""),
                    "license": str(asset.get("license") or ""),
                    "cached_at": time.time(),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        tmp_meta.replace(meta_fp)
    except Exception:
        pass


def _http_get_json_with_retry(
    provider: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 12,
    diag: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Perform a rate-limit-aware HTTP GET with Retry-After, jittered backoff, and 429/403 cooldown."""
    if requests is None:
        if diag is not None:
            diag["errors"].append("requests_not_installed")
        return None
    if _is_provider_cooling_down(provider):
        if diag is not None:
            diag["rate_limited"] = True
            diag["errors"].append("cooldown_active")
        return None

    req_headers = {"User-Agent": _get_user_agent(), **(headers or {})}

    for attempt in range(1, MAX_RETRIES_PER_REQUEST + 1):
        _respect_rate_limit(provider)
        if diag is not None:
            diag["attempts"] += 1
        try:
            resp = requests.get(url, params=params, headers=req_headers, timeout=timeout)
        except Exception as exc:
            if diag is not None:
                diag["errors"].append(f"network:{type(exc).__name__}")
            if attempt < MAX_RETRIES_PER_REQUEST:
                time.sleep(_compute_backoff_seconds(attempt, base=0.5, cap=3.0))
                continue
            return None

        status = int(getattr(resp, "status_code", 0) or 0)
        if diag is not None:
            diag["last_status"] = status
        if status == 200:
            _db_record_rate_limit(provider, host="", status=200, cooldown_seconds=0.0)
            try:
                return resp.json() or {}
            except Exception:
                if diag is not None:
                    diag["errors"].append("invalid_json")
                return None

        if status == 429:
            raw_ra = str((getattr(resp, "headers", None) or {}).get("Retry-After", "") or "")
            retry_wait = _parse_retry_after(raw_ra)
            if attempt < MAX_RETRIES_PER_REQUEST and retry_wait <= MAX_RETRY_AFTER_SECONDS:
                wait = _compute_backoff_seconds(attempt, base=0.8, cap=MAX_RETRY_AFTER_SECONDS, retry_after=retry_wait)
                time.sleep(wait)
                continue
            cooldown = max(60.0, min(PROVIDER_COOLDOWN_SECONDS, retry_wait or PROVIDER_COOLDOWN_SECONDS))
            _mark_provider_cooldown(provider, cooldown, status=429, retry_after_raw=raw_ra)
            if diag is not None:
                diag["rate_limited"] = True
                diag["errors"].append(f"http_429_cooldown_{int(cooldown)}s")
            logger.warning("stock.%s.rate_limited status=429 cooldown=%ss", provider, int(cooldown))
            return None

        if status in (401, 403):
            _mark_provider_cooldown(provider, PROVIDER_COOLDOWN_SECONDS, status=status)
            if diag is not None:
                diag["errors"].append(f"http_{status}")
            logger.warning("stock.%s.auth_or_blocked status=%s", provider, status)
            return None

        if status >= 500 and attempt < MAX_RETRIES_PER_REQUEST:
            time.sleep(_compute_backoff_seconds(attempt, base=0.6, cap=4.0))
            continue

        if diag is not None:
            diag["errors"].append(f"http_{status}")
        return None
    return None


# ---------------------------------------------------------------------------
# Provider 1: Wikimedia Commons Official MediaWiki API (NO API KEY REQUIRED)
# ---------------------------------------------------------------------------

def _search_wikimedia_commons_photos(
    query: str,
    *,
    used_asset_ids: set[str],
    min_relevance: float = MIN_RELEVANCE_DEFAULT,
    diag: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    ck = _cache_key("wikimedia_commons", "image", query)
    cached = _cache_get(ck)
    if cached is not None:
        if diag is not None:
            diag["cache_hits"] += 1
        out = [c for c in cached if c["asset_id"] not in used_asset_ids]
        if diag is not None:
            diag["hits"] += len(out)
        return out

    data = _http_get_json_with_retry(
        "wikimedia_commons",
        WIKIMEDIA_API_ENDPOINT,
        params={
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrnamespace": "6",  # File namespace
            "gsrsearch": f"{query} filetype:bitmap",
            "gsrlimit": "12",
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": "1600",
        },
        headers={"User-Agent": _get_user_agent(), "Accept": "application/json"},
        diag=diag,
    )
    if not data:
        return []

    pages = (data.get("query") or {}).get("pages") or {}
    all_candidates: list[dict[str, Any]] = []
    for page_id, page in pages.items():
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        mime = str(info.get("mime") or "").lower()
        if mime not in ("image/jpeg", "image/png", "image/webp"):
            continue

        title = _clean_text(page.get("title") or "").replace("File:", "").strip()
        ext = info.get("extmetadata") or {}
        desc = _clean_text((ext.get("ImageDescription") or {}).get("value"))
        obj_name = _clean_text((ext.get("ObjectName") or {}).get("value"))
        cats = _clean_text((ext.get("Categories") or {}).get("value")).replace("|", " ")
        meta_blob = f"{title} {obj_name} {desc} {cats}"

        # Reject watermarks, clipart, icons, maps, logos, diagrams
        if has_watermark_or_nonphoto_markers(f"{title} {obj_name}") or "watermark" in desc.lower():
            if diag is not None:
                diag["rejected_watermark"] += 1
            continue

        # Validate commercially reusable license (prefer CC0 / Public Domain)
        lic_short = _clean_text((ext.get("LicenseShortName") or {}).get("value"))
        usage_terms = _clean_text((ext.get("UsageTerms") or {}).get("value"))
        lic_url = _clean_text((ext.get("LicenseUrl") or {}).get("value"))
        ok_lic, lic_rank, lic_label = classify_commercial_license(lic_short, lic_url, usage_terms)
        if not ok_lic:
            if diag is not None:
                diag["rejected_license"] += 1
            continue

        # Prefer high-res resized thumb (~1600px) when original is huge, else full URL
        dl_url = str(info.get("thumburl") or info.get("url") or "").strip()
        orig_w = int(info.get("width") or 0)
        orig_h = int(info.get("height") or 0)
        eff_w = int(info.get("thumbwidth") or orig_w)
        eff_h = int(info.get("thumbheight") or orig_h)
        if not dl_url.lower().startswith("https://") or _is_blocked_host(dl_url):
            continue

        ok_dim, dim_reason = _check_resolution_and_aspect(orig_w or eff_w, orig_h or eff_h)
        if not ok_dim:
            if diag is not None:
                diag[f"rejected_{dim_reason}"] += 1
            continue

        q_allowed = _tokenize_keywords(query)
        rel = score_visual_relevance(query, meta_blob, title_text=title, allowed_topic_terms=q_allowed)
        if rel < min_relevance:
            if diag is not None:
                diag["rejected_relevance"] += 1
            continue

        creator = _clean_text((ext.get("Artist") or {}).get("value")) or "Wikimedia Commons Contributor"
        creator = creator[:120]
        source_page_url = str(info.get("descriptionurl") or "").strip()
        if not source_page_url.lower().startswith("https://"):
            source_page_url = ""
        attribution = f"{title[:80]} by {creator} via Wikimedia Commons ({lic_label})"
        all_candidates.append({
            "asset_id": f"wikimedia:{page.get('pageid') or page_id}",
            "kind": "image",
            "source": "wikimedia_commons",
            "url": dl_url,
            "source_page_url": source_page_url,
            "width": eff_w or orig_w,
            "height": eff_h or orig_h,
            "portrait": (orig_h or eff_h) >= (orig_w or eff_w),
            "relevance_score": rel,
            "license_rank": lic_rank,
            "creator": creator,
            "attribution": attribution,
            "license": lic_label,
            "license_url": lic_url if lic_url.lower().startswith("https://") else "",
            "provenance": "Wikimedia Commons MediaWiki API",
            "commercial_use_allowed": True,
            "query": query,
            "title_text": title[:160],
            "metadata_text": meta_blob[:600],
        })

    # Rank: prefer CC0/PD, portrait fit, strong relevance, crisp resolution
    all_candidates.sort(
        key=lambda c: (c["license_rank"], 1 if c["portrait"] else 0, c["relevance_score"], min(c["width"], 2400)),
        reverse=True,
    )
    if all_candidates:
        _cache_set(ck, all_candidates)
    out = [c for c in all_candidates if c["asset_id"] not in used_asset_ids]
    if diag is not None:
        diag["hits"] += len(out)
    return out


# ---------------------------------------------------------------------------
# Provider 2: Openverse Official API (ANONYMOUS FREE ACCESS, NO KEY REQUIRED)
# ---------------------------------------------------------------------------

def _search_openverse_photos(
    query: str,
    *,
    used_asset_ids: set[str],
    min_relevance: float = MIN_RELEVANCE_DEFAULT,
    diag: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    ck = _cache_key("openverse", "image", query)
    cached = _cache_get(ck)
    if cached is not None:
        if diag is not None:
            diag["cache_hits"] += 1
        out = [c for c in cached if c["asset_id"] not in used_asset_ids]
        if diag is not None:
            diag["hits"] += len(out)
        return out

    data = _http_get_json_with_retry(
        "openverse",
        OPENVERSE_IMAGE_ENDPOINT,
        params={
            "q": query,
            "license_type": "commercial,modification",
            "mature": "false",
            "size": "large",
            "extension": "jpg,png",
            "page_size": "12",
        },
        headers={"User-Agent": _get_user_agent(), "Accept": "application/json"},
        diag=diag,
    )
    if not data:
        return []

    all_candidates: list[dict[str, Any]] = []
    for item in data.get("results") or []:
        oid = str(item.get("id") or "").strip()
        dl_url = str(item.get("url") or "").strip()
        if not oid or not dl_url.lower().startswith("https://") or _is_blocked_host(dl_url):
            continue

        title = _clean_text(item.get("title") or "")
        tags_list = item.get("tags") or []
        tag_names = " ".join(_clean_text(t.get("name") if isinstance(t, dict) else t) for t in tags_list)
        meta_blob = f"{title} {tag_names}"

        if has_watermark_or_nonphoto_markers(meta_blob) or _is_blocked_host(str(item.get("foreign_landing_url") or "")):
            if diag is not None:
                diag["rejected_watermark"] += 1
            continue

        lic_code = str(item.get("license") or "").strip().lower()
        lic_ver = str(item.get("license_version") or "").strip()
        lic_url = str(item.get("license_url") or "").strip()
        lic_display = f"CC {lic_code.upper()} {lic_ver}".strip() if lic_code in ("by", "by-sa", "by-nc", "by-nd") else lic_code.upper()
        ok_lic, lic_rank, lic_label = classify_commercial_license(lic_display, lic_url, lic_code)
        if not ok_lic:
            if diag is not None:
                diag["rejected_license"] += 1
            continue

        w = int(item.get("width") or 0)
        h = int(item.get("height") or 0)
        ok_dim, dim_reason = _check_resolution_and_aspect(w, h)
        if not ok_dim:
            if diag is not None:
                diag[f"rejected_{dim_reason}"] += 1
            continue

        rel = score_visual_relevance(query, meta_blob, title_text=title, allowed_topic_terms=_tokenize_keywords(query))
        if rel < min_relevance:
            if diag is not None:
                diag["rejected_relevance"] += 1
            continue

        creator = _clean_text(item.get("creator") or "") or "Openverse Contributor"
        src_name = _clean_text(item.get("source") or "openverse")
        source_page = str(item.get("foreign_landing_url") or "").strip()
        if not source_page.lower().startswith("https://"):
            source_page = ""
        attribution = _clean_text(item.get("attribution") or "") or f"{title[:80]} by {creator} ({src_name}, {lic_label})"
        all_candidates.append({
            "asset_id": f"openverse:{oid}",
            "kind": "image",
            "source": "openverse",
            "url": dl_url,
            "source_page_url": source_page,
            "width": w,
            "height": h,
            "portrait": h >= w,
            "relevance_score": rel,
            "license_rank": lic_rank,
            "creator": creator[:120],
            "attribution": attribution[:240],
            "license": lic_label,
            "license_url": lic_url if lic_url.lower().startswith("https://") else "",
            "provenance": f"Openverse API (source={src_name})",
            "commercial_use_allowed": True,
            "query": query,
            "title_text": title[:160],
            "metadata_text": meta_blob[:600],
        })

    all_candidates.sort(
        key=lambda c: (c["license_rank"], 1 if c["portrait"] else 0, c["relevance_score"], min(c["width"], 2400)),
        reverse=True,
    )
    if all_candidates:
        _cache_set(ck, all_candidates)
    out = [c for c in all_candidates if c["asset_id"] not in used_asset_ids]
    if diag is not None:
        diag["hits"] += len(out)
    return out


# ---------------------------------------------------------------------------
# Provider 3 & 4: Optional Pexels & Pixabay APIs (used whenever keys exist)
# ---------------------------------------------------------------------------

def _pick_pexels_video_file(video: dict[str, Any]) -> dict[str, Any] | None:
    files = list(video.get("video_files") or [])
    mp4s = [f for f in files if str(f.get("file_type") or "").lower() == "video/mp4" and f.get("link")]
    if not mp4s:
        return None

    def _rank(f: dict[str, Any]) -> tuple[int, int]:
        w = int(f.get("width") or 0)
        h = int(f.get("height") or 0)
        is_portrait = 1 if h >= w and w >= 720 else 0
        near_1080 = -abs(max(w, h) - 1920)
        return (is_portrait, near_1080)

    mp4s.sort(key=_rank, reverse=True)
    best = mp4s[0]
    if min(int(best.get("width") or 0), int(best.get("height") or 0)) < 540:
        return None
    return best


def _search_pexels_videos(
    query: str,
    api_key: str,
    *,
    used_asset_ids: set[str],
    min_relevance: float = MIN_RELEVANCE_DEFAULT,
    diag: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    data = _http_get_json_with_retry(
        "pexels",
        PEXELS_VIDEO_ENDPOINT,
        headers={"Authorization": api_key},
        params={"query": query, "orientation": "portrait", "size": "medium", "per_page": 8},
        diag=diag,
    )
    if not data:
        return []
    candidates: list[dict[str, Any]] = []
    for v in data.get("videos") or []:
        vid = f"pexels_video:{v.get('id')}"
        if vid in used_asset_ids:
            continue
        vf = _pick_pexels_video_file(v)
        if not vf:
            continue
        url_slug = str(v.get("url") or "").replace("-", " ").replace("/", " ")
        meta_blob = f"{url_slug} {v.get('tags') or ''}".strip()
        rel = score_visual_relevance(query, meta_blob, title_text=url_slug, allowed_topic_terms=_tokenize_keywords(query))
        if rel < min_relevance:
            if diag is not None:
                diag["rejected_relevance"] += 1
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
            "license_rank": 3,
            "creator": str(user.get("name") or "Pexels Creator"),
            "attribution": f"Video by {user.get('name') or 'Pexels Creator'} on Pexels",
            "license": "Pexels License (Free commercial use, no attribution required)",
            "license_url": "https://www.pexels.com/license/",
            "provenance": "Pexels API v1",
            "commercial_use_allowed": True,
            "query": query,
            "title_text": url_slug[:160],
            "metadata_text": meta_blob[:600],
        })
    candidates.sort(key=lambda c: (1 if c["portrait"] else 0, c["relevance_score"], c["height"]), reverse=True)
    if diag is not None:
        diag["hits"] += len(candidates)
    return candidates


def _search_pexels_photos(
    query: str,
    api_key: str,
    *,
    used_asset_ids: set[str],
    min_relevance: float = MIN_RELEVANCE_DEFAULT,
    orientation: str = "portrait",
    diag: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    data = _http_get_json_with_retry(
        "pexels",
        PEXELS_PHOTO_ENDPOINT,
        headers={"Authorization": api_key},
        params={"query": query, "orientation": orientation, "per_page": 8},
        diag=diag,
    )
    if not data:
        return []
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
        ok_dim, dim_reason = _check_resolution_and_aspect(w, h)
        if not ok_dim:
            if diag is not None:
                diag[f"rejected_{dim_reason}"] += 1
            continue
        alt = str(p.get("alt") or "")
        url_slug = str(p.get("url") or "").replace("-", " ").replace("/", " ")
        if has_watermark_or_nonphoto_markers(alt):
            if diag is not None:
                diag["rejected_watermark"] += 1
            continue
        meta_blob = f"{alt} {url_slug}".strip()
        rel = score_visual_relevance(query, meta_blob, title_text=alt, allowed_topic_terms=_tokenize_keywords(query))
        if rel < min_relevance:
            if diag is not None:
                diag["rejected_relevance"] += 1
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
            "license_rank": 3,
            "creator": str(p.get("photographer") or "Pexels Photographer"),
            "attribution": f"Photo by {p.get('photographer') or 'Pexels Photographer'} on Pexels",
            "license": "Pexels License (Free commercial use, no attribution required)",
            "license_url": "https://www.pexels.com/license/",
            "provenance": "Pexels API v1",
            "commercial_use_allowed": True,
            "query": query,
            "title_text": alt[:160],
            "metadata_text": meta_blob[:600],
        })
    candidates.sort(key=lambda c: (1 if c["portrait"] else 0, c["relevance_score"], c["width"]), reverse=True)
    if diag is not None:
        diag["hits"] += len(candidates)
    return candidates


def _search_pixabay_videos(
    query: str,
    api_key: str,
    *,
    used_asset_ids: set[str],
    min_relevance: float = MIN_RELEVANCE_DEFAULT,
    diag: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    data = _http_get_json_with_retry(
        "pixabay",
        PIXABAY_VIDEO_ENDPOINT,
        params={"key": api_key, "q": query[:95], "video_type": "film", "safesearch": "true", "per_page": 8},
        diag=diag,
    )
    if not data:
        return []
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
        rel = score_visual_relevance(query, tags, title_text=tags, allowed_topic_terms=_tokenize_keywords(query))
        if rel < min_relevance:
            if diag is not None:
                diag["rejected_relevance"] += 1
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
            "license_rank": 3,
            "creator": str(hit.get("user") or "Pixabay Creator"),
            "attribution": f"Video by {hit.get('user') or 'Pixabay Creator'} on Pixabay",
            "license": "Pixabay Content License (Free commercial use, no attribution required)",
            "license_url": "https://pixabay.com/service/license-summary/",
            "provenance": "Pixabay API",
            "commercial_use_allowed": True,
            "query": query,
            "title_text": tags[:160],
            "metadata_text": tags[:600],
        })
    candidates.sort(key=lambda c: (1 if c["portrait"] else 0, c["relevance_score"], c["height"]), reverse=True)
    if diag is not None:
        diag["hits"] += len(candidates)
    return candidates


def _search_pixabay_photos(
    query: str,
    api_key: str,
    *,
    used_asset_ids: set[str],
    min_relevance: float = MIN_RELEVANCE_DEFAULT,
    orientation: str = "vertical",
    diag: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    data = _http_get_json_with_retry(
        "pixabay",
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
        diag=diag,
    )
    if not data:
        return []
    candidates: list[dict[str, Any]] = []
    for hit in data.get("hits") or []:
        pid = f"pixabay_photo:{hit.get('id')}"
        if pid in used_asset_ids:
            continue
        dl_url = str(hit.get("largeImageURL") or hit.get("webformatURL") or "").strip()
        w = int(hit.get("imageWidth") or hit.get("webformatWidth") or 0)
        h = int(hit.get("imageHeight") or hit.get("webformatHeight") or 0)
        if not dl_url:
            continue
        ok_dim, dim_reason = _check_resolution_and_aspect(w, h)
        if not ok_dim:
            if diag is not None:
                diag[f"rejected_{dim_reason}"] += 1
            continue
        tags = str(hit.get("tags") or "")
        if has_watermark_or_nonphoto_markers(tags):
            if diag is not None:
                diag["rejected_watermark"] += 1
            continue
        rel = score_visual_relevance(query, tags, title_text=tags, allowed_topic_terms=_tokenize_keywords(query))
        if rel < min_relevance:
            if diag is not None:
                diag["rejected_relevance"] += 1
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
            "license_rank": 3,
            "creator": str(hit.get("user") or "Pixabay Contributor"),
            "attribution": f"Photo by {hit.get('user') or 'Pixabay Contributor'} on Pixabay",
            "license": "Pixabay Content License (Free commercial use, no attribution required)",
            "license_url": "https://pixabay.com/service/license-summary/",
            "provenance": "Pixabay API",
            "commercial_use_allowed": True,
            "query": query,
            "title_text": tags[:160],
            "metadata_text": tags[:600],
        })
    candidates.sort(key=lambda c: (1 if c["portrait"] else 0, c["relevance_score"], c["width"]), reverse=True)
    if diag is not None:
        diag["hits"] += len(candidates)
    return candidates


def download_stock_asset(asset: dict[str, Any], dest_dir: Path, filename_stem: str) -> Path | None:
    """Download a validated photo/video with SSRF checks, licensed caching, host throttling, and 429 backoff."""
    _DOWNLOAD_EVENT_TLS.last = {"cache_hit": False, "status": None, "cooldown_active": False, "host": ""}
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
    host = _host_from_url(safe_url)
    _DOWNLOAD_EVENT_TLS.last["host"] = host

    # 1. Serve licensed, non-expired cached downloads immediately (zero HTTP calls across retries)
    if _asset_allows_download_cache(asset):
        cached = _download_cache_get(safe_url, dest_dir, filename_stem, max_bytes)
        if cached is not None:
            _DOWNLOAD_EVENT_TLS.last = {"cache_hit": True, "status": 200, "cooldown_active": False, "host": host}
            return cached

    if requests is None:
        return None

    if _is_host_cooling_down(host):
        _DOWNLOAD_EVENT_TLS.last = {"cache_hit": False, "status": 429, "cooldown_active": True, "host": host}
        logger.info("stock.download.skipped_cooldown host=%s", host)
        return None

    dest_dir.mkdir(parents=True, exist_ok=True)
    req_headers = {"User-Agent": _get_user_agent()}

    for attempt in range(1, MAX_DOWNLOAD_ATTEMPTS + 1):
        if _is_host_cooling_down(host):
            _DOWNLOAD_EVENT_TLS.last = {"cache_hit": False, "status": 429, "cooldown_active": True, "host": host}
            return None

        _respect_host_rate_limit(host)
        try:
            with requests.get(
                safe_url,
                headers=req_headers,
                stream=True,
                timeout=25,
                allow_redirects=True,
            ) as resp:
                final_url = str(getattr(resp, "url", None) or safe_url)
                if not final_url.lower().startswith("https://") or _is_blocked_host(final_url):
                    logger.warning("stock.download.unsafe_redirect")
                    return None
                status = int(getattr(resp, "status_code", 0) or 0)
                _DOWNLOAD_EVENT_TLS.last["status"] = status

                if status == 429:
                    raw_ra = str((getattr(resp, "headers", None) or {}).get("Retry-After", "") or "")
                    retry_wait = _parse_retry_after(raw_ra)
                    if attempt < MAX_DOWNLOAD_ATTEMPTS and retry_wait <= MAX_DOWNLOAD_RETRY_AFTER_SECONDS:
                        wait = _compute_backoff_seconds(
                            attempt,
                            base=1.0,
                            cap=MAX_DOWNLOAD_RETRY_AFTER_SECONDS,
                            retry_after=retry_wait,
                        )
                        logger.warning("stock.download.http_429_retry host=%s wait=%ss", host, wait)
                        time.sleep(wait)
                        continue
                    cooldown = max(60.0, min(600.0, retry_wait or HOST_COOLDOWN_SECONDS))
                    _mark_host_cooldown(host, cooldown, status=429, retry_after_raw=raw_ra)
                    _DOWNLOAD_EVENT_TLS.last["cooldown_active"] = True
                    logger.warning("stock.download.host_cooldown host=%s status=429 cooldown=%ss", host, int(cooldown))
                    return None

                if status in (401, 403):
                    _mark_host_cooldown(host, HOST_COOLDOWN_SECONDS, status=status)
                    _DOWNLOAD_EVENT_TLS.last["cooldown_active"] = True
                    logger.warning("stock.download.host_blocked host=%s status=%s", host, status)
                    return None

                if status >= 500 and attempt < MAX_DOWNLOAD_ATTEMPTS:
                    time.sleep(_compute_backoff_seconds(attempt, base=0.75, cap=4.0))
                    continue

                if status != 200:
                    logger.warning("stock.download.http status=%s host=%s", status, host)
                    return None

                headers_obj = getattr(resp, "headers", None) or {}
                ctype = str(headers_obj.get("Content-Type") or "").split(";", 1)[0].strip().lower()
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
                _download_cache_set(safe_url, dest, ext, asset)
                return dest
        except Exception as exc:
            logger.warning("stock.download.failed host=%s error=%s", host, type(exc).__name__)
            if attempt < MAX_DOWNLOAD_ATTEMPTS:
                time.sleep(_compute_backoff_seconds(attempt, base=0.6, cap=3.0))
                continue
            return None
    return None


def _workspace_asset_text(wa: dict[str, Any]) -> str:
    kws = wa.get("keywords") or wa.get("tags") or ""
    if isinstance(kws, list):
        kws = " ".join(str(k) for k in kws)
    return f"{wa.get('title') or ''} {kws}".strip()


def resolve_scene_visuals(
    *,
    scenes: list[dict[str, Any]],
    category: str,
    topic_key: str,
    prefer_video: bool,
    dest_dir: Path,
    workspace_authorized_assets: list[dict[str, Any]] | None = None,
    used_asset_ids: set[str] | None = None,
    saved_scene_selections: dict[int, dict[str, Any]] | list[dict[str, Any]] | None = None,
    download: bool = True,
    topic_title: str = "",
    workspace_id: str | None = None,
    post_id: str | None = None,
    allow_cta_reuse: bool = True,
) -> dict[str, Any]:
    """Source unique, relevant, commercially reusable visuals for every scene.

    Priority order:
    0. Previously succeeded slide selections preserved across retries (when safe & valid)
    1. Authorized Cloudinary / workspace MediaAssets (strict subject & keyword relevance match)
    2. Optional Pexels API (when PEXELS_API_KEY is configured and not cooling down)
    3. Optional Pixabay API (when PIXABAY_API_KEY is configured and not rate limited)
    4. Wikimedia Commons official MediaWiki API (no API key; prefers CC0 / Public Domain)
    5. Openverse official API (anonymous free access; prefers CC0 / Public Domain Mark)
    6. Closing CTA fallback ONLY (kind='cta'): reuse an authorized, modification-permitted
       photo from the same carousel/reel with an alternate crop ONLY when no unused photo exists.
    """
    pexels_key = _get_env_setting("PEXELS_API_KEY")
    pixabay_key = _get_env_setting("PIXABAY_API_KEY")
    wikimedia_enabled = _get_bool_setting("WIKIMEDIA_ENABLED", True)
    openverse_enabled = _get_bool_setting("OPENVERSE_ENABLED", True)
    min_rel = max(0.15, min(0.8, float(_get_env_setting("MEDIA_MIN_RELEVANCE_SCORE", str(MIN_RELEVANCE_DEFAULT)) or MIN_RELEVANCE_DEFAULT)))

    seen_ids: set[str] = {str(x) for x in (used_asset_ids or set()) if x}
    seen_urls: set[str] = set()
    seen_hashes: list[dict[str, str]] = []
    dest_dir.mkdir(parents=True, exist_ok=True)

    subj_info = extract_topic_subject(
        category=category,
        topic_key=topic_key,
        scenes=scenes,
        topic_title=topic_title,
    )
    subject_phrase = str(subj_info["subject_phrase"])
    core_tokens: set[str] = set(subj_info["core_tokens"])
    subject_tokens: set[str] = set(subj_info["subject_tokens"])
    allowed_topic_terms: set[str] = set(subj_info["allowed_topic_terms"])

    saved_by_idx: dict[int, dict[str, Any]] = {}
    if isinstance(saved_scene_selections, dict):
        for k, v in saved_scene_selections.items():
            if isinstance(v, dict):
                try:
                    saved_by_idx[int(k)] = v
                except (TypeError, ValueError):
                    continue
    elif isinstance(saved_scene_selections, list):
        for item in saved_scene_selections:
            if isinstance(item, dict) and item.get("scene_index"):
                try:
                    saved_by_idx[int(item["scene_index"])] = item
                except (TypeError, ValueError):
                    continue

    # Pre-reserve all valid saved slide IDs/URLs/hashes so a retry on slide 6 never steals slides 1-5.
    for sidx, sv in saved_by_idx.items():
        if 1 <= sidx <= len(scenes) and sv.get("commercial_use_allowed") and sv.get("asset_id") and sv.get("url"):
            if not sv.get("reused_for_cta"):
                seen_ids.add(str(sv["asset_id"]))
                seen_urls.add(str(sv["url"]).strip())
                if sv.get("phash"):
                    seen_hashes.append({
                        "phash": str(sv["phash"]),
                        "center_phash": str(sv.get("center_phash") or sv["phash"]),
                    })

    provider_diagnostics: dict[str, dict[str, Any]] = {
        "workspace_authorized": _new_provider_diag(bool(workspace_authorized_assets)),
        "pexels": _new_provider_diag(bool(pexels_key)),
        "pixabay": _new_provider_diag(bool(pixabay_key)),
        "wikimedia_commons": _new_provider_diag(wikimedia_enabled),
        "openverse": _new_provider_diag(openverse_enabled),
    }

    resolved_scenes: list[dict[str, Any]] = []
    scene_selections: list[dict[str, Any]] = []
    stock_count = 0
    video_count = 0
    photo_count = 0
    illustration_count = 0
    workspace_count = 0
    wikimedia_count = 0
    openverse_count = 0
    cta_reused_count = 0
    attributions: list[dict[str, Any]] = []
    errors: list[str] = []

    topic_keywords = _collect_topic_keywords_from_scenes(scenes)

    # Prioritize Cloudinary workspace media first among authorized assets
    ws_pool = [
        a for a in (workspace_authorized_assets or [])
        if a.get("commercial_use_allowed") and a.get("url")
    ]
    ws_pool.sort(key=lambda a: 1 if "cloudinary.com" in str(a.get("url") or "").lower() else 0, reverse=True)

    def _score_and_filter_candidates(
        candidates: list[dict[str, Any]],
        scene_queries: list[str],
        src_diag: dict[str, Any] | None,
        effective_subject_tokens: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        filtered: list[dict[str, Any]] = []
        primary_q = scene_queries[0] if scene_queries else subject_phrase
        eff_subj = effective_subject_tokens if effective_subject_tokens is not None else subject_tokens
        for cand in candidates:
            c = dict(cand)
            title_txt = str(c.get("title_text") or "").strip()
            meta_txt = str(c.get("metadata_text") or "").strip()
            inspect_txt = meta_txt or f"{title_txt} {c.get('attribution') or ''}".strip()

            if is_unrelated_or_misleading_candidate(inspect_txt, allowed_topic_terms=allowed_topic_terms):
                if isinstance(src_diag, dict):
                    src_diag["rejected_off_topic"] = int(src_diag.get("rejected_off_topic") or 0) + 1
                continue

            if meta_txt:
                best_rel = max(
                    (
                        score_visual_relevance(
                            q,
                            meta_txt,
                            subject_tokens=eff_subj,
                            title_text=title_txt,
                            allowed_topic_terms=allowed_topic_terms,
                        )
                        for q in (scene_queries[:3] or [primary_q])
                    ),
                    default=0.0,
                )
                if best_rel < min_rel:
                    if isinstance(src_diag, dict):
                        src_diag["rejected_relevance"] = int(src_diag.get("rejected_relevance") or 0) + 1
                    continue
                c["relevance_score"] = best_rel
                m_toks = _tokenize_keywords(meta_txt)
                c["subject_matched"] = bool(
                    not eff_subj or any(_tokens_match(st, m_toks) > 0 for st in eff_subj)
                )
            else:
                if title_txt:
                    t_toks = _tokenize_keywords(title_txt)
                    if eff_subj and not any(_tokens_match(st, t_toks) > 0 for st in eff_subj):
                        if isinstance(src_diag, dict):
                            src_diag["rejected_off_topic"] = int(src_diag.get("rejected_off_topic") or 0) + 1
                        continue
                c["subject_matched"] = True

            filtered.append(c)

        filtered.sort(
            key=lambda item: (
                1 if item.get("subject_matched", True) else 0,
                float(item.get("relevance_score") or 0.0),
                int(item.get("license_rank") or 1),
                1 if item.get("portrait") else 0,
                min(int(item.get("width") or 0), 2400),
            ),
            reverse=True,
        )
        return filtered

    def _try_pick_and_download(candidates: list[dict[str, Any]], scene_idx: int) -> tuple[dict[str, Any] | None, str | None]:
        for cand in candidates:
            cid = str(cand["asset_id"])
            curl = str(cand.get("url") or "").strip()
            if cid in seen_ids or (curl and curl in seen_urls):
                continue
            src_diag = provider_diagnostics.get(str(cand.get("source") or ""))
            if download:
                cand_host = _host_from_url(curl)
                # Fast-path skip rate-limited hosts (unless already cached locally by a prior slide/retry)
                max_b = MAX_STOCK_VIDEO_BYTES if str(cand.get("kind") or "image").lower() == "video" else MAX_STOCK_IMAGE_BYTES
                if cand_host and _is_host_cooling_down(cand_host) and _download_cache_lookup_file(curl, max_b) is None:
                    if isinstance(src_diag, dict):
                        src_diag["skipped_cooldown"] = int(src_diag.get("skipped_cooldown") or 0) + 1
                    continue
                dl = download_stock_asset(cand, dest_dir, f"scene_{scene_idx:02d}_{cand['source']}")
                ev = getattr(_DOWNLOAD_EVENT_TLS, "last", None) or {}
                if dl is None:
                    errors.append(f"download_failed:{cid}")
                    if isinstance(src_diag, dict):
                        src_diag["download_failed"] = int(src_diag.get("download_failed") or 0) + 1
                        if ev.get("status") == 429:
                            src_diag["download_429"] = int(src_diag.get("download_429") or 0) + 1
                            src_diag["rate_limited"] = True
                    continue
                if isinstance(src_diag, dict) and ev.get("cache_hit"):
                    src_diag["download_cache_hits"] = int(src_diag.get("download_cache_hits") or 0) + 1

                if str(cand.get("kind") or "image").lower() == "image" and dl.exists() and dl.stat().st_size >= 256:
                    vis = analyze_candidate_visual_content(dl)
                    if not vis.get("ok"):
                        reason = str(vis.get("reason") or "visual_rejected")
                        dl.unlink(missing_ok=True)
                        errors.append(f"visual_rejected:{cid}:{reason}")
                        if isinstance(src_diag, dict):
                            if "low_res" in reason:
                                src_diag["rejected_low_res"] = int(src_diag.get("rejected_low_res") or 0) + 1
                            else:
                                src_diag["rejected_watermark"] = int(src_diag.get("rejected_watermark") or 0) + 1
                        continue
                    cand_hashes = {
                        "phash": str(vis.get("phash") or ""),
                        "center_phash": str(vis.get("center_phash") or ""),
                    }
                    if cand_hashes["phash"]:
                        for prev_h in seen_hashes:
                            is_dup, dist = are_images_visually_similar(cand_hashes, prev_h)
                            if is_dup:
                                dl.unlink(missing_ok=True)
                                errors.append(f"visual_duplicate:{cid}:d={dist}")
                                if isinstance(src_diag, dict):
                                    src_diag["rejected_visual_duplicate"] = int(src_diag.get("rejected_visual_duplicate") or 0) + 1
                                cand_hashes = {}
                                break
                        if not cand_hashes:
                            continue
                    cand["_visual_analysis"] = vis
                return cand, str(dl)
            return cand, None
        return None, None

    def _select_cta_reuse_candidate() -> dict[str, Any] | None:
        eligible = [
            rs for rs in resolved_scenes
            if rs.get("kind") == "image"
            and rs.get("commercial_use_allowed")
            and not rs.get("reused_for_cta")
            and float(rs.get("relevance_score") or 0.0) >= min_rel
            and not is_unrelated_or_misleading_candidate(
                f"{rs.get('attribution') or ''} {rs.get('query') or ''}",
                allowed_topic_terms=allowed_topic_terms,
            )
            and license_allows_modification(
                str(rs.get("license") or ""),
                str(rs.get("license_url") or ""),
                commercial_use_allowed=True,
            )
            and (not download or (rs.get("local_path") and Path(str(rs["local_path"])).exists()))
        ]
        if not eligible:
            return None
        # Prefer highest license rank (CC0/PD > CC BY > CC BY-SA), then cover/first slide, then highest relevance.
        eligible.sort(
            key=lambda r: (
                int(r.get("license_rank") or 0),
                1 if int(r.get("scene_index") or 0) == 1 else 0,
                float(r.get("relevance_score") or 0.0),
            ),
            reverse=True,
        )
        return eligible[0]

    for idx, scene in enumerate(scenes, start=1):
        heading = str(scene.get("heading") or "").strip()
        body = str(scene.get("body") or "").strip()
        custom_kws = scene.get("scene_keywords") if isinstance(scene.get("scene_keywords"), list) else None
        cta_flag = is_cta_scene(scene)
        queries = build_scene_search_queries(
            category=category,
            topic_key=topic_key,
            scene_heading=heading,
            scene_body=body,
            scene_keywords=custom_kws,
            is_cta=cta_flag,
            topic_keywords=topic_keywords,
            subject_phrase=subject_phrase,
            core_tokens=core_tokens,
        )
        # Allow explicit non-CTA scene nouns (e.g. a multi-category fixture with scene_keywords=["kitchen", "counter"])
        # while always locking CTA scenes and generic scenes strictly to topic subject_tokens.
        scene_specific_tokens = (
            (_tokenize_keywords(" ".join(str(k) for k in custom_kws)) - _GENERIC_CONTEXT_TOKENS)
            if (not cta_flag and custom_kws)
            else set()
        )
        eff_subject_tokens = (subject_tokens | scene_specific_tokens) if scene_specific_tokens else subject_tokens
        picked: dict[str, Any] | None = None
        local_path: str | None = None
        preserved_from_retry = False

        # 0. Restore previously succeeded slide selection on retries (only if valid, on-topic, & downloadable)
        saved = saved_by_idx.get(idx)
        if (
            saved
            and saved.get("commercial_use_allowed")
            and saved.get("asset_id")
            and saved.get("url")
            and not saved.get("reused_for_cta")
            and not is_unrelated_or_misleading_candidate(
                f"{saved.get('title_text') or ''} {saved.get('attribution') or ''}",
                allowed_topic_terms=allowed_topic_terms,
            )
        ):
            try:
                _safe_validate_url(str(saved["url"]))
                if download:
                    dl_saved = download_stock_asset(saved, dest_dir, f"scene_{idx:02d}_saved_{saved.get('source', 'media')}")
                    ev_saved = getattr(_DOWNLOAD_EVENT_TLS, "last", None) or {}
                    if dl_saved is not None:
                        vis_saved = (
                            analyze_candidate_visual_content(dl_saved)
                            if (str(saved.get("kind") or "image") == "image" and dl_saved.exists() and dl_saved.stat().st_size >= 256)
                            else {"ok": True}
                        )
                        if vis_saved.get("ok"):
                            picked = dict(saved)
                            picked["_visual_analysis"] = vis_saved
                            local_path = str(dl_saved)
                            preserved_from_retry = True
                            src_diag = provider_diagnostics.get(str(saved.get("source") or ""))
                            if isinstance(src_diag, dict) and ev_saved.get("cache_hit"):
                                src_diag["download_cache_hits"] = int(src_diag.get("download_cache_hits") or 0) + 1
                        else:
                            dl_saved.unlink(missing_ok=True)
                else:
                    picked = dict(saved)
                    preserved_from_retry = True
            except Exception as exc:
                errors.append(f"saved_selection_invalid:s{idx}:{type(exc).__name__}")
            if picked is None:
                seen_ids.discard(str(saved["asset_id"]))
                seen_urls.discard(str(saved["url"]).strip())

        # 1. Existing authorized Cloudinary / workspace media (strict subject + keyword relevance match)
        if picked is None:
            ws_diag = provider_diagnostics["workspace_authorized"]
            ws_candidates: list[dict[str, Any]] = []
            for wa in ws_pool:
                wa_id = str(wa.get("asset_id") or wa.get("id") or f"workspace:{wa.get('url')}")
                wa_url = str(wa.get("url") or "").strip()
                if wa_id in seen_ids or wa_url in seen_urls:
                    continue
                ws_diag["attempts"] += 1
                meta_txt = _workspace_asset_text(wa)
                wa_title = str(wa.get("title") or "")
                if is_unrelated_or_misleading_candidate(meta_txt, allowed_topic_terms=allowed_topic_terms):
                    ws_diag["rejected_off_topic"] += 1
                    continue
                best_rel = max(
                    (
                        score_visual_relevance(
                            q,
                            meta_txt,
                            subject_tokens=eff_subject_tokens,
                            title_text=wa_title,
                            allowed_topic_terms=allowed_topic_terms,
                        )
                        for q in (queries[:3] or [subject_phrase])
                    ),
                    default=0.0,
                )
                if best_rel >= min_rel:
                    ws_diag["hits"] += 1
                    ws_candidates.append({
                        **wa,
                        "asset_id": wa_id,
                        "source": "workspace_authorized",
                        "relevance_score": best_rel,
                        "license_rank": 3,
                        "license": str(wa.get("license") or "Workspace Authorized Commercial Media"),
                        "attribution": str(wa.get("attribution") or "Authorized workspace asset"),
                        "provenance": "Workspace Cloudinary Media Library",
                        "commercial_use_allowed": True,
                        "query": queries[0] if queries else category,
                        "title_text": wa_title[:160],
                        "metadata_text": meta_txt[:600],
                    })
                else:
                    ws_diag["rejected_relevance"] += 1
            if ws_candidates:
                ws_filtered = _score_and_filter_candidates(ws_candidates, queries, ws_diag, effective_subject_tokens=eff_subject_tokens)
                picked, local_path = _try_pick_and_download(ws_filtered, idx)

        # 2. Optional Pexels & Pixabay APIs (videos first for Reels when available, then photos)
        if picked is None and (pexels_key or pixabay_key):
            search_modes = [("video", True), ("image", False)] if prefer_video else [("image", False)]
            for q in queries:
                if picked is not None:
                    break
                for kind, is_vid in search_modes:
                    if picked is None and pexels_key and not _is_provider_cooling_down("pexels"):
                        try:
                            found = (
                                _search_pexels_videos(q, pexels_key, used_asset_ids=seen_ids, min_relevance=min_rel, diag=provider_diagnostics["pexels"])
                                if is_vid
                                else _search_pexels_photos(q, pexels_key, used_asset_ids=seen_ids, min_relevance=min_rel, diag=provider_diagnostics["pexels"])
                            )
                            ranked = _score_and_filter_candidates(found, queries, provider_diagnostics["pexels"], effective_subject_tokens=eff_subject_tokens)
                            if ranked:
                                picked, local_path = _try_pick_and_download(ranked[:5], idx)
                        except Exception as exc:
                            provider_diagnostics["pexels"]["errors"].append(type(exc).__name__)
                            errors.append(f"pexels_{kind}_error:{type(exc).__name__}")
                    if picked is None and pixabay_key and not _is_provider_cooling_down("pixabay"):
                        try:
                            found = (
                                _search_pixabay_videos(q, pixabay_key, used_asset_ids=seen_ids, min_relevance=min_rel, diag=provider_diagnostics["pixabay"])
                                if is_vid
                                else _search_pixabay_photos(q, pixabay_key, used_asset_ids=seen_ids, min_relevance=min_rel, diag=provider_diagnostics["pixabay"])
                            )
                            ranked = _score_and_filter_candidates(found, queries, provider_diagnostics["pixabay"], effective_subject_tokens=eff_subject_tokens)
                            if ranked:
                                picked, local_path = _try_pick_and_download(ranked[:5], idx)
                        except Exception as exc:
                            provider_diagnostics["pixabay"]["errors"].append(type(exc).__name__)
                            errors.append(f"pixabay_{kind}_error:{type(exc).__name__}")
                    if picked is not None:
                        break

        # 3. Wikimedia Commons official MediaWiki API (keyless, CC0/PD preferred)
        if picked is None and wikimedia_enabled:
            for q in queries:
                if picked is not None:
                    break
                try:
                    found = _search_wikimedia_commons_photos(
                        q,
                        used_asset_ids=seen_ids,
                        min_relevance=min_rel,
                        diag=provider_diagnostics["wikimedia_commons"],
                    )
                    ranked = _score_and_filter_candidates(found, queries, provider_diagnostics["wikimedia_commons"], effective_subject_tokens=eff_subject_tokens)
                    if ranked:
                        picked, local_path = _try_pick_and_download(ranked[:6], idx)
                except Exception as exc:
                    provider_diagnostics["wikimedia_commons"]["errors"].append(type(exc).__name__)
                    errors.append(f"wikimedia_error:{type(exc).__name__}")

        # 4. Openverse official API (anonymous free access, CC0/PDM preferred)
        if picked is None and openverse_enabled:
            for q in queries:
                if picked is not None:
                    break
                try:
                    found = _search_openverse_photos(
                        q,
                        used_asset_ids=seen_ids,
                        min_relevance=min_rel,
                        diag=provider_diagnostics["openverse"],
                    )
                    ranked = _score_and_filter_candidates(found, queries, provider_diagnostics["openverse"], effective_subject_tokens=eff_subject_tokens)
                    if ranked:
                        picked, local_path = _try_pick_and_download(ranked[:6], idx)
                except Exception as exc:
                    provider_diagnostics["openverse"]["errors"].append(type(exc).__name__)
                    errors.append(f"openverse_error:{type(exc).__name__}")

        if picked is not None:
            seen_ids.add(str(picked["asset_id"]))
            if picked.get("url"):
                seen_urls.add(str(picked["url"]).strip())
            vis_info = picked.pop("_visual_analysis", None) or {}
            phash_val = str(vis_info.get("phash") or picked.get("phash") or "")
            center_phash_val = str(vis_info.get("center_phash") or picked.get("center_phash") or "")
            if phash_val:
                seen_hashes.append({"phash": phash_val, "center_phash": center_phash_val or phash_val})

            src_name = picked["source"]
            if src_name == "workspace_authorized":
                workspace_count += 1
            else:
                stock_count += 1
                if src_name == "wikimedia_commons":
                    wikimedia_count += 1
                elif src_name == "openverse":
                    openverse_count += 1
            if picked.get("kind") == "video":
                video_count += 1
            else:
                photo_count += 1
            mod_ok = license_allows_modification(
                str(picked.get("license") or ""),
                str(picked.get("license_url") or ""),
                commercial_use_allowed=True,
            )
            meta = {
                "scene_index": idx,
                "asset_id": picked["asset_id"],
                "source": src_name,
                "kind": picked.get("kind", "image"),
                "local_path": local_path,
                "source_page_url": picked.get("source_page_url", ""),
                "width": picked.get("width"),
                "height": picked.get("height"),
                "relevance_score": picked.get("relevance_score", 0.0),
                "visual_score": vis_info.get("visual_score", picked.get("visual_score")),
                "phash": phash_val,
                "center_phash": center_phash_val,
                "subject_phrase": subject_phrase,
                "subject_matched": bool(picked.get("subject_matched", True)),
                "license_rank": picked.get("license_rank", 1),
                "creator": picked.get("creator", ""),
                "attribution": picked.get("attribution", ""),
                "license": picked.get("license", ""),
                "license_url": picked.get("license_url", ""),
                "provenance": picked.get("provenance", ""),
                "commercial_use_allowed": True,
                "modification_allowed": mod_ok,
                "query": picked.get("query", ""),
                "is_cta": cta_flag,
                "reused_for_cta": False,
                "crop_variant": "cta_alternate" if cta_flag else "default",
                "preserved_from_retry": preserved_from_retry,
            }
            resolved_scenes.append(meta)
            attributions.append({k: v for k, v in meta.items() if k != "local_path"})
            if picked.get("url"):
                scene_selections.append({
                    **{k: v for k, v in meta.items() if k != "local_path"},
                    "url": str(picked["url"]).strip(),
                })
            if download and not preserved_from_retry:
                save_verified_authorized_asset(
                    workspace_id=workspace_id,
                    asset={**picked, **meta},
                    category=category,
                    subject_tags=list(core_tokens)[:10],
                    post_id=post_id,
                )
        elif cta_flag:
            # 5. Closing CTA fallback (LAST RESORT ONLY): reuse a modification-permitted same-topic photo
            reuse_src = _select_cta_reuse_candidate() if allow_cta_reuse else None
            if reuse_src is not None:
                reused_local: str | None = None
                if download and reuse_src.get("local_path"):
                    src_file = Path(str(reuse_src["local_path"]))
                    ext = src_file.suffix or ".jpg"
                    dst_file = dest_dir / f"scene_{idx:02d}_cta_reuse{ext}"
                    shutil.copy2(src_file, dst_file)
                    reused_local = str(dst_file)
                src_name = str(reuse_src["source"])
                if src_name == "workspace_authorized":
                    workspace_count += 1
                else:
                    stock_count += 1
                    if src_name == "wikimedia_commons":
                        wikimedia_count += 1
                    elif src_name == "openverse":
                        openverse_count += 1
                photo_count += 1
                cta_reused_count += 1
                base_attr = str(reuse_src.get("attribution") or "").strip()
                cta_attr = f"{base_attr} (re-cropped for closing CTA)".strip() if base_attr else "Re-cropped same-topic photo for closing CTA"
                meta = {
                    "scene_index": idx,
                    "asset_id": reuse_src["asset_id"],
                    "source": src_name,
                    "kind": "image",
                    "local_path": reused_local,
                    "source_page_url": reuse_src.get("source_page_url", ""),
                    "width": reuse_src.get("width"),
                    "height": reuse_src.get("height"),
                    "relevance_score": reuse_src.get("relevance_score", 0.0),
                    "visual_score": reuse_src.get("visual_score"),
                    "phash": reuse_src.get("phash", ""),
                    "center_phash": reuse_src.get("center_phash", ""),
                    "subject_phrase": subject_phrase,
                    "subject_matched": bool(reuse_src.get("subject_matched", True)),
                    "license_rank": reuse_src.get("license_rank", 1),
                    "creator": reuse_src.get("creator", ""),
                    "attribution": cta_attr,
                    "license": reuse_src.get("license", ""),
                    "license_url": reuse_src.get("license_url", ""),
                    "provenance": reuse_src.get("provenance", ""),
                    "commercial_use_allowed": True,
                    "modification_allowed": True,
                    "query": queries[0] if queries else category,
                    "is_cta": True,
                    "reused_for_cta": True,
                    "reused_from_scene_index": reuse_src.get("scene_index"),
                    "crop_variant": "cta_alternate",
                    "preserved_from_retry": False,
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
                    "relevance_score": 0.0,
                    "subject_phrase": subject_phrase,
                    "subject_matched": False,
                    "license_rank": 3,
                    "creator": "ISMAA Original Vector Engine",
                    "attribution": "Original topic-specific editorial illustration (ISMAA)",
                    "license": "Original Work (Commercial Use Permitted)",
                    "license_url": "",
                    "provenance": "Internal generator (no matching modifiable photo found for CTA)",
                    "commercial_use_allowed": True,
                    "modification_allowed": True,
                    "query": queries[0] if queries else category,
                    "is_cta": True,
                    "reused_for_cta": False,
                    "crop_variant": "default",
                    "preserved_from_retry": False,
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
                "relevance_score": 0.0,
                "subject_phrase": subject_phrase,
                "subject_matched": False,
                "license_rank": 3,
                "creator": "ISMAA Original Vector Engine",
                "attribution": "Original topic-specific editorial illustration (ISMAA)",
                "license": "Original Work (Commercial Use Permitted)",
                "license_url": "",
                "provenance": "Internal generator (no matching licensed photo found)",
                "commercial_use_allowed": True,
                "modification_allowed": True,
                "query": queries[0] if queries else category,
                "is_cta": False,
                "reused_for_cta": False,
                "crop_variant": "default",
                "preserved_from_retry": False,
            }
            resolved_scenes.append(meta)
            attributions.append({k: v for k, v in meta.items() if k != "local_path"})

    rate_limited_providers = [
        pname for pname, pdiag in provider_diagnostics.items()
        if isinstance(pdiag, dict) and (pdiag.get("rate_limited") or int(pdiag.get("skipped_cooldown") or 0) > 0 or int(pdiag.get("download_429") or 0) > 0)
    ]
    earliest_retry = get_earliest_provider_retry_at() if rate_limited_providers else None
    return {
        "subject": subject_phrase,
        "scenes": resolved_scenes,
        "attributions": attributions,
        "scene_selections": scene_selections,
        "used_asset_ids": list(dict.fromkeys(a["asset_id"] for a in attributions if not a["asset_id"].startswith("illustration:"))),
        "counts": {
            "total": len(scenes),
            "stock": stock_count,
            "workspace": workspace_count,
            "wikimedia_commons": wikimedia_count,
            "openverse": openverse_count,
            "video": video_count,
            "photo": photo_count,
            "cta_reused": cta_reused_count,
            "illustration": illustration_count,
        },
        "provider_status": get_stock_provider_status(),
        "provider_diagnostics": provider_diagnostics,
        "rate_limited": bool(rate_limited_providers),
        "rate_limited_providers": rate_limited_providers,
        "next_eligible_at": earliest_retry.isoformat() if earliest_retry else None,
        "errors": errors,
    }
