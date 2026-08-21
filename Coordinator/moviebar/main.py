"""Coordinator entry point (design doc §6, §14).

Runs two *separate* FastAPI apps behind two listeners:
  - `management_app` on the UNIX domain socket at control/coordinator.sock —
    management API (§14.1). ★ MUST NOT be reachable from the public TCP port.
  - `public_app` on TCP at settings.api.bind:settings.api.port — public
    generation API (§14.2) plus the ComfyUI-compatible endpoints.

★ Previously both listeners served the *same* `FastAPI` app instance, so the
"management API is UDS-only, never exposed on public TCP" guarantee
(design doc §14.1, §19.2) was actually false: anything reachable on the TCP
port could also call `/api/v1/*` — including adding a runtime (arbitrary
code execution), reading local model paths, and changing settings — with no
API-key gate at all if `api.bind` happened to be non-loopback. Splitting into
two app instances (both sharing one `CoordinatorState`) makes route exposure
match the documented listener boundary structurally, not just by convention.

★ Never imports mlx or any adapter/worker code — the Coordinator process
itself must stay MLX-free (design doc §6.1).
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from moviebar import __version__
from moviebar.api.comfyui_compat import router as comfyui_router
from moviebar.api.generate_public import router as public_router
from moviebar.api.management import router as management_router
from moviebar.database import DB_PATH, init_db, open_connection
from moviebar.errors import MovieBarError
from moviebar.jobs.queue import JobQueue
from moviebar.memory.watchdog import WatchdogLoop
from moviebar.runtimes.registry import Registry
from moviebar.settings import CONFIG_PATH, load_settings
from moviebar.state import CoordinatorState
from moviebar.workers.supervisor import WorkerSupervisor, worker_memory_usage

APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "MovieBar"
CONTROL_DIR = APP_SUPPORT_DIR / "control"
COORDINATOR_SOCK = CONTROL_DIR / "coordinator.sock"
LOG_DIR = APP_SUPPORT_DIR / "logs"

logger = logging.getLogger("moviebar")


def _seed_bundled_rules() -> None:
    """Copies the repo's Rules/*.txt samples into the user's rules dir on first
    run (design doc §12.3: generic-video / wan22 / ltx2 ship as samples). Only
    fills in files that don't exist yet — never overwrites user edits.
    """
    from moviebar.prompt.rulebook import RULES_DIR

    bundled_dir = Path(__file__).resolve().parents[2] / "Rules"
    if not bundled_dir.is_dir():
        return
    RULES_DIR.mkdir(parents=True, exist_ok=True)
    for src in bundled_dir.glob("*.txt"):
        dest = RULES_DIR / src.name
        if not dest.exists():
            dest.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")


class _SharedInit:
    """Builds `CoordinatorState` exactly once, shared by both apps' startup
    hooks (each app has its own `.state`, so the old "check app.state.coordinator"
    double-init guard no longer works across two app instances — an
    `asyncio.Lock` + single result slot replaces it).
    """

    def __init__(self) -> None:
        self.state: CoordinatorState | None = None
        self.lock = asyncio.Lock()
        self.db_conn = None
        self.watchdog: WatchdogLoop | None = None

    async def ensure(self) -> CoordinatorState:
        async with self.lock:
            if self.state is not None:
                return self.state

            APP_SUPPORT_DIR.mkdir(parents=True, exist_ok=True)
            CONTROL_DIR.mkdir(parents=True, exist_ok=True)
            LOG_DIR.mkdir(parents=True, exist_ok=True)

            init_db(DB_PATH)
            settings = load_settings(CONFIG_PATH)
            _seed_bundled_rules()

            conn = open_connection(DB_PATH)
            self.db_conn = conn

            registry = Registry()
            supervisor = WorkerSupervisor(
                worker_entry=Path(__file__).resolve().parents[2] / "Workers" / "common" / "server.py",
                stderr_log_dir=LOG_DIR,
            )
            supervisor.reap_orphans()

            queue = JobQueue(conn)
            state = CoordinatorState(settings=settings, conn=conn, registry=registry, supervisor=supervisor, queue=queue)

            from moviebar.jobs.runner import estimate_for_job, run_job
            from moviebar.jobs.scheduler import Scheduler
            from moviebar.memory.admission import WorkerMemoryUsage
            from moviebar.memory.watchdog import read_host_stats

            def loaded_workers_fn() -> list[WorkerMemoryUsage]:
                return [worker_memory_usage(w) for w in state.supervisor.workers.values()]

            def host_pressure_fn() -> float:
                return read_host_stats(state.settings.memory.totalBudgetBytes).pressure_ratio

            async def run_job_fn(job) -> None:
                await run_job(state, job)

            scheduler = Scheduler(
                conn, lambda: state.settings, estimate_fn=lambda job: estimate_for_job(state, job),
                loaded_workers_fn=loaded_workers_fn, host_pressure_fn=host_pressure_fn,
                run_job_fn=run_job_fn, max_concurrent_jobs=settings.generation.maxConcurrentJobs,
                admission_paused_fn=lambda: state.admission_paused,
            )
            state.scheduler = scheduler
            asyncio.create_task(scheduler.run())

            watchdog = WatchdogLoop(settings.memory.watchdog, settings.memory.totalBudgetBytes, supervisor, state)
            self.watchdog = watchdog
            asyncio.create_task(watchdog.run())
            asyncio.create_task(supervisor.heartbeat_loop())

            self.state = state
            return state

    async def shutdown(self) -> None:
        async with self.lock:
            if self.db_conn is None:
                return
            if self.watchdog is not None:
                self.watchdog.stop()
            if self.state is not None and self.state.scheduler is not None:
                self.state.scheduler.stop()
            self.db_conn.close()
            self.db_conn = None


def create_apps() -> tuple[FastAPI, FastAPI]:
    """Returns (management_app, public_app). See module docstring for why
    these are two separate `FastAPI` instances rather than one shared app."""
    shared = _SharedInit()

    management_app = FastAPI(title="MovieBar Coordinator (management)", version=__version__)
    management_app.include_router(management_router)

    public_app = FastAPI(title="MovieBar Coordinator (public)", version=__version__)
    public_app.include_router(public_router)
    public_app.include_router(comfyui_router)

    def _install_error_handler(app: FastAPI) -> None:
        @app.exception_handler(MovieBarError)
        async def moviebar_error_handler(request, exc: MovieBarError):
            return JSONResponse(status_code=exc.http_status, content=exc.to_dict())

    for app in (management_app, public_app):
        _install_error_handler(app)

        @app.on_event("startup")
        async def startup(app: FastAPI = app) -> None:
            app.state.coordinator = await shared.ensure()

        @app.on_event("shutdown")
        async def shutdown() -> None:
            await shared.shutdown()

    return management_app, public_app


management_app, public_app = create_apps()


async def _serve_uds(fastapi_app: FastAPI, socket_path: Path) -> None:
    socket_path.parent.mkdir(parents=True, exist_ok=True)
    socket_path.unlink(missing_ok=True)
    config = uvicorn.Config(fastapi_app, uds=str(socket_path), log_level="info")
    server = uvicorn.Server(config)
    await server.serve()


async def _serve_tcp(fastapi_app: FastAPI, host: str, port: int) -> None:
    config = uvicorn.Config(fastapi_app, host=host, port=port, log_level="info")
    server = uvicorn.Server(config)
    await server.serve()


async def amain() -> None:
    settings = load_settings(CONFIG_PATH)
    tasks = [_serve_uds(management_app, COORDINATOR_SOCK)]
    if settings.api.enabled:
        tasks.append(_serve_tcp(public_app, settings.api.bind, settings.api.port))
    await asyncio.gather(*tasks)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(amain())


if __name__ == "__main__":
    main()
