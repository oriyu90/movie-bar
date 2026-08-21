"""Coverage for two previously-dead code paths found in audit:

1. `PUT /api/v1/models/{id}/pin-runtime` — `ModelCatalog.pin_runtime()` and
   `select_runtime()`'s `pinned_runtime_id` handling both already existed,
   but no endpoint ever called the former, so `moviebarctl model load
   --runtime` (and the design doc's `model pin-runtime` command) had no
   server-side effect at all.
2. `request_worker_cancel()` — `POST /jobs/{id}/cancel` on a RUNNING job used
   to be a documented no-op TODO ("cancel_requested" was returned but nothing
   was ever signaled to the worker).
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Coordinator"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from moviebar.api.management import router as management_router  # noqa: E402
from moviebar.catalog.store import ModelCatalog, ModelEntry  # noqa: E402
from moviebar.jobs.runner import request_worker_cancel  # noqa: E402
from moviebar.settings import Settings  # noqa: E402


def make_client(tmp_path) -> TestClient:
    app = FastAPI()
    app.include_router(management_router)
    catalog = ModelCatalog(path=tmp_path / "catalog.json")
    catalog.upsert(ModelEntry(
        model_id="hf_repo:abcd", path="/models/abcd", source="hf_repo",
        family="wan2.2-ti2v-5b", runtime_hint="mlx-video",
    ))
    app.state.coordinator = SimpleNamespace(settings=Settings(), catalog=catalog)
    return TestClient(app)


def test_pin_runtime_persists_on_the_catalog_entry(tmp_path):
    client = make_client(tmp_path)
    resp = client.put("/api/v1/models/hf_repo:abcd/pin-runtime", json={"runtime_id": "ltx-2-mlx"})
    assert resp.status_code == 200
    assert resp.json() == {"model_id": "hf_repo:abcd", "pinned_runtime": "ltx-2-mlx"}

    entry = client.app.state.coordinator.catalog.get("hf_repo:abcd")
    assert entry.pinned_runtime == "ltx-2-mlx"


def test_pin_runtime_requires_runtime_id(tmp_path):
    client = make_client(tmp_path)
    resp = client.put("/api/v1/models/hf_repo:abcd/pin-runtime", json={})
    assert resp.status_code == 400


def test_pin_runtime_rejects_unknown_model(tmp_path):
    client = make_client(tmp_path)
    resp = client.put("/api/v1/models/does-not-exist/pin-runtime", json={"runtime_id": "ltx-2-mlx"})
    assert resp.status_code == 404


class FakeConn:
    """Fake worker connection recording `call()` invocations."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    async def call(self, method, params=None, timeout=30.0):
        self.calls.append((method, params or {}))
        return SimpleNamespace(ok=True, result={})


def test_request_worker_cancel_forwards_to_the_matching_worker():
    conn = FakeConn()
    worker = SimpleNamespace(model_id="hf_repo:abcd", conn=conn)
    state = SimpleNamespace(supervisor=SimpleNamespace(workers={"hf_repo:abcd": worker}))
    job = SimpleNamespace(model_id="hf_repo:abcd")

    import asyncio

    forwarded = asyncio.run(request_worker_cancel(state, job))

    assert forwarded is True
    assert conn.calls == [("cancel", {})]


def test_request_worker_cancel_returns_false_when_no_worker_is_running_that_model():
    state = SimpleNamespace(supervisor=SimpleNamespace(workers={}))
    job = SimpleNamespace(model_id="hf_repo:abcd")

    import asyncio

    forwarded = asyncio.run(request_worker_cancel(state, job))

    assert forwarded is False
