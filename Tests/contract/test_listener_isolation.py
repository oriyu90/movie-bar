"""★ MUST: the management API (/api/v1/*, UDS-only per design doc §14.1) must
never be reachable from the public app that gets bound to TCP (design doc
§19.2). Previously both listeners served the *same* FastAPI app instance, so
this was true only by convention — anything reachable on the public TCP port
could also call /api/v1/* (add a runtime = arbitrary code execution, read
local model paths, change settings), with no API-key gate if `api.bind`
happened to be non-loopback.

Uses `.openapi()` (forces route expansion) rather than raw `.routes`
introspection, and avoids TestClient/lifespan entirely — startup isn't needed
to prove routes are absent, and TestClient's per-instance thread portal makes
sharing one sqlite3 connection across two apps' lifespans awkward in a way
that doesn't reflect real deployment (both listeners run as asyncio tasks on
one event loop / one thread in `moviebar.main.amain()`).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Coordinator"))

from moviebar.main import management_app, public_app  # noqa: E402


def test_management_and_public_apps_have_disjoint_routes():
    management_paths = set(management_app.openapi()["paths"].keys())
    public_paths = set(public_app.openapi()["paths"].keys())
    assert not (management_paths & public_paths), (
        f"management and public apps share routes: {management_paths & public_paths}"
    )


def test_management_api_paths_are_not_on_the_public_app():
    public_paths = set(public_app.openapi()["paths"].keys())
    assert not any(p.startswith("/api/v1") for p in public_paths), (
        "the public (TCP-bindable) app exposes /api/v1/* management routes"
    )


def test_public_and_comfyui_paths_are_not_on_the_management_app():
    management_paths = set(management_app.openapi()["paths"].keys())
    assert not any(p.startswith("/v1") for p in management_paths)
    for comfy_path in ("/prompt", "/history", "/queue", "/interrupt", "/view"):
        assert comfy_path not in management_paths
