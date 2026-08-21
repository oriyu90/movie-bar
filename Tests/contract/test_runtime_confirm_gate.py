"""design doc §19.1 MUST: adding a runtime from a URL is arbitrary code
execution. Two independent gates must both hold for anything not already
known (bundled or previously installed): `runtimes.allowUnsignedManifest`
AND a per-call `confirmed: true` (the Swift "I understand this runs remote
code" toggle / CLI's --i-understand-this-runs-remote-code).

Regression coverage: the per-call confirmation used to be described in the
error hint text but never actually checked in code.

★ Builds a bare FastAPI app around just `management_router` with a minimal
fake `CoordinatorState` set directly on `app.state` — no lifespan/startup,
no real `~/Library/Application Support/MovieBar`. An earlier version of this
test drove the real, module-level `moviebar.main.management_app` through its
real lifespan and leaked `runtimes.allowUnsignedManifest=true` into the
developer's actual config.json on disk.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Coordinator"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from moviebar.api.management import router as management_router  # noqa: E402
from moviebar.settings import Settings  # noqa: E402

UNKNOWN_URL = "https://example.com/totally-unknown-runtime"


def make_client() -> TestClient:
    app = FastAPI()
    app.include_router(management_router)
    fake_registry = SimpleNamespace(list_manifests=lambda: [])
    app.state.coordinator = SimpleNamespace(settings=Settings(), registry=fake_registry)
    return TestClient(app)


def test_unknown_manifest_rejected_when_unsigned_manifests_disabled():
    client = make_client()
    resp = client.post("/api/v1/runtimes", json={"url": UNKNOWN_URL, "manifest": {}})
    assert resp.status_code == 403
    assert resp.json()["detail"]["error"]["code"] == "MB_RUNTIME_INSTALL_FAILED"


def test_unknown_manifest_rejected_without_confirmation_even_when_allowed():
    client = make_client()
    client.app.state.coordinator.settings.runtimes.allowUnsignedManifest = True
    resp = client.post("/api/v1/runtimes", json={"url": UNKNOWN_URL, "manifest": {}})
    assert resp.status_code == 403
    assert "confirm" in resp.json()["detail"]["error"]["message"].lower()


def test_unknown_manifest_proceeds_past_the_gate_once_allowed_and_confirmed():
    client = make_client()
    client.app.state.coordinator.settings.runtimes.allowUnsignedManifest = True
    resp = client.post("/api/v1/runtimes", json={"url": UNKNOWN_URL, "manifest": None, "confirmed": True})
    # Past both gates, it fails for an unrelated reason (no manifest body) --
    # 501, not 403 -- proving the confirmation gate itself let it through.
    assert resp.status_code == 501


def test_bundled_runtime_does_not_need_confirmation():
    client = make_client()
    resp = client.post("/api/v1/runtimes", json={"url": "", "manifest": None, "bundled_id": "mlx-video"})
    # Known/bundled path skips the confirmation gate entirely and fails later
    # (no manifest body), same 501 as above -- not a 403.
    assert resp.status_code == 501
