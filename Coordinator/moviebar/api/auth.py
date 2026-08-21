"""Shared bearer-token auth for the public TCP API (design doc §14.2, §19.2, §19.3).

Used by both `generate_public.py` (`/v1/*`) and `comfyui_compat.py` (ComfyUI-shaped
endpoints) — both live on the same public-facing router, so they share one gate.
"""

from __future__ import annotations

import subprocess

from fastapi import HTTPException, Request

_KEYCHAIN_ACCOUNT = "MovieBar"  # matches Sources/MovieBar/Services/KeychainService.swift


def resolve_api_key(api_key_ref: str) -> str | None:
    """Resolves a `keychain:<service>` reference to its real secret value via
    the `security` CLI. Both the Coordinator and the Swift GUI run as the
    same macOS user and share the same generic-password item — the GUI's
    `KeychainService.set(service:value:)` writes under account "MovieBar",
    which `-a` matches here (design doc §19.3: config.json stores a reference
    only, never the plaintext key).
    """
    if not api_key_ref.startswith("keychain:"):
        return api_key_ref  # already a plaintext value (e.g. in tests)
    service = api_key_ref[len("keychain:") :]
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-a", _KEYCHAIN_ACCOUNT, "-w"],
            capture_output=True, text=True, timeout=5.0,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def require_api_key(request: Request, authorization: str | None) -> None:
    """Raises 401 unless the request is authorized.

    ★ design doc §19.2/§23.7 MUST: binding to a non-loopback address without a
    configured API key must reject every request, not silently allow open
    access.
    """
    st = request.app.state.coordinator
    if st.settings.api.bind in ("127.0.0.1", "localhost", "::1"):
        return

    api_key_ref = st.settings.api.apiKeyRef
    if not api_key_ref:
        raise HTTPException(401, detail={
            "error": {"code": "MB_UNAUTHORIZED",
                      "message": "no API key configured while bound to a non-loopback address"}
        })

    expected = resolve_api_key(api_key_ref)
    if expected is None or authorization != f"Bearer {expected}":
        raise HTTPException(401, detail={"error": {"code": "MB_UNAUTHORIZED", "message": "missing or invalid API key"}})
