"""moviebarctl — CLI client of the management API (design doc §15, §6.3 R6).

★ No business logic here — every subcommand is a thin call to /api/v1/*.
Talks over the UDS coordinator.sock via a custom httpx transport.
"""

from __future__ import annotations

import json as jsonlib
import sys
from pathlib import Path

import httpx
import typer

app = typer.Typer(add_completion=False)
model_app = typer.Typer(add_completion=False)
runtime_app = typer.Typer(add_completion=False)
job_app = typer.Typer(add_completion=False)
queue_app = typer.Typer(add_completion=False)
memory_app = typer.Typer(add_completion=False)
prompt_app = typer.Typer(add_completion=False)
config_app = typer.Typer(add_completion=False)
service_app = typer.Typer(add_completion=False)
output_app = typer.Typer(add_completion=False)

app.add_typer(model_app, name="model")
app.add_typer(runtime_app, name="runtime")
app.add_typer(job_app, name="job")
app.add_typer(queue_app, name="queue")
app.add_typer(memory_app, name="memory")
app.add_typer(prompt_app, name="prompt")
app.add_typer(config_app, name="config")
app.add_typer(service_app, name="service")
app.add_typer(output_app, name="output")

COORDINATOR_SOCK = Path.home() / "Library" / "Application Support" / "MovieBar" / "control" / "coordinator.sock"

# Exit codes (design doc §15)
EXIT_OK = 0
EXIT_INVALID_INPUT = 2
EXIT_NOT_RUNNING = 3
EXIT_CONFLICT = 4
EXIT_INCOMPATIBLE = 5
EXIT_UPDATE_FAILED = 6
EXIT_AUTH_FAILED = 7
EXIT_INTERNAL = 8
EXIT_MEMORY_CONSTRAINT = 9


def _client() -> httpx.Client:
    transport = httpx.HTTPTransport(uds=str(COORDINATOR_SOCK))
    return httpx.Client(transport=transport, base_url="http://coordinator")


def _call(method: str, path: str, *, json: dict | None = None, params: dict | None = None) -> dict:
    try:
        with _client() as client:
            resp = client.request(method, path, json=json, params=params, timeout=30.0)
    except httpx.ConnectError:
        typer.echo("error: MovieBar Coordinator is not running (moviebarctl service start)", err=True)
        raise typer.Exit(EXIT_NOT_RUNNING) from None

    if resp.status_code >= 400:
        try:
            body = resp.json()
        except ValueError:
            body = {"error": {"message": resp.text}}
        typer.echo(jsonlib.dumps(body, ensure_ascii=False), err=True)
        code = body.get("error", {}).get("code", "")
        if resp.status_code == 401:
            raise typer.Exit(EXIT_AUTH_FAILED)
        if code in ("MB_EXCEEDS_MODEL_LIMIT", "MB_EXCEEDS_TOTAL_BUDGET", "MB_OOM_MODEL_LIMIT", "MB_HOST_MEMORY_PRESSURE"):
            raise typer.Exit(EXIT_MEMORY_CONSTRAINT)
        if code == "MB_NO_COMPATIBLE_RUNTIME":
            raise typer.Exit(EXIT_INCOMPATIBLE)
        if code in ("MB_RUNTIME_INSTALL_FAILED", "MB_RUNTIME_PROBE_FAILED"):
            raise typer.Exit(EXIT_UPDATE_FAILED)
        if resp.status_code == 409:
            raise typer.Exit(EXIT_CONFLICT)
        if resp.status_code in (400, 422):
            raise typer.Exit(EXIT_INVALID_INPUT)
        raise typer.Exit(EXIT_INTERNAL)

    return resp.json()


def _print(data: dict, as_json: bool) -> None:
    if as_json:
        typer.echo(jsonlib.dumps(data, ensure_ascii=False, indent=2))
    else:
        for k, v in data.items():
            typer.echo(f"{k}: {v}")


def parse_size(value: str) -> int:
    """Accepts GiB/GB/MiB/bare bytes (design doc §15)."""
    value = value.strip()
    multipliers = {"GiB": 1024**3, "GB": 1000**3, "MiB": 1024**2, "MB": 1000**2, "KiB": 1024, "KB": 1000}
    for suffix, mult in multipliers.items():
        if value.endswith(suffix):
            return int(float(value[: -len(suffix)]) * mult)
    return int(value)


