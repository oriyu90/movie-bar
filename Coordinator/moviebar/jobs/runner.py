"""Executes one Job end-to-end: select runtime -> spawn/reuse worker -> load ->
generate -> record result (design doc §6.1, §8.6, §9, §10.3, §11).

Called by jobs.scheduler.Scheduler once a job is ADMITTED.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from moviebar.catalog.store import ModelEntry
from moviebar.jobs.models import Job, JobState
from moviebar.memory.admission import per_model_cache_limit, per_model_max, per_model_wired_limit
from moviebar.memory.estimator import EstimateParams, estimate, record_observation
from moviebar.runtimes.probe import ProbeResult
from moviebar.runtimes.selector import SlotCandidate, select_runtime
from moviebar.runtimes.slots import ActiveState, slot_dir
from moviebar.workers.supervisor import WorkerProcess, WorkerSupervisor, worker_socket_path

OUTPUTS_DIR = Path.home() / "Library" / "Application Support" / "MovieBar" / "outputs"
LOG_DIR = Path.home() / "Library" / "Application Support" / "MovieBar" / "logs"


class RunnerError(Exception):
    def __init__(self, code: str, message: str, hint: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint


def _build_candidates(state, entry: ModelEntry) -> list[SlotCandidate]:
    candidates: list[SlotCandidate] = []
    for manifest in state.registry.list_manifests():
        family_ids = {f.id for f in manifest.families}
        if entry.family and entry.family not in family_ids:
            continue
        active = ActiveState.load(manifest.id)
        if active.active_slot is None:
            continue
        probe_path = slot_dir(manifest.id, active.active_slot) / "probe.json"
        probe_ok, tier = False, None
        if probe_path.exists():
            data = json.loads(probe_path.read_text())
            probe_ok, tier = data.get("ok", False), data.get("tier")
        candidates.append(SlotCandidate(
            runtime_id=manifest.id, slot_id=active.active_slot, family_id=entry.family or "",
            is_active_slot=True, detect_specificity=1, probe_tier=tier, probe_ok=probe_ok,
            supports_mode=True, supports_quantization=entry.quantization in manifest.capabilities.quantization,
            slot_created_at=slot_dir(manifest.id, active.active_slot).stat().st_mtime if slot_dir(manifest.id, active.active_slot).exists() else 0.0,
        ))
    return candidates


async def run_job(state, job: Job) -> None:
    try:
        await _run_job_inner(state, job)
    except RunnerError as e:
        if e.code == "MB_CANCELED":
            # ★ design doc §17: Generating -cancel-> canceled, not failed.
            # Reached when the worker's generate() call returns after
            # request_worker_cancel() signaled it (see adapters' MB_CANCELED
            # raise in resident_call.py / cli_generic.py).
            job.transition(JobState.CANCELED)
            state.queue.save(job)
            state.event_bus.publish(job.id, {"event": "done", "canceled": True})
            return
        job.error = {"code": e.code, "message": e.message, "hint": e.hint}
        job.transition(JobState.FAILED)
        state.queue.save(job)
        state.event_bus.publish(job.id, {"event": "error", "code": e.code, "message": e.message})
    except Exception as e:  # noqa: BLE001
        job.error = {"code": "MB_WORKER_CRASHED", "message": str(e)}
        job.transition(JobState.FAILED)
        state.queue.save(job)
        state.event_bus.publish(job.id, {"event": "error", "code": "MB_WORKER_CRASHED", "message": str(e)})


async def _run_job_inner(state, job: Job) -> None:
    entry = state.catalog.get(job.model_id)
    if entry is None:
        raise RunnerError("MB_MODEL_FORMAT_UNKNOWN", f"unknown model_id {job.model_id}")

    job.transition(JobState.LOADING)
    state.queue.save(job)

    candidates = _build_candidates(state, entry)
    chosen = select_runtime(
        candidates, required_mode=job.params.mode, required_quantization=entry.quantization,
        pinned_runtime_id=entry.pinned_runtime,
    )
    if chosen is None:
        raise RunnerError("MB_NO_COMPATIBLE_RUNTIME", f"no runtime available for family {entry.family}")

    runtime_id, slot_id = chosen.candidate.runtime_id, chosen.candidate.slot_id
    job.runtime_id, job.slot_id = runtime_id, slot_id

    worker_id = f"{job.model_id}"
    supervisor: WorkerSupervisor = state.supervisor
    w = supervisor.workers.get(worker_id)
    if w is None or w.model_id != job.model_id:
        manifest = state.registry.get(runtime_id)
        manifest_snapshot_path = slot_dir(runtime_id, slot_id) / "manifest.json"
        venv_python = slot_dir(runtime_id, slot_id) / ".venv" / "bin" / "python"
        w = WorkerProcess(
            worker_id=worker_id, model_id=job.model_id, runtime_id=runtime_id, slot_id=slot_id,
            tier=chosen.candidate.probe_tier or 3, venv_python=venv_python,
            socket_path=worker_socket_path(worker_id), manifest_path=manifest_snapshot_path, log_dir=LOG_DIR,
        )
        await supervisor.spawn(w)

        max_bytes = per_model_max(job.model_id, state.settings.memory)
        cache_bytes = per_model_cache_limit(job.model_id, state.settings.memory)
        wired_bytes = per_model_wired_limit(job.model_id, state.settings.memory)
        await w.conn.call("configure_memory", {"max_bytes": max_bytes, "cache_bytes": cache_bytes, "wired_bytes": wired_bytes})

        load_resp = await w.conn.call("load", {
            "model_path": entry.path, "family": entry.family or "", "quantization": entry.quantization, "options": {},
        }, timeout=120.0)
        if not load_resp.ok:
            raise RunnerError(load_resp.error.get("code", "MB_WORKER_CRASHED"), load_resp.error.get("message", "load failed"))
        w.tier = load_resp.result.get("tier", w.tier)

    job.transition(JobState.RUNNING)
    state.queue.save(job)

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    month_dir = OUTPUTS_DIR / time.strftime("%Y-%m")
    job_dir = month_dir / job.id
    job_dir.mkdir(parents=True, exist_ok=True)
    output_path = job.params.output_path or str(job_dir / "output.mp4")

    params_dict = job.params.to_dict()
    params_dict["output_path"] = output_path

    def on_event(evt):
        state.event_bus.publish(job.id, evt.to_dict())

    w.conn.on_event(on_event)
    w.state = "running"

    gen_resp = await w.conn.call("generate", params_dict, timeout=float(state.settings.generation.totalTimeoutSec))
    w.state = "loaded"

    if not gen_resp.ok:
        err = gen_resp.error or {}
        raise RunnerError(err.get("code", "MB_WORKER_CRASHED"), err.get("message", "generate failed"), err.get("hint"))

    result = gen_resp.result or {}
    job.output_path = result.get("output_path", output_path)
    job.transition(JobState.FINALIZING)
    state.queue.save(job)

    peak_bytes = result.get("peak_bytes", 0)
    if peak_bytes:
        record_observation(
            state.conn, model_id=job.model_id, runtime_slot=f"{runtime_id}/{slot_id}", tier=w.tier,
            width=job.params.width, height=job.params.height, num_frames=job.params.num_frames,
            steps=job.params.steps, peak_bytes=peak_bytes,
        )
        state.conn.commit()

    job.transition(JobState.SUCCEEDED)
    state.queue.save(job)
    state.event_bus.publish(job.id, {"event": "done", "output_path": job.output_path})


async def request_worker_cancel(state, job: Job) -> bool:
    """Forwards a cancel to the worker actually running `job`, if any (design
    doc §17 `Generating ─cancel─> canceled`). Previously a documented TODO —
    `POST /jobs/{id}/cancel` only handled QUEUED/ADMITTED and silently did
    nothing for a RUNNING job.

    Does NOT touch `job.state` directly: the in-flight `_run_job_inner()` task
    owns that job row and will transition it to CANCELED itself once the
    worker's `generate` RPC returns (see the MB_CANCELED handling in
    `run_job()` below) — writing to it from here too would race two
    independent state writers against the same row.
    """
    worker_id = job.model_id
    w = state.supervisor.workers.get(worker_id)
    if w is None or w.model_id != job.model_id or w.conn is None:
        return False
    try:
        await w.conn.call("cancel", {}, timeout=5.0)
    except Exception:
        return False
    return True


def estimate_for_job(state, job: Job) -> int:
    entry = state.catalog.get(job.model_id)
    if entry is None:
        return state.settings.memory.defaultPerModelMaxBytes  # will be rejected downstream anyway
    weight_bytes = entry.memory_hint_bytes or _dir_size(Path(entry.path))
    params = EstimateParams(
        model_id=job.model_id, family=entry.family or "", quantization=entry.quantization,
        weight_bytes=weight_bytes, width=job.params.width, height=job.params.height,
        num_frames=job.params.num_frames, steps=job.params.steps,
        memory_hint_bytes=entry.memory_hint_bytes, is_wan_family=(entry.family or "").startswith("wan"),
    )
    bytes_, _basis = estimate(state.conn, params)
    return bytes_


def _dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
