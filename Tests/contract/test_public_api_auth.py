"""moviebar.api.auth.require_api_key (design doc §14.2, §19.2, §23.7 MUST).

Regression coverage for two bugs found in audit:
1. Binding to a non-loopback address with no API key configured used to
   silently *allow* every request (`if not apiKeyRef: return`) instead of
   rejecting them — the opposite of what §19.2/§23.7 require.
2. The configured key was compared as the raw `keychain:<service>` reference
   string against the client's Authorization header, which no real client
   could ever satisfy — every request with a key actually configured was
   permanently rejected. `resolve_api_key()` now shells out to `security
   find-generic-password` to get the real secret.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Coordinator"))

from fastapi import HTTPException  # noqa: E402

from moviebar.api.auth import require_api_key, resolve_api_key  # noqa: E402
from moviebar.settings import Settings  # noqa: E402


def make_request(bind: str, api_key_ref: str | None):
    settings = Settings()
    settings.api.bind = bind
    settings.api.apiKeyRef = api_key_ref
    coordinator = SimpleNamespace(settings=settings)
    app_state = SimpleNamespace(coordinator=coordinator)
    app = SimpleNamespace(state=app_state)
    return SimpleNamespace(app=app)


def test_loopback_bind_skips_auth_entirely():
    request = make_request("127.0.0.1", None)
    require_api_key(request, None)  # must not raise


@pytest.mark.parametrize("bind", ["0.0.0.0", "192.168.1.5"])
def test_non_loopback_bind_without_key_rejects_every_request(bind):
    request = make_request(bind, None)
    with pytest.raises(HTTPException) as exc_info:
        require_api_key(request, "Bearer whatever")
    assert exc_info.value.status_code == 401


def test_non_loopback_bind_with_configured_key_resolves_and_matches():
    request = make_request("0.0.0.0", "keychain:com.yukiorita.MovieBar.api")
    with patch("moviebar.api.auth.resolve_api_key", return_value="sk-real-secret-123"):
        require_api_key(request, "Bearer sk-real-secret-123")  # must not raise
        with pytest.raises(HTTPException) as exc_info:
            require_api_key(request, "Bearer wrong-value")
        assert exc_info.value.status_code == 401


def test_non_loopback_bind_rejects_when_keychain_lookup_fails():
    request = make_request("0.0.0.0", "keychain:com.yukiorita.MovieBar.api")
    with patch("moviebar.api.auth.resolve_api_key", return_value=None):
        with pytest.raises(HTTPException) as exc_info:
            require_api_key(request, "Bearer anything")
        assert exc_info.value.status_code == 401


def test_resolve_api_key_passes_through_plaintext_values():
    # A plain (non "keychain:"-prefixed) value is used as-is (e.g. in tests
    # or a config hand-edited outside the GUI).
    assert resolve_api_key("plain-value") == "plain-value"


def test_resolve_api_key_returns_none_when_security_binary_missing():
    with patch("subprocess.run", side_effect=OSError("no such file")):
        assert resolve_api_key("keychain:some.service") is None