@app.command()
def status(json: bool = False, watch: bool = False):
    data = _call("GET", "/api/v1/status")
    _print(data, json)


@app.command()
def diagnostics(json: bool = False):
    data = _call("GET", "/api/v1/diagnostics")
    _print(data, json)


@service_app.command("start")
def service_start():
    import subprocess

    subprocess.run(["launchctl", "kickstart", "-k", f"gui/{_uid()}/com.yukiorita.MovieBar.Coordinator"])


@service_app.command("stop")
def service_stop():
    import subprocess

    subprocess.run(["launchctl", "bootout", f"gui/{_uid()}/com.yukiorita.MovieBar.Coordinator"])


@service_app.command("restart")
def service_restart():
    service_stop()
    service_start()


@service_app.command("status")
def service_status():
    try:
        data = _call("GET", "/api/v1/health")
        typer.echo(f"running ({data.get('version')})")
    except typer.Exit:
        raise


def _uid() -> int:
    import os

    return os.getuid()


# -- model --------------------------------------------------------------

@model_app.command("list")
def model_list(json: bool = False, family: str = typer.Option(None, "--family"), loadable: bool = False):
    data = _call("GET", "/api/v1/models")
    _print(data, json)


@model_app.command("add")
def model_add(source: str, as_runtime: bool = False, name: str = typer.Option(None), json: bool = False):
    data = _call("POST", "/api/v1/models", json={"source": source, "as_model": not as_runtime})
    _print(data, json)


@model_app.command("load")
def model_load(model_id: str, runtime: str = typer.Option(None, "--runtime"), wait: bool = False):
    if runtime:
        # "<runtime-id>[@slot]" per design doc §15 — slot pinning isn't tracked
        # per-model yet (only the runtime itself), so drop an "@slot" suffix.
        runtime_id = runtime.split("@", 1)[0]
        _call("PUT", f"/api/v1/models/{model_id}/pin-runtime", json={"runtime_id": runtime_id})
    data = _call("POST", f"/api/v1/models/{model_id}/load", json={})
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@model_app.command("pin-runtime")
def model_pin_runtime(model_id: str, runtime_id: str):
    data = _call("PUT", f"/api/v1/models/{model_id}/pin-runtime", json={"runtime_id": runtime_id})
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@model_app.command("runtimes")
def model_runtimes_cmd(model_id: str):
    data = _call("GET", f"/api/v1/models/{model_id}/runtimes")
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@model_app.command("memory")
def model_memory(model_id: str, max: str = typer.Option(None), cache: str = typer.Option(None), wired: str = typer.Option(None)):
    body = {}
    if max:
        body["max"] = parse_size(max)
    if cache:
        body["cache"] = parse_size(cache)
    if wired:
        body["wired"] = parse_size(wired)
    data = _call("PUT", f"/api/v1/models/{model_id}/memory", json=body)
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


# -- runtime --------------------------------------------------------------

@runtime_app.command("list")
def runtime_list(json: bool = False):
    data = _call("GET", "/api/v1/runtimes")
    _print(data, json)


@runtime_app.command("add")
def runtime_add(
    url: str,
    ref: str = typer.Option(None, "--ref"),
    version: str = typer.Option(None, "--version"),
    manifest: Path = typer.Option(None, "--manifest"),
    i_understand_this_runs_remote_code: bool = typer.Option(False, "--i-understand-this-runs-remote-code"),
    wait: bool = False,
):
    manifest_data = jsonlib.loads(manifest.read_text()) if manifest else None
    data = _call("POST", "/api/v1/runtimes", json={
        "url": url, "ref": ref, "manifest": manifest_data,
        "confirmed": i_understand_this_runs_remote_code,
    })
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@runtime_app.command("probe")
def runtime_probe(runtime_id: str):
    data = _call("POST", f"/api/v1/runtimes/{runtime_id}/probe")
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@runtime_app.command("rollback")
def runtime_rollback(runtime_id: str):
    data = _call("POST", f"/api/v1/runtimes/{runtime_id}/rollback")
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@runtime_app.command("slots")
def runtime_slots_cmd(runtime_id: str):
    data = _call("GET", f"/api/v1/runtimes/{runtime_id}/slots")
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


