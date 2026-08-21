"""Public generation API — /v1/* (design doc §14.2).

Exposed on TCP (default 127.0.0.1:11470). MUST NOT include management
operations, local real paths, or runtime updates — only generation.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request

from moviebar.api.auth import require_api_key as _require_api_key
from moviebar.api.sse import job_events_response
from moviebar.jobs.models import GenerationParams, Job, JobState, validate_frames

router = APIRouter(prefix="/v1")


def _state(request: Request):
    return request.app.state.coordinator


@router.get("/models")
async def public_list_models(request: Request, authorization: str | None = Header(default=None)):
    _require_api_key(request, authorization)
    st = _state(request)
    # ★ internal id + display name only — no local real paths (design doc §8.4, §14.2 MUST).
    return {"data": [{"id": e.model_id, "name": e.display_name or e.model_id} for e in st.catalog.list()]}


@router.post("/videos/generations")
async def create_generation(request: Request, body: dict[str, Any], authorization: str | None = Header(default=None)):
    _require_api_key(request, authorization)
    st = _state(request)

    model_id = body.get("model")
    if not model_id:
        raise HTTPException(400, detail={"error": {"code": "MB_UNSUPPORTED_PARAMETER", "message": "model is required"}})

    params = GenerationParams.from_dict(body)
    frame_fix = validate_frames(params.num_frames)
    if frame_fix is not None:
        raise HTTPException(400, detail={
            "error": {"code": "MB_INVALID_FRAMES", "message": f"{params.num_frames} is not 4n+1", "hint": str(frame_fix)}
        })

    if params.image_path:
        from moviebar.api.images import validate_image_source

        validate_image_source(params.image_path, st.settings)

    job = Job.new(model_id, params)
    st.queue.enqueue(job)
    if st.scheduler is not None:
        st.scheduler.notify()
    return {"id": job.id, "status": job.state.value}


@router.get("/videos/generations/{gen_id}")
async def get_generation(gen_id: str, request: Request, authorization: str | None = Header(default=None)):
    _require_api_key(request, authorization)
    st = _state(request)
    job = st.queue.get(gen_id)
    if job is None:
        raise HTTPException(404, detail="not found")
    # ★ no local filesystem path here — the public API MUST NOT expose real
    # local paths (design doc §14.2). Use GET .../content to fetch the file.
    return {"id": job.id, "status": job.state.value, "ready": job.state == JobState.SUCCEEDED}


@router.get("/videos/generations/{gen_id}/events")
async def generation_events(gen_id: str, request: Request, authorization: str | None = Header(default=None)):
    _require_api_key(request, authorization)
    st = _state(request)
    return job_events_response(st.event_bus, gen_id)


@router.get("/videos/generations/{gen_id}/content")
async def generation_content(gen_id: str, request: Request, authorization: str | None = Header(default=None)):
    _require_api_key(request, authorization)
    st = _state(request)
    from fastapi.responses import FileResponse

    job = st.queue.get(gen_id)
    if job is None or not job.output_path:
        raise HTTPException(404, detail="output not available")
    return FileResponse(job.output_path, media_type="video/mp4")


@router.delete("/videos/generations/{gen_id}")
async def cancel_generation(gen_id: str, request: Request, authorization: str | None = Header(default=None)):
    _require_api_key(request, authorization)
    st = _state(request)

    job = st.queue.get(gen_id)
    if job is None:
        raise HTTPException(404, detail="not found")
    if job.state in (JobState.QUEUED, JobState.ADMITTED):
        job.transition(JobState.CANCELED)
        st.queue.save(job)
        return {"status": "canceled"}
    if job.state == JobState.RUNNING:
        from moviebar.jobs.runner import request_worker_cancel

        forwarded = await request_worker_cancel(st, job)
        return {"status": "cancel_requested" if forwarded else "cancel_failed_no_worker"}
    return {"status": "not_cancelable"}
