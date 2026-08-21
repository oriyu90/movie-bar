"""Worker process supervision: spawn, orphan reap, crash restart (design doc §6.1, §19.4.5).

★ Orphan reap MUST match the pid against its recorded command line (not pid alone) —
pid reuse could otherwise kill an unrelated process.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from moviebar.memory.admission import WorkerMemoryUsage, WorkerState
from moviebar.memory.watchdog import WorkerHeartbeat
from moviebar.workers.transport import WorkerConnection

CONTROL_DIR = Path.home() / "Library" / "Application Support" / "MovieBar" / "control"
MAX_RESTARTS = 2
RESTART_BACKOFF_BASE_SEC = 2.0


def worker_socket_path(worker_id: str) -> Path:
    h8 = hashlib.sha256(worker_id.encode("utf-8")).hexdigest()[:8]
    return CONTROL_DIR / f"w-{h8}.sock"


WORKERS_ROOT = Path(__file__).resolve().parents[3] / "Workers"


@dataclass
class WorkerProcess:
    worker_id: str
    model_id: str
    runtime_id: str
    slot_id: str
    tier: int
    venv_python: Path
    socket_path: Path
    manifest_path: Path
    log_dir: Path
    proc: asyncio.subprocess.Process | None = None
    conn: WorkerConnection | None = None
    pid: int | None = None
    started_at: float = field(default_factory=time.time)
    last_heartbeat_at: float = field(default_factory=time.time)
    restart_count: int = 0
    state: str = "starting"  # starting|loaded|running|stopping|stopped|failed
    # ★ Populated from the worker's "stats" RPC (Workers/common/memory_guard.py:
    # current_stats(), backed by mx.get_active_memory()/get_peak_memory()/
    # get_cache_memory()) by heartbeat_loop() below. This is the real-usage
    # source for /api/v1/status, /api/v1/memory, and admission (design doc §10).
    resident_bytes: int = 0
    peak_bytes: int = 0
    cache_bytes: int = 0
    stats_updated_at: float | None = None


def worker_memory_usage(w: WorkerProcess) -> WorkerMemoryUsage:
    """Converts one supervised worker into the admission ledger's shape (design
    doc §10.2 layer 2), using real stats reported over the "stats" RPC
    (`heartbeat_loop()` above) rather than a hardcoded 0.

    For tier 0/1 (resident weights), `resident_bytes` is what actually counts.
    For tier 2/3 (no resident weights, §9.3.6), only a *running* job's peak
    counts — `peak_bytes` is the last-observed MLX peak from `stats`, a
    reasonable live proxy since it is refreshed every heartbeat tick while a
    job is running.
    """
    state = WorkerState.RUNNING if w.state == "running" else WorkerState.LOADED
    return WorkerMemoryUsage(
        worker_id=w.worker_id, model_id=w.model_id, tier=w.tier, state=state,
        resident_bytes=w.resident_bytes, running_peak_estimate=w.peak_bytes,
    )


class WorkerSupervisor:
    def __init__(self, worker_entry: Path, stderr_log_dir: Path):
        self.worker_entry = worker_entry
        self.stderr_log_dir = stderr_log_dir
        self.workers: dict[str, WorkerProcess] = {}

    def _worker_json_path(self) -> Path:
        return CONTROL_DIR / "worker.json"

    def reap_orphans(self) -> None:
        """Kill any worker process left over from a previous Coordinator run.

        ★ Verifies the recorded command line still matches before sending a signal,
        guarding against pid reuse (design doc §19.4.5).
        """
        path = self._worker_json_path()
        if not path.exists():
            return
        try:
            records = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            records = []
        for rec in records:
            pid = rec.get("pid")
            expected_cmdline = rec.get("cmdline")
            if not pid or not expected_cmdline:
                continue
            try:
                actual = subprocess.check_output(["ps", "-p", str(pid), "-o", "command="], text=True).strip()
            except subprocess.CalledProcessError:
                continue  # process no longer exists
            if actual == expected_cmdline:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        path.unlink(missing_ok=True)

    def _persist_worker_registry(self) -> None:
        records = [
            {"pid": w.pid, "cmdline": " ".join(self._cmdline(w)), "worker_id": w.worker_id}
            for w in self.workers.values()
            if w.pid is not None
        ]
        CONTROL_DIR.mkdir(parents=True, exist_ok=True)
        self._worker_json_path().write_text(json.dumps(records))

    def _cmdline(self, w: WorkerProcess) -> list[str]:
        return [
            str(w.venv_python), str(WORKERS_ROOT / "common" / "server.py"),
            "--socket", str(w.socket_path),
            "--manifest", str(w.manifest_path),
            "--venv-python", str(w.venv_python),
            "--log-dir", str(w.log_dir),
        ]

    async def spawn(self, w: WorkerProcess) -> None:
        w.socket_path.parent.mkdir(parents=True, exist_ok=True)
        w.socket_path.unlink(missing_ok=True)
        self.stderr_log_dir.mkdir(parents=True, exist_ok=True)
        # ★ stderr MUST go to a file, never left as an unread pipe (design doc §9.3.4, §19.4.2).
        stderr_path = self.stderr_log_dir / f"{w.worker_id}.stderr.log"
        stderr_file = open(stderr_path, "ab")
        proc = await asyncio.create_subprocess_exec(
            *self._cmdline(w),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=stderr_file,
        )
        w.proc = proc
        w.pid = proc.pid
        w.started_at = time.time()
        w.state = "starting"
        self.workers[w.worker_id] = w
        self._persist_worker_registry()

        # Wait for the socket to appear, then connect.
        deadline = time.time() + 30.0
        while not w.socket_path.exists() and time.time() < deadline:
            await asyncio.sleep(0.1)
        w.conn = await WorkerConnection.connect(w.socket_path)
        w.state = "loaded"
        w.last_heartbeat_at = time.time()

    async def restart_with_backoff(self, worker_id: str) -> bool:
        """Returns False once MAX_RESTARTS is exceeded (worker marked Failed, no more retries)."""
        w = self.workers.get(worker_id)
        if w is None:
            return False
        if w.restart_count >= MAX_RESTARTS:
            w.state = "failed"
            return False
        w.restart_count += 1
        await asyncio.sleep(RESTART_BACKOFF_BASE_SEC * (2 ** (w.restart_count - 1)))
        await self.spawn(w)
        return True

    def heartbeats(self) -> list[WorkerHeartbeat]:
        return [
            WorkerHeartbeat(worker_id=w.worker_id, last_heartbeat_at=w.last_heartbeat_at, loaded_at=w.started_at)
            for w in self.workers.values()
        ]

    async def heartbeat_loop(self, interval_sec: float = 1.0) -> None:
        """★ Keeps `last_heartbeat_at` fresh for every worker via a lightweight
        `stats` ping (design doc §10.2 layer 3: "ワーカーからは1秒周期で...受け取る").
        Without this, WatchdogLoop.evaluate() sees a stale heartbeat on any
        worker that isn't mid-generate and kills it as "hung" after
        heartbeatTimeoutSec (default 5s) even though it is perfectly healthy.
        A worker that stops responding to this ping (crashed/hung) simply
        stops getting its heartbeat refreshed, so the watchdog still catches
        real hangs.
        """
        while True:
            for w in list(self.workers.values()):
                if w.conn is None:
                    continue
                try:
                    resp = await w.conn.call("stats", {}, timeout=2.0)
                    w.last_heartbeat_at = time.time()
                    if resp.ok and resp.result:
                        w.resident_bytes = resp.result.get("active", w.resident_bytes)
                        w.peak_bytes = resp.result.get("peak", w.peak_bytes)
                        w.cache_bytes = resp.result.get("cache", w.cache_bytes)
                        w.stats_updated_at = time.time()
                except Exception:
                    pass  # let the watchdog's timeout catch a truly dead worker
            await asyncio.sleep(interval_sec)

    async def evict(self, worker_id: str) -> None:
        await self.kill(worker_id)

    async def kill(self, worker_id: str) -> None:
        w = self.workers.pop(worker_id, None)
        if w is None:
            return
        if w.conn is not None:
            await w.conn.close()
        if w.proc is not None and w.proc.returncode is None:
            w.proc.terminate()
            try:
                await asyncio.wait_for(w.proc.wait(), timeout=3.0)
            except TimeoutError:
                w.proc.kill()
        self._persist_worker_registry()