# -- generate / job / queue -----------------------------------------------

@app.command()
def generate(
    prompt: str = typer.Option(...),
    negative: str = typer.Option(None, "--negative"),
    model: str = typer.Option(..., "--model"),
    mode: str = typer.Option("t2v", "--mode"),
    image: str = typer.Option(None, "--image"),
    width: int = typer.Option(1280),
    height: int = typer.Option(704),
    frames: int = typer.Option(81, "--frames"),
    fps: int = typer.Option(24),
    steps: int = typer.Option(40),
    guidance: str = typer.Option("5.0"),
    shift: float = typer.Option(5.0),
    scheduler: str = typer.Option("unipc"),
    seed: int = typer.Option(-1),
    lora: list[str] = typer.Option(None, "--lora"),
    pipeline: str = typer.Option(None, "--pipeline"),
    rewrite: bool = False,
    out: str = typer.Option(None, "--out"),
    wait: bool = False,
    json: bool = False,
):
    body = {
        "model_id": model, "mode": mode, "prompt": prompt, "negative_prompt": negative,
        "image_path": image, "width": width, "height": height, "num_frames": frames,
        "fps": fps, "steps": steps, "shift": shift, "scheduler": scheduler, "seed": seed,
        "pipeline": pipeline, "output_path": out,
    }
    data = _call("POST", "/api/v1/generate", json=body)
    _print(data, json)


@job_app.command("list")
def job_list(state: str = typer.Option(None), json: bool = False):
    data = _call("GET", "/api/v1/jobs", params={"state": state} if state else None)
    _print(data, json)


@job_app.command("show")
def job_show(job_id: str, json: bool = False):
    data = _call("GET", f"/api/v1/jobs/{job_id}")
    _print(data, json)


@job_app.command("watch")
def job_watch(job_id: str):
    """Streams SSE progress/log/done/error events for a job (design doc §9.1, §15)."""
    import httpx as _httpx

    transport = _httpx.HTTPTransport(uds=str(COORDINATOR_SOCK))
    try:
        with _httpx.Client(transport=transport, base_url="http://coordinator") as client, client.stream(
            "GET", f"/api/v1/jobs/{job_id}/events", timeout=None
        ) as resp:
            for line in resp.iter_lines():
                if line.startswith("data:"):
                    typer.echo(line[len("data:") :].strip())
    except httpx.ConnectError:
        typer.echo("error: MovieBar Coordinator is not running", err=True)
        raise typer.Exit(EXIT_NOT_RUNNING) from None


@job_app.command("cancel")
def job_cancel(job_id: str):
    data = _call("POST", f"/api/v1/jobs/{job_id}/cancel")
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@queue_app.command("list")
def queue_list():
    data = _call("GET", "/api/v1/jobs", params={"state": "queued"})
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@queue_app.command("promote")
def queue_promote(job_id: str):
    data = _call("POST", f"/api/v1/queue/{job_id}/promote")
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@queue_app.command("reorder")
def queue_reorder(job_ids: list[str]):
    data = _call("PUT", "/api/v1/queue/order", json={"job_ids": job_ids})
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


# -- memory --------------------------------------------------------------

@memory_app.command("show")
def memory_show(json: bool = False):
    data = _call("GET", "/api/v1/memory")
    _print(data, json)


@memory_app.command("budget")
def memory_budget(total: str = typer.Option(None), per_model: str = typer.Option(None, "--per-model"), cache: str = typer.Option(None)):
    body = {}
    if total:
        body["total"] = parse_size(total)
    if per_model:
        body["per_model"] = parse_size(per_model)
    if cache:
        body["cache"] = parse_size(cache)
    data = _call("PUT", "/api/v1/memory/budget", json=body)
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@memory_app.command("multi-load")
def memory_multi_load(
    enable: bool = typer.Option(False, "--enable"),
    disable: bool = typer.Option(False, "--disable"),
    budget: str = typer.Option(None),
    max_models: int = typer.Option(None, "--max-models"),
):
    body: dict = {}
    if enable:
        body["multi_load_enabled"] = True
    if disable:
        body["multi_load_enabled"] = False
    if budget:
        body["multi_load_budget"] = parse_size(budget)
    if max_models:
        body["multi_load_max_models"] = max_models
    data = _call("PUT", "/api/v1/memory/budget", json=body)
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@memory_app.command("estimate")
def memory_estimate(model: str = typer.Option(...), width: int = typer.Option(...), height: int = typer.Option(...), frames: int = typer.Option(...)):
    data = _call("GET", "/api/v1/memory/estimate", params={"model_id": model, "width": width, "height": height, "num_frames": frames})
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


