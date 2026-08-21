"""Management API — /api/v1/* (design doc §14.1). UDS only; never exposed on TCP.

GUI and CLI are both plain clients of this router (design doc §6.3 R6) — no
business logic lives in moviebar.cli or the Swift client, only here.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from moviebar import __version__
from moviebar.api.sse import job_events_response
from moviebar.catalog.classifier import classify_model
from moviebar.catalog.resolver import classify_input, download_hf_repo, normalized_model_id
from moviebar.jobs.models import GenerationParams, Job, validate_frames, validate_size
from moviebar.memory.admission import admit
from moviebar.memory.estimator import EstimateParams, estimate
from moviebar.runtimes.manifest import parse_manifest
from moviebar.runtimes.slots import ActiveState, list_slots
from moviebar.settings import Settings, diff_restart_required, save_settings

router = APIRouter(prefix="/api/v1")


def _state(request: Request):
    return request.app.state.coordinator


# -- health / status --------------------------------------------------------

@router.get("/health")
async def health():
    return {"status": "ok", "version": __version__}


@router.get("/status")
async def status(request: Request):
    st = _state(request)
    workers = [
        {
            "worker_id": w.worker_id, "model_id": w.model_id, "runtime_id": w.runtime_id,
            "slot_id": w.slot_id, "tier": w.tier, "state": w.state,
            "resident_bytes": w.resident_bytes, "peak_bytes": w.peak_bytes, "cache_bytes": w.cache_bytes,
        }
        for w in st.supervisor.workers.values()
    ]
    queued = st.queue.list()
    return {
        "version": __version__,
        "workers": workers,
        "jobs": {"total": len(queued), "by_state": _count_by_state(queued)},
        "admission_paused": st.admission_paused,
    }


def _count_by_state(jobs) -> dict[str, int]:
    counts: dict[str, int] = {}
    for j in jobs:
        counts[j.state.value] = counts.get(j.state.value, 0) + 1
    return counts


@router.get("/diagnostics")
async def diagnostics(request: Request):
    st = _state(request)
    settings = st.settings
    # ★ mask secrets and absolute-path usernames (design doc §19.3)
    return {
        "version": __version__,
        "api_bind": settings.api.bind,
        "api_port": settings.api.port,
        "runtimes": [m.id for m in st.registry.list_manifests()],
        "prompt_rewriter_enabled": settings.extensions.promptRewriter.enabled,
    }


# -- models -------------------------------------------------------------

@router.get("/models")
async def list_models(request: Request):
    st = _state(request)
    return {"models": [e.__dict__ for e in st.catalog.list()]}


@router.post("/models")
async def add_model(request: Request, body: dict[str, Any]):
    source_input = body.get("source") or body.get("ref")
    if not source_input:
        raise HTTPException(400, detail="source is required")

    resolved = classify_input(source_input)
    if resolved.is_runtime_candidate and not body.get("as_model"):
        return {
            "ambiguous": True,
            "message": "This looks like a runtime (has pyproject.toml/setup.py). Add as runtime instead?",
            "resolved": resolved.__dict__,
        }

    st = _state(request)
    if resolved.source == "hf_repo":
        model_dir = download_hf_repo(resolved.identifier)
    elif resolved.source == "local_folder":
        model_dir = Path(resolved.identifier).expanduser()
        if not model_dir.exists():
            raise HTTPException(400, detail=f"path not found: {model_dir}")
    else:
        raise HTTPException(400, detail=f"unsupported source for add_model: {resolved.source}")

    manifests = st.registry.list_manifests()
    classification = classify_model(model_dir, manifests)
    model_id = normalized_model_id(resolved.source, str(model_dir))

    from moviebar.catalog.store import ModelEntry

    entry = ModelEntry(
        model_id=model_id, path=str(model_dir), source=resolved.source,
        family=classification.family_id, runtime_hint=classification.runtime_id,
        quantization=body.get("quantization", "q4"), requires_conversion=classification.requires_conversion,
        modes=classification.modes, display_name=body.get("name", model_dir.name),
        memory_hint_bytes=body.get("memory_hint_bytes"),
    )
    st.catalog.upsert(entry)

    return {
        "model_id": model_id,
        "path": str(model_dir),
        "family": classification.family_id,
        "runtime_hint": classification.runtime_id,
        "confidence": classification.confidence,
        "requires_conversion": classification.requires_conversion,
        "reason": classification.reason,
    }


@router.post("/models/{model_id}/load")
async def load_model(model_id: str, request: Request, body: dict[str, Any] | None = None):
    """Admission preview only — the actual worker load happens lazily inside the
    first `generate` job for this model (moviebar.jobs.runner.run_job). This
    endpoint lets the GUI/CLI show "will it fit" before submitting a job.
    """
    st = _state(request)
    if st.catalog.get(model_id) is None:
        raise HTTPException(404, detail=f"unknown model_id {model_id}")

    from moviebar.jobs.models import GenerationParams, Job
    from moviebar.jobs.runner import estimate_for_job

    body = body or {}
    probe_job = Job.new(model_id, GenerationParams.from_dict(body))
    estimated_bytes = estimate_for_job(st, probe_job)

    from moviebar.workers.supervisor import worker_memory_usage

    loaded = [worker_memory_usage(w) for w in st.supervisor.workers.values()]
    result = admit(
        model_id=model_id, estimated_bytes=estimated_bytes, memory=st.settings.memory,
        loaded_workers=loaded, host_pressure_ratio=0.0,
    )
    if result.decision.value == "reject":
        raise HTTPException(409, detail={"error": {"code": result.reason, "message": "model exceeds configured limit"}})
    if result.decision.value == "queue":
        return {"status": "queued", "reason": result.reason}
    return {"status": "admitted", "estimated_bytes": result.estimated_bytes}


@router.get("/models/{model_id}/runtimes")
async def model_runtimes(model_id: str, request: Request):
    st = _state(request)
    return {"runtime_id": model_id, "candidates": [m.id for m in st.registry.list_manifests()]}


@router.put("/models/{model_id}/pin-runtime")
async def pin_model_runtime(model_id: str, request: Request, body: dict[str, Any]):
    """Pins which runtime `jobs.runner.select_runtime()` must use for this
    model (design doc §13.2/§15 `model pin-runtime`). `ModelCatalog.pin_runtime`
    already existed and `select_runtime()` already honors `pinned_runtime_id`
    (`runtimes/selector.py`) — this endpoint was simply never wired up, so the
    CLI's `--runtime` flag on `model load` and `moviebarctl model pin-runtime`
    had no server-side effect.
    """
    st = _state(request)
    runtime_id = body.get("runtime_id")
    if not runtime_id:
        raise HTTPException(400, detail="runtime_id is required")
    if st.catalog.get(model_id) is None:
        raise HTTPException(404, detail=f"unknown model_id {model_id}")
    st.catalog.pin_runtime(model_id, runtime_id)
    return {"model_id": model_id, "pinned_runtime": runtime_id}


@router.put("/models/{model_id}/memory")
async def set_model_memory(model_id: str, request: Request, body: dict[str, Any]):
    st = _state(request)
    from moviebar.settings import PerModelMemory

    override = PerModelMemory(
        maxBytes=body.get("max"), sessionCacheBytes=body.get("cache"), wiredBytes=body.get("wired"),
    )
    st.settings.memory.perModel[model_id] = override
    save_settings(st.settings)
    return {"model_id": model_id, "max": override.maxBytes, "cache": override.sessionCacheBytes}


# -- runtimes -----------------------------------------------------------

@router.get("/runtimes")
async def list_runtimes(request: Request):
    st = _state(request)
    out = []
    for m in st.registry.list_manifests():
        active = ActiveState.load(m.id)
        out.append({
            "id": m.id, "display_name": m.display_name, "active_slot": active.active_slot,
            "slots": list_slots(m.id), "is_bundled": st.registry.is_bundled(m.id),
        })
    return {"runtimes": out}


@router.post("/runtimes")
async def add_runtime(request: Request, body: dict[str, Any]):
    """design doc §19.1 MUST: adding a runtime from a URL is arbitrary code
    execution. Two independent gates apply to anything not already known
    (bundled, or previously installed) — settings.runtimes.allowUnsignedManifest
    must be on AND the caller must pass `confirmed: true` per call, after
    having been shown the URL/pinned commit/install spec (the Swift "I
    understand this runs remote code" toggle, or the CLI's
    `--i-understand-this-runs-remote-code` flag, both set this).

    ★ Previously only the settings flag was checked — the per-call
    confirmation gate design doc §19.1 requires was declared in the error hint
    text but never actually enforced in code, so any client could add an
    unsigned runtime the instant allowUnsignedManifest was turned on, with no
    per-installation confirmation.
    """
    st = _state(request)
    url = body.get("url", "")
    is_known = bool(body.get("bundled_id")) or any(m.source.url == url for m in st.registry.list_manifests())

    if not is_known:
        if not st.settings.runtimes.allowUnsignedManifest:
            raise HTTPException(403, detail={
                "error": {"code": "MB_RUNTIME_INSTALL_FAILED", "message": "unsigned manifests are disabled",
                          "hint": "set runtimes.allowUnsignedManifest=true, review the source, then retry with confirmed=true"}
            })
        if not body.get("confirmed"):
            raise HTTPException(403, detail={
                "error": {"code": "MB_RUNTIME_INSTALL_FAILED",
                          "message": "this runtime has not been confirmed",
                          "hint": "pass confirmed=true after reviewing the URL, pinned commit, and install spec "
                                   "(GUI: the \"I understand this runs remote code\" toggle; "
                                   "CLI: --i-understand-this-runs-remote-code)"}
            })

    from moviebar.runtimes.installer import install_runtime
    from moviebar.runtimes.probe import run_probe, save_probe
    from moviebar.runtimes.slots import ActiveState as AS

    manifest_data = body.get("manifest")
    if manifest_data is None:
        raise HTTPException(501, detail="manifest inference from bare URL not yet implemented; pass a manifest")
    manifest = parse_manifest(manifest_data)
    result = install_runtime(manifest)
    st.registry.cache_installed(manifest)

    probe_result = run_probe(manifest, result.venv_python)
    save_probe(manifest.id, result.slot_id, probe_result)

    activated = False
    if probe_result.ok and body.get("activate", True):
        AS.load(manifest.id).activate(manifest.id, result.slot_id, verification=probe_result.to_dict())
        activated = True

    return {
        "runtime_id": manifest.id, "slot_id": result.slot_id,
        "probe": probe_result.to_dict(), "activated": activated,
    }


@router.post("/runtimes/{runtime_id}/probe")
async def probe_runtime(runtime_id: str, request: Request, body: dict[str, Any] | None = None):
    from moviebar.runtimes.probe import run_probe, save_probe
    from moviebar.runtimes.slots import ActiveState as AS
    from moviebar.runtimes.slots import slot_dir

    st = _state(request)
    manifest = st.registry.get(runtime_id)
    if manifest is None:
        raise HTTPException(404, detail=f"unknown runtime {runtime_id}")
    active = AS.load(runtime_id)
    if active.active_slot is None:
        raise HTTPException(409, detail="no active slot to probe")
    venv_python = slot_dir(runtime_id, active.active_slot) / ".venv" / "bin" / "python"
    result = run_probe(manifest, venv_python)
    save_probe(runtime_id, active.active_slot, result)
    return result.to_dict()


@router.post("/runtimes/{runtime_id}/rollback")
async def rollback_runtime(runtime_id: str):
    active = ActiveState.load(runtime_id)
    try:
        new_slot = active.rollback(runtime_id)
    except ValueError as e:
        raise HTTPException(409, detail=str(e)) from e
    return {"runtime_id": runtime_id, "active_slot": new_slot}


@router.get("/runtimes/{runtime_id}/slots")
async def runtime_slots(runtime_id: str):
    return {"slots": list_slots(runtime_id), "active": ActiveState.load(runtime_id).__dict__}


# -- generate / jobs / queue ----------------------------------------------

@router.post("/generate")
async def generate(request: Request, body: dict[str, Any]):
    st = _state(request)
    model_id = body.get("model_id") or body.get("model")
    if not model_id:
        raise HTTPException(400, detail="model_id is required")

    params = GenerationParams.from_dict(body)

    frame_fix = validate_frames(params.num_frames)
    if frame_fix is not None:
        raise HTTPException(400, detail={
            "error": {"code": "MB_INVALID_FRAMES", "message": f"{params.num_frames} is not 4n+1",
                      "hint": f"nearest valid value: {frame_fix}"}
        })

    if params.image_path:
        from moviebar.api.images import validate_image_source

        validate_image_source(params.image_path, st.settings)

    idempotency_key = request.headers.get("Idempotency-Key")
    job = Job.new(model_id, params, idempotency_key=idempotency_key)
    st.queue.enqueue(job)
    if st.scheduler is not None:
        st.scheduler.notify()

    if request.query_params.get("wait") == "true":
        # TODO: actually await completion via the event bus once worker wiring lands.
        pass

    return {"job_id": job.id, "state": job.state.value}


@router.get("/jobs")
async def list_jobs(request: Request, state: str | None = None):
    st = _state(request)
    from moviebar.jobs.models import JobState

    jobs = st.queue.list(JobState(state) if state else None)
    return {"jobs": [_job_summary(j) for j in jobs]}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request):
    st = _state(request)
    job = st.queue.get(job_id)
    if job is None:
        raise HTTPException(404, detail="job not found")
    return _job_summary(job)


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request):
    st = _state(request)
    return job_events_response(st.event_bus, job_id)


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request):
    st = _state(request)
    from moviebar.jobs.models import JobState

    job = st.queue.get(job_id)
    if job is None:
        raise HTTPException(404, detail="job not found")
    if job.state in (JobState.QUEUED, JobState.ADMITTED):
        job.transition(JobState.CANCELED)
        st.queue.save(job)
        return {"status": "canceled"}
    if job.state == JobState.RUNNING:
        from moviebar.jobs.runner import request_worker_cancel

        forwarded = await request_worker_cancel(st, job)
        return {"status": "cancel_requested" if forwarded else "cancel_failed_no_worker"}
    return {"status": "not_cancelable", "state": job.state.value}


@router.put("/queue/order")
async def reorder_queue(request: Request, body: dict[str, Any]):
    st = _state(request)
    st.queue.reorder(body["job_ids"])
    return {"status": "ok"}


@router.post("/queue/{job_id}/promote")
async def promote_job(job_id: str, request: Request):
    st = _state(request)
    st.queue.promote(job_id)
    return {"status": "ok"}


def _job_summary(job: Job) -> dict[str, Any]:
    return {
        "id": job.id, "model_id": job.model_id, "state": job.state.value,
        "queue_reason": job.queue_reason, "output_path": job.output_path,
        "error": job.error, "created_at": job.created_at, "updated_at": job.updated_at,
    }


# -- memory ---------------------------------------------------------------

@router.get("/memory")
async def memory_status(request: Request):
    st = _state(request)
    from moviebar.workers.supervisor import worker_memory_usage

    usage = [worker_memory_usage(w) for w in st.supervisor.workers.values()]
    per_worker = [
        {
            "worker_id": u.worker_id, "model_id": u.model_id, "tier": u.tier, "state": u.state.value,
            "resident_bytes": u.resident_bytes, "running_peak_estimate": u.running_peak_estimate,
            "counted_bytes": u.counted_bytes,
        }
        for u in usage
    ]
    return {
        "budget": st.settings.memory.model_dump(mode="json"),
        "used_bytes": sum(u.counted_bytes for u in usage),
        "per_worker": per_worker,
    }


@router.put("/memory/budget")
async def set_memory_budget(request: Request, body: dict[str, Any]):
    st = _state(request)
    old = st.settings
    new = old.model_copy(deep=True)
    if "total" in body:
        new.memory.totalBudgetBytes = body["total"]
    if "per_model" in body:
        new.memory.defaultPerModelMaxBytes = body["per_model"]
    if "cache" in body:
        new.memory.defaultSessionCacheBytes = body["cache"]
    if "multi_load_enabled" in body:
        new.memory.multiLoad.enabled = body["multi_load_enabled"]
    if "multi_load_budget" in body:
        new.memory.multiLoad.budgetBytes = body["multi_load_budget"]
    if "multi_load_max_models" in body:
        new.memory.multiLoad.maxModels = body["multi_load_max_models"]

    save_settings(new)
    st.settings = new
    return {"restart_required": diff_restart_required(old, new)}


@router.get("/memory/estimate")
async def memory_estimate(request: Request, model_id: str, width: int, height: int, num_frames: int, steps: int = 40, family: str = "", quantization: str = "q4"):
    st = _state(request)
    if not validate_size(width, height, 16):
        raise HTTPException(400, detail={"error": {"code": "MB_INVALID_SIZE", "message": "width/height must be a multiple of 16"}})

    params = EstimateParams(
        model_id=model_id, family=family, quantization=quantization,
        weight_bytes=0, width=width, height=height, num_frames=num_frames, steps=steps,
        is_wan_family=family.startswith("wan"),
    )
    bytes_, basis = estimate(st.conn, params)
    return {"estimated_bytes": bytes_, "basis": basis}


# -- prompt rewriter --------------------------------------------------------

@router.post("/prompt/rewrite")
async def prompt_rewrite(request: Request, body: dict[str, Any]):
    from moviebar.prompt.rewriter import rewrite

    st = _state(request)
    result = await rewrite(
        prompt=body["prompt"],
        negative_prompt=body.get("negative_prompt"),
        model_id=body.get("model_id"),
        family=body.get("family"),
        context=body.get("context", {}),
        settings=st.settings.extensions.promptRewriter,
    )
    return {
        "prompt": result.prompt, "negative_prompt": result.negative_prompt,
        "notes": result.notes, "used_fallback": result.used_fallback, "warning": result.warning,
    }


@router.get("/prompt/rules")
async def list_prompt_rules():
    from moviebar.prompt.rulebook import list_rules

    return {"rules": list_rules()}


@router.post("/prompt/rules")
async def add_prompt_rule(body: dict[str, Any]):
    from moviebar.prompt.rulebook import RuleTooLargeError, save_rule

    try:
        save_rule(body["rule_id"], body["content"])
    except RuleTooLargeError as e:
        raise HTTPException(400, detail=str(e)) from e
    return {"status": "ok"}


@router.delete("/prompt/rules/{rule_id}")
async def delete_prompt_rule(rule_id: str):
    from moviebar.prompt.rulebook import delete_rule

    delete_rule(rule_id)
    return {"status": "ok"}


@router.put("/prompt/rules/bindings")
async def bind_prompt_rule(body: dict[str, Any]):
    from moviebar.prompt.rulebook import RuleIndex

    index = RuleIndex.load()
    index.bind(body["match"], body["rule"])
    return {"status": "ok"}


@router.post("/prompt/provider/test")
async def test_prompt_provider(request: Request):
    from moviebar.prompt.provider import test_provider

    st = _state(request)
    ok = await test_provider(st.settings.extensions.promptRewriter.provider)
    return {"ok": ok}


# -- settings ---------------------------------------------------------------

@router.get("/settings")
async def get_settings(request: Request):
    st = _state(request)
    data = st.settings.model_dump(mode="json")
    if data.get("api", {}).get("apiKeyRef"):
        data["api"]["apiKeyRef"] = "***"
    return data


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Recursively merges `patch` into `base`, only replacing the leaf keys
    `patch` actually specifies.

    ★ was a shallow `{**base, **patch}` spread: setting e.g.
    `{"memory": {"totalBudgetBytes": X}}` replaced the *entire* `memory`
    object, silently resetting `perModel`, `multiLoad`, `watchdog`, etc. back
    to their Pydantic defaults. Both `moviebarctl config set <dotted.key>
    <value>` and any partial GUI settings save hit this — neither sends a
    full Settings object, only the fields their form/flag actually covers.
    """
    merged = dict(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


@router.put("/settings")
async def put_settings(request: Request, body: dict[str, Any]):
    st = _state(request)
    old = st.settings
    new = Settings.model_validate(_deep_merge(old.model_dump(mode="json"), body))
    save_settings(new)
    st.settings = new
    return {"restart_required": diff_restart_required(old, new)}
