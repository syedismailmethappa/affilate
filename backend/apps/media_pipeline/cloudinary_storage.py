"""Cloudinary upload adapter for rendered images and vertical MP4 Reels."""
from __future__ import annotations

from pathlib import Path
from django.conf import settings


def upload_media_asset(file_path: str | Path, resource_type: str = "auto", folder: str = "affiliatepilot") -> dict:
    if not (
        settings.CLOUDINARY_CLOUD_NAME
        and settings.CLOUDINARY_API_KEY
        and settings.CLOUDINARY_API_SECRET
    ):
        raise RuntimeError("Cloudinary credentials are not configured on the server.")

    import cloudinary  # type: ignore
    import cloudinary.uploader  # type: ignore

    cloudinary.config(
        cloud_name=settings.CLOUDINARY_CLOUD_NAME,
        api_key=settings.CLOUDINARY_API_KEY,
        api_secret=settings.CLOUDINARY_API_SECRET,
        secure=True,
    )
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
