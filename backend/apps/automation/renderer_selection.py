"""Centralized Organic Content renderer version selection and preference resolution.

Ensures every scheduling, manual generation, Telegram command, dashboard action,
recovery path, and GitHub image/video worker resolves the exact same renderer
version (defaulting all new organic jobs to Organic Content V3).
"""
from __future__ import annotations

from typing import Any

from django.conf import settings

ORGANIC_RENDERER_V1 = "organic-v1"
ORGANIC_RENDERER_V2 = "organic-v2"
ORGANIC_RENDERER_V2_EXECUTED = "organic-v2-fullbleed"
ORGANIC_RENDERER_V3 = "organic-v3"
ORGANIC_RENDERER_V3_EXECUTED = "organic-v3-fullbleed"

DEFAULT_ORGANIC_RENDERER_VERSION = ORGANIC_RENDERER_V3

_REQUESTED_ALIASES: dict[str, str] = {
    "v3": ORGANIC_RENDERER_V3,
    "organic-v3": ORGANIC_RENDERER_V3,
    "organic-v3-fullbleed": ORGANIC_RENDERER_V3,
    "v2": ORGANIC_RENDERER_V2,
    "organic-v2": ORGANIC_RENDERER_V2,
    "organic-v2-fullbleed": ORGANIC_RENDERER_V2,
    "v1": ORGANIC_RENDERER_V1,
    "organic-v1": ORGANIC_RENDERER_V1,
    "legacy-v1": ORGANIC_RENDERER_V1,
    "legacy_v1": ORGANIC_RENDERER_V1,
}

_EXECUTED_MAP: dict[str, str] = {
    ORGANIC_RENDERER_V3: ORGANIC_RENDERER_V3_EXECUTED,
    ORGANIC_RENDERER_V2: ORGANIC_RENDERER_V2_EXECUTED,
    ORGANIC_RENDERER_V1: ORGANIC_RENDERER_V1,
}


def normalize_organic_renderer_version(raw: Any, *, allow_none: bool = False) -> str | None:
    """Normalize an organic renderer version token into canonical requested form."""
    token = str(raw or "").strip().lower()
    if not token:
        return None if allow_none else DEFAULT_ORGANIC_RENDERER_VERSION
    if token in _REQUESTED_ALIASES:
        return _REQUESTED_ALIASES[token]
    return None if allow_none else DEFAULT_ORGANIC_RENDERER_VERSION


def executed_version_for_requested(requested: str) -> str:
    norm = normalize_organic_renderer_version(requested) or DEFAULT_ORGANIC_RENDERER_VERSION
    return _EXECUTED_MAP.get(norm, ORGANIC_RENDERER_V3_EXECUTED)


def resolve_organic_renderer_selection(
    *,
    config: Any = None,
    preferences: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    requested_renderer: str | None = None,
) -> dict[str, Any]:
    """Resolve authoritative requested and executed organic renderer versions.

    Precedence:
    1. Explicit caller override (`requested_renderer`)
    2. Explicit job payload override (`payload["renderer_version"]`) when explicitly opted in
    3. Saved workspace config preferences (`preferences["renderer_version"]` or `config.preferences`)
    4. Server setting `ORGANIC_RENDERER_VERSION` (defaults to `organic-v3`)
    """
    explicit_req = normalize_organic_renderer_version(requested_renderer, allow_none=True)
    if explicit_req:
        return {
            "requested_renderer_version": explicit_req,
            "executed_renderer_version": executed_version_for_requested(explicit_req),
            "major_version": explicit_req.split("-")[-1],
            "source": "explicit_request",
        }

    if isinstance(payload, dict):
        payload_req = normalize_organic_renderer_version(payload.get("renderer_version"), allow_none=True)
        if payload_req:
            return {
                "requested_renderer_version": payload_req,
                "executed_renderer_version": executed_version_for_requested(payload_req),
                "major_version": payload_req.split("-")[-1],
                "source": "job_payload",
            }

    pref_dict = (
        preferences
        if isinstance(preferences, dict)
        else (getattr(config, "preferences", None) if config is not None else None)
    )
    if isinstance(pref_dict, dict):
        pref_req = normalize_organic_renderer_version(pref_dict.get("renderer_version"), allow_none=True)
        if pref_req:
            return {
                "requested_renderer_version": pref_req,
                "executed_renderer_version": executed_version_for_requested(pref_req),
                "major_version": pref_req.split("-")[-1],
                "source": "workspace_preferences",
            }

    env_req = normalize_organic_renderer_version(
        getattr(settings, "ORGANIC_RENDERER_VERSION", DEFAULT_ORGANIC_RENDERER_VERSION),
        allow_none=True,
    )
    resolved = env_req or DEFAULT_ORGANIC_RENDERER_VERSION
    return {
        "requested_renderer_version": resolved,
        "executed_renderer_version": executed_version_for_requested(resolved),
        "major_version": resolved.split("-")[-1],
        "source": "settings_default",
    }