# -- prompt --------------------------------------------------------------

@prompt_app.command("rewrite")
def prompt_rewrite_cmd(prompt: str = typer.Option(...), model: str = typer.Option(None), json: bool = False):
    data = _call("POST", "/api/v1/prompt/rewrite", json={"prompt": prompt, "model_id": model})
    _print(data, json)


prompt_rules_app = typer.Typer(add_completion=False)
prompt_app.add_typer(prompt_rules_app, name="rules")


@prompt_rules_app.command("list")
def prompt_rules_list(json: bool = False):
    data = _call("GET", "/api/v1/prompt/rules")
    _print(data, json)


@prompt_rules_app.command("add")
def prompt_rules_add(rule_id: str, file: Path = typer.Option(..., "--file")):
    content = file.read_text(encoding="utf-8")
    data = _call("POST", "/api/v1/prompt/rules", json={"rule_id": rule_id, "content": content})
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@prompt_rules_app.command("rm")
def prompt_rules_rm(rule_id: str):
    data = _call("DELETE", f"/api/v1/prompt/rules/{rule_id}")
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@prompt_rules_app.command("bind")
def prompt_rules_bind(
    rule_id: str,
    model_id: str = typer.Option(None, "--model"),
    family: str = typer.Option(None, "--family"),
):
    match = {}
    if model_id:
        match["model_id"] = model_id
    if family:
        match["family"] = family
    data = _call("PUT", "/api/v1/prompt/rules/bindings", json={"match": match, "rule": rule_id})
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@prompt_rules_app.command("test")
def prompt_rules_test(prompt: str = typer.Option(...), model: str = typer.Option(None)):
    data = _call("POST", "/api/v1/prompt/rewrite", json={"prompt": prompt, "model_id": model})
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@prompt_app.command("provider")
def prompt_provider_test():
    data = _call("POST", "/api/v1/prompt/provider/test")
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


# -- config --------------------------------------------------------------

@config_app.command("get")
def config_get(key: str = typer.Argument(None), json: bool = False):
    data = _call("GET", "/api/v1/settings")
    if key:
        for part in key.split("."):
            data = data.get(part, {}) if isinstance(data, dict) else {}
        typer.echo(data if not json else jsonlib.dumps(data))
    else:
        _print(data, json)


@config_app.command("set")
def config_set(key: str, value: str):
    parts = key.split(".")
    body: dict = {}
    cursor = body
    for part in parts[:-1]:
        cursor = cursor.setdefault(part, {})
    # Accept "50000000000" / "true" / "1.5" / '"literal string"' as their real
    # JSON type (Settings fields are typed — sending a bare string for an int
    # or bool field either fails pydantic validation or silently coerces
    # oddly). Falls back to the raw string for values that aren't valid JSON
    # (e.g. `guiLanguage ja`, an unquoted bareword).
    try:
        cursor[parts[-1]] = jsonlib.loads(value)
    except jsonlib.JSONDecodeError:
        cursor[parts[-1]] = value
    data = _call("PUT", "/api/v1/settings", json=body)
    typer.echo(jsonlib.dumps(data, ensure_ascii=False))


@app.command("api")
def api_test_port(port: int):
    """Checks whether `port` is free on 127.0.0.1 by attempting to bind it
    directly — no Coordinator round-trip needed (there is no
    `/api/v1/settings/api-listener/test` endpoint implemented yet).
    """
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
        typer.echo(f"port {port} is free")
    except OSError as e:
        typer.echo(f"port {port} is in use: {e}", err=True)
        raise typer.Exit(EXIT_CONFLICT) from None
    finally:
        sock.close()


if __name__ == "__main__":
    app()
