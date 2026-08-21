"""Layer 3 — runtime memory watchdog (design doc §10.2).

Polls host memory pressure every 2s and worker heartbeats every 1s. Pure
decision logic lives in `evaluate()` so it can be unit tested without a
real event loop; `WatchdogLoop` wires it to asyncio + host stats.
"""

from __future__ import annotations

import asyncio
import subprocess
import time
from dataclasses import dataclass
from enum import Enum

from moviebar.settings import WatchdogSettings


class WatchdogAction(str, Enum):
    NONE = "none"
    PAUSE_ADMISSION = "pause_admission"
    EVICT_LATEST = "evict_latest"
    KILL_HUNG_WORKER = "kill_hung_worker"


@dataclass
class HostStats:
    pressure_ratio: float  # used / totalBudgetBytes, host-wide
    swap_used_mb: float


@dataclass
class WorkerHeartbeat:
    worker_id: str
    last_heartbeat_at: float
    loaded_at: float


def evaluate(
    *,
    stats: HostStats,
    settings: WatchdogSettings,
    workers: list[WorkerHeartbeat],
    now: float,
    swap_baseline_mb: float = 0.0,
) -> list[tuple[WatchdogAction, str | None]]:
    """Returns a list of (action, worker_id) pairs to execute.

    ★ design doc §10.2 layer 3 says "スワップ増分が swapAbortMB 超" — the
    *increase* in swap since a baseline, not the machine's absolute swap
    usage. A dev machine can easily be sitting on tens of GB of swap from
    unrelated apps; comparing against that absolute value made the watchdog
    evict a freshly-admitted worker within its first tick on such a machine.
    `swap_baseline_mb` should be the swap usage recorded when the Coordinator
    started (or last reset), so only swap growth caused by admissions counts.
    """
    actions: list[tuple[WatchdogAction, str | None]] = []

    for w in workers:
        if now - w.last_heartbeat_at > settings.heartbeatTimeoutSec:
            actions.append((WatchdogAction.KILL_HUNG_WORKER, w.worker_id))

    swap_delta_mb = max(0.0, stats.swap_used_mb - swap_baseline_mb)
    if swap_delta_mb > settings.swapAbortMB or stats.pressure_ratio > settings.hardPressureRatio:
        latest = max(workers, key=lambda w: w.loaded_at, default=None)
        if latest is not None:
            actions.append((WatchdogAction.EVICT_LATEST, latest.worker_id))
        return actions

    if stats.pressure_ratio > settings.softPressureRatio:
        actions.append((WatchdogAction.PAUSE_ADMISSION, None))

    return actions


def read_host_stats(total_budget_bytes: int) -> HostStats:
    """Best-effort host memory pressure via `vm_stat` (macOS)."""
    try:
        out = subprocess.check_output(["vm_stat"], text=True, timeout=2.0)
    except Exception:
        return HostStats(pressure_ratio=0.0, swap_used_mb=0.0)

    page_size = 16384
    stats: dict[str, int] = {}
    for line in out.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        value = value.strip().rstrip(".")
        if value.isdigit():
            stats[key.strip()] = int(value)

    used_pages = (
        stats.get("Pages active", 0)
        + stats.get("Pages wired down", 0)
        + stats.get("Pages occupied by compressor", 0)
    )
    used_bytes = used_pages * page_size
    ratio = used_bytes / total_budget_bytes if total_budget_bytes else 0.0

    try:
        sw = subprocess.check_output(["sysctl", "-n", "vm.swapusage"], text=True, timeout=2.0)
        # e.g. "total = 1024.00M  used = 12.50M  free = 1011.50M  (encrypted)"
        used_part = [p for p in sw.split() if p.endswith("M")][1]
        swap_used_mb = float(used_part.rstrip("M"))
    except Exception:
        swap_used_mb = 0.0

    return HostStats(pressure_ratio=ratio, swap_used_mb=swap_used_mb)


class WatchdogLoop:
    """Async loop wiring `evaluate()` to real host stats and worker supervision."""

    def __init__(self, settings: WatchdogSettings, total_budget_bytes: int, supervisor, admission_control):
        self.settings = settings
        self.total_budget_bytes = total_budget_bytes
        self.supervisor = supervisor  # object with .heartbeats(), .evict(id), .kill(id)
        # ★ Distinct from `supervisor`: object with .pause_admission()/.resume_admission()
        # (moviebar.state.CoordinatorState). These used to be a no-op stub on
        # WorkerSupervisor that nothing ever read — soft memory pressure silently
        # did nothing. `admission_paused` is now actually consulted by
        # jobs.scheduler.Scheduler before admitting a new job.
        self.admission_control = admission_control
        self._stop = asyncio.Event()
        self._swap_baseline_mb = read_host_stats(total_budget_bytes).swap_used_mb

    async def tick(self, *, stats: HostStats | None = None, now: float | None = None) -> list[tuple[WatchdogAction, str | None]]:
        """One evaluate-and-act cycle, extracted from `run()` so it's callable
        directly in tests without spinning the infinite loop."""
        if stats is None:
            stats = read_host_stats(self.total_budget_bytes)
        workers = self.supervisor.heartbeats()
        actions = evaluate(
            stats=stats, settings=self.settings, workers=workers, now=now if now is not None else time.time(),
            swap_baseline_mb=self._swap_baseline_mb,
        )
        paused_this_tick = False
        for action, worker_id in actions:
            if action == WatchdogAction.EVICT_LATEST:
                await self.supervisor.evict(worker_id)
            elif action == WatchdogAction.KILL_HUNG_WORKER:
                await self.supervisor.kill(worker_id)
            elif action == WatchdogAction.PAUSE_ADMISSION:
                self.admission_control.pause_admission()
                paused_this_tick = True
        # Pressure back to normal -> let new jobs be admitted again. Hard-pressure
        # evictions leave admission paused for one extra tick on purpose (give the
        # freed memory a moment to actually register before re-admitting).
        if not paused_this_tick and stats.pressure_ratio <= self.settings.softPressureRatio:
            self.admission_control.resume_admission()
        return actions

    async def run(self) -> None:
        while not self._stop.is_set():
            await self.tick()
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=2.0)
            except TimeoutError:
                pass

    def stop(self) -> None:
        self._stop.set()
