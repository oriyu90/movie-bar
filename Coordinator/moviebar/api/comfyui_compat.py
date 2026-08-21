"""ComfyUI-shaped HTTP endpoints (`/prompt`, `/history`, `/queue`, `/interrupt`,
`/view`), mounted on the public TCP API alongside `/v1/*` (design doc §14.2).

★ Scope, by design: MovieBar does not execute arbitrary ComfyUI workflow
graphs — there is no node-graph executor here. This is a best-effort adapter
that walks a submitted workflow's node graph for recognizable literal
(non-link) widget values — prompt/negative text, width/height, frame count,
steps, cfg, seed, and a checkpoint/model name — and maps them onto MovieBar's
own single video-generation job. It exists so that ComfyUI-ecosystem clients
that already know how to build a `/prompt` payload and poll `/history`
/`/queue` can point at MovieBar without a custom integration, not so that any
existing ComfyUI *workflow* (custom nodes, multi-stage pipelines, etc.) will
run unmodified. Unrecognized nodes are simply ignored, not executed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request

from moviebar.api.auth import require_api_key
from moviebar.jobs.models import GenerationParams, Job, JobState, validate_frames

router = APIRouter()


def _state(request: Request):
    return request.app.state.coordinator


def _is_link(value: Any) -> bool:
    """ComfyUI represents a graph edge as `[source_node_id, output_index]`;
    a literal widget value is anything else (str/int/float/bool)."""
    return isinstance(value, list) and len(value) == 2 and isinstance(value[0], str)


_SCALAR_FIELDS: tuple[tuple[str, str], ...] = (
    ("width", "width"), ("height", "height"),
    ("length", "num_frames"), ("num_frames", "num_frames"), ("frame_count", "num_frames"),
    ("fps", "fps"), ("steps", "steps"), ("cfg", "guidance"), ("seed", "seed"),
)


def extract_params_from_graph(prompt_graph: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Best-effort extraction of (normalized §9.2 params, checkpoint/model name)
    from a ComfyUI-shaped `{node_id: {"class_type", "inputs"}}` graph. See
    module docstring for what this does and does not attempt.
    """
    nodes = {k: v for k, v in prompt_graph.items() if isinstance(v, dict)}
    values: dict[str, Any] = {}
    ckpt_name: str | None = None
    texts: list[str] = []

    # Pass 1: resolve positive/negative prompt text via a KSampler-shaped
    # node's links, and its own sampler params — this correctly distinguishes
    # positive from negative, which a flat scan below cannot.
    sampler_node = next(
        (n for n in nodes.values() if str(n.get("class_type", "")).startswith("KSampler")), None
    )
    if sampler_node is not None:
        inputs = sampler_node.get("inputs", {})
        for src_key, dst_key in (("seed", "seed"), ("steps", "steps"), ("cfg", "guidance")):
            v = inputs.get(src_key)
            if v is not None and not _is_link(v):
                values[dst_key] = v
        for side, dst_key in (("positive", "prompt"), ("negative", "negative_prompt")):
            link = inputs.get(side)
            if _is_link(link):
                ref = nodes.get(link[0])
                text = ref.get("inputs", {}).get("text") if ref else None
                if isinstance(text, str):
                    values[dst_key] = text

    # Pass 2: flat scan for everything else, and the whole fallback path when
    # there was no KSampler-shaped node at all.
    for node in nodes.values():
        inputs = node.get("inputs", {})
        class_type = str(node.get("class_type", ""))
        if "Loader" in class_type and ckpt_name is None:
            for key in ("ckpt_name", "unet_name", "model_name"):
                v = inputs.get(key)
                if isinstance(v, str):
                    ckpt_name = v
                    break
        for src_key, dst_key in _SCALAR_FIELDS:
            if dst_key in values:
                continue
            v = inputs.get(src_key)
            if v is not None and not _is_link(v):
                values[dst_key] = v
        text = inputs.get("text")
        if isinstance(text, str):
            texts.append(text)

    if "prompt" not in values and texts:
        values["prompt"] = texts[0]
    if "negative_prompt" not in values and len(texts) > 1:
        values["negative_prompt"] = texts[1]

    return values, ckpt_name


