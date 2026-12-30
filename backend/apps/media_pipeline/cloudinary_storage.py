"""Cloudinary upload adapter and safe live credential verification."""
from __future__ import annotations

import base64
import uuid
from pathlib import Path
from typing import Any

from django.conf import settings
from django.utils import timezone

from apps.core.security import sanitize_error_message

# Harmless 1x1 transparent PNG (68 bytes) used solely for connectivity verification.
_TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def get_cloudinary_config_status() -> dict[str, Any]:
    """Return presence flags for all 3 Cloudinary credentials without exposing secret values."""
    has_cloud_name = bool((settings.CLOUDINARY_CLOUD_NAME or "").strip())
    has_api_key = bool((settings.CLOUDINARY_API_KEY or "").strip())
    has_api_secret = bool((settings.CLOUDINARY_API_SECRET or "").strip())
    missing: list[str] = []
    if not has_cloud_name:
        missing.append("CLOUDINARY_CLOUD_NAME")
    if not has_api_key:
        missing.append("CLOUDINARY_API_KEY")
    if not has_api_secret:
        missing.append("CLOUDINARY_API_SECRET")
    return {
        "configured": has_cloud_name and has_api_key and has_api_secret,
        "credentials_present": {
            "CLOUDINARY_CLOUD_NAME": has_cloud_name,
            "CLOUDINARY_API_KEY": has_api_key,
            "CLOUDINARY_API_SECRET": has_api_secret,
        },
        "missing": missing,
    }


def _configure_cloudinary() -> None:
    import cloudinary  # type: ignore

    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )


def upload_media_asset(file_path: str | Path, resource_type: str = "auto", folder: str = "affiliatepilot") -> dict:
    status = get_cloudinary_config_status()
    if not status["configured"]:
        raise RuntimeError(
            f"Cloudinary credentials are incomplete. Missing: {', '.join(status['missing'])}."
        )

    import cloudinary.uploader  # type: ignore

    _configure_cloudinary()
    res = cloudinary.uploader.upload(
        str(file_path),
        resource_type=resource_type,
        folder=folder,
    )
    return {
        "secure_url": res["secure_url"],
        "public_id": res["public_id"],
        "bytes": res.get("bytes"),
        "format": res.get("format"),
    }


def test_cloudinary_connection() -> dict[str, Any]:
    """Verify all 3 Cloudinary credentials with a uniquely named 1x1 PNG asset and delete it safely."""
    cfg = get_cloudinary_config_status()
    checked_at = timezone.now().isoformat()
    if not cfg["configured"]:
        return {
            "ok": False,
            "status": "not_configured",
            "configured": False,
            "credentials_present": cfg["credentials_present"],
            "missing": cfg["missing"],
            "cleaned_up": False,
            "checked_at": checked_at,
            "message": f"Missing required environment variables: {', '.join(cfg['missing'])}.",
        }

    import io
    import cloudinary.uploader  # type: ignore

    public_id = f"healthcheck_{uuid.uuid4().hex}"
    folder = "affiliatepilot/healthchecks"
    full_public_id = f"{folder}/{public_id}"
    uploaded_id: str | None = None
    cleaned_up = False
    cleanup_error = ""

    result: dict[str, Any] = {
        "ok": False,
        "status": "error",
        "configured": True,
        "credentials_present": cfg["credentials_present"],
        "missing": [],
        "cleaned_up": False,
        "checked_at": checked_at,
        "message": "Verification did not complete.",
    }
    try:
        _configure_cloudinary()
        res = cloudinary.uploader.upload(
            io.BytesIO(_TINY_PNG_BYTES),
            resource_type="image",
            folder=folder,
            public_id=public_id,
            overwrite=False,
            invalidate=True,
            timeout=15,
        )
        uploaded_id = res.get("public_id") or full_public_id
        result = {
            "ok": True,
            "status": "verified",
            "configured": True,
            "credentials_present": cfg["credentials_present"],
            "missing": [],
            "test_asset_ref": uploaded_id,
            "cleaned_up": False,
            "checked_at": checked_at,
            "message": "Cloudinary upload succeeded with all three credentials verified.",
        }
    except Exception as exc:
        result = {
            "ok": False,
            "status": "error",
            "configured": True,
            "credentials_present": cfg["credentials_present"],
            "missing": [],
            "cleaned_up": False,
            "checked_at": checked_at,
            "message": sanitize_error_message(f"Cloudinary verification failed: {exc}"),
        }
    finally:
        if uploaded_id:
            try:
                cloudinary.uploader.destroy(uploaded_id, resource_type="image", invalidate=True)
                cleaned_up = True
            except Exception as del_exc:
                cleanup_error = sanitize_error_message(str(del_exc))
            result["cleaned_up"] = cleaned_up
            if cleanup_error:
                result["cleanup_error"] = cleanup_error
    return result
