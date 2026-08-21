"""Input image validation for i2v (design doc §19.2 SSRF protection)."""

from __future__ import annotations

from pathlib import Path

from fastapi import HTTPException

from moviebar.catalog.resolver import SsrfBlockedError, assert_public_https_host
from moviebar.settings import Settings


def validate_image_source(image: str, settings: Settings) -> None:
    """Raises HTTPException(400) if a remote image URL is disallowed or unsafe."""
    if image.startswith("http://") or image.startswith("https://"):
        if not settings.security.allowRemoteImageUrls:
            raise HTTPException(400, detail={"error": {"code": "MB_UNSUPPORTED_PARAMETER", "message": "remote image URLs are disabled"}})
        try:
            assert_public_https_host(image)
        except SsrfBlockedError as e:
            raise HTTPException(400, detail={"error": {"code": "MB_UNSUPPORTED_PARAMETER", "message": str(e)}}) from e
        return

    if not Path(image).exists():
        raise HTTPException(400, detail={"error": {"code": "MB_UNSUPPORTED_PARAMETER", "message": f"image path not found: {image}"}})