def _resolve_model_id(state, explicit_model_id: str | None, ckpt_name: str | None) -> str | None:
    if explicit_model_id:
        return explicit_model_id
    if not ckpt_name:
        return None
    for entry in state.catalog.list():
        if ckpt_name in (entry.model_id, entry.display_name, Path(entry.path).name):
            return entry.model_id
    return None


@router.post("/prompt")
async def queue_prompt(request: Request, body: dict[str, Any], authorization: str | None = Header(default=None)):
    require_api_key(request, authorization)
    st = _state(request)

    graph = body.get("prompt")
    if not isinstance(graph, dict):
        raise HTTPException(400, detail={"error": {"code": "MB_UNSUPPORTED_PARAMETER", "message": "'prompt' must be a ComfyUI-shaped node graph object"}})

    values, ckpt_name = extract_params_from_graph(graph)
    model_id = _resolve_model_id(st, body.get("model_id"), ckpt_name)
    if model_id is None:
        raise HTTPException(400, detail={
            "error": {"code": "MB_NO_COMPATIBLE_RUNTIME",
                      "message": "could not resolve a MovieBar model from this workflow",
                      "hint": "include a Loader node whose ckpt_name/unet_name matches a MovieBar model_id "
                               "or display name, or pass a top-level \"model_id\""}
        })

    params = GenerationParams.from_dict(values)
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

    return {"prompt_id": job.id, "number": job.queue_order, "node_errors": {}}


def _history_entry(job: Job) -> dict[str, Any]:
    outputs: dict[str, Any] = {}
    if job.state == JobState.SUCCEEDED and job.output_path:
        outputs = {"movie_bar": {"videos": [{"filename": Path(job.output_path).name, "subfolder": "", "type": "output"}]}}
    return {
        "prompt": [job.queue_order, job.id, {}],
        "outputs": outputs,
        "status": {
            "status_str": job.state.value,
            "completed": job.state == JobState.SUCCEEDED,
            "messages": [["error", job.error]] if job.error else [],
        },
    }


@router.get("/history/{prompt_id}")
async def get_history_one(prompt_id: str, request: Request, authorization: str | None = Header(default=None)):
    require_api_key(request, authorization)
    st = _state(request)
    job = st.queue.get(prompt_id)
    if job is None:
        return {}
    return {job.id: _history_entry(job)}


@router.get("/history")
async def get_history(request: Request, max_items: int = 50, authorization: str | None = Header(default=None)):
    require_api_key(request, authorization)
    st = _state(request)
    jobs = sorted(st.queue.list(), key=lambda j: j.updated_at, reverse=True)[:max_items]
    return {j.id: _history_entry(j) for j in jobs}


@router.get("/queue")
async def get_queue(request: Request, authorization: str | None = Header(default=None)):
    require_api_key(request, authorization)
    st = _state(request)
    jobs = st.queue.list()
    running = [[j.queue_order, j.id, {}] for j in jobs if j.state == JobState.RUNNING]
    pending = [[j.queue_order, j.id, {}] for j in jobs if j.state in (JobState.QUEUED, JobState.ADMITTED)]
    return {"queue_running": running, "queue_pending": pending}


@router.post("/interrupt")
async def interrupt(request: Request, authorization: str | None = Header(default=None)):
    require_api_key(request, authorization)
    st = _state(request)
    from moviebar.jobs.runner import request_worker_cancel

    running = next((j for j in st.queue.list() if j.state == JobState.RUNNING), None)
    if running is not None:
        await request_worker_cancel(st, running)
    return {}


@router.get("/view")
async def view_output(filename: str, request: Request, authorization: str | None = Header(default=None)):
    require_api_key(request, authorization)
    st = _state(request)
    from fastapi.responses import FileResponse

    for job in st.queue.list(JobState.SUCCEEDED):
        if job.output_path and Path(job.output_path).name == filename:
            return FileResponse(job.output_path, media_type="video/mp4")
    raise HTTPException(404, detail="output not found")
