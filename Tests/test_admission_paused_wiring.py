"""Regression tests: soft memory pressure must actually pause new admissions,
and resume once pressure drops (design doc §10.2 layer 3, §23.4).

Previously `WatchdogLoop` called a no-op `WorkerSupervisor.pause_admission()`
stub that nothing else ever read, and `Scheduler._tick()` never consulted any
pause flag at all — soft pressure silently did nothing.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Coordinator"))

from moviebar.memory.watchdog import HostStats, WatchdogAction, WatchdogLoop  # noqa: E402
from moviebar.settings import WatchdogSettings  # noqa: E402


class FakeSupervisor:
    def __init__(self):
        self.evicted: list[str] = []
        self.killed: list[str] = []

    def heartbeats(self):
        return []

    async def evict(self, worker_id):
        self.evicted.append(worker_id)

    async def kill(self, worker_id):
        self.killed.append(worker_id)


class FakeAdmissionControl:
    def __init__(self):
        self.admission_paused = False
        self.pause_calls = 0
        self.resume_calls = 0

    def pause_admission(self):
        self.admission_paused = True
        self.pause_calls += 1

    def resume_admission(self):
        self.admission_paused = False
        self.resume_calls += 1


def settings(**overrides) -> WatchdogSettings:
    s = WatchdogSettings(softPressureRatio=0.85, hardPressureRatio=0.95, swapAbortMB=2048, heartbeatTimeoutSec=5)
    for k, v in overrides.items():
        setattr(s, k, v)
    return s


def test_soft_pressure_pauses_admission_control():
    supervisor = FakeSupervisor()
    control = FakeAdmissionControl()
    loop = WatchdogLoop(settings(), 45 * 1024**3, supervisor, control)

    actions = asyncio.run(loop.tick(stats=HostStats(pressure_ratio=0.9, swap_used_mb=0.0), now=100.0))

    assert (WatchdogAction.PAUSE_ADMISSION, None) in actions
    assert control.admission_paused is True
    assert control.pause_calls == 1


def test_pressure_returning_to_normal_resumes_admission():
    supervisor = FakeSupervisor()
    control = FakeAdmissionControl()
    control.pause_admission()  # simulate a prior soft-pressure tick
    loop = WatchdogLoop(settings(), 45 * 1024**3, supervisor, control)

    asyncio.run(loop.tick(stats=HostStats(pressure_ratio=0.3, swap_used_mb=0.0), now=100.0))

    assert control.admission_paused is False
    assert control.resume_calls == 1


def test_healthy_tick_does_not_toggle_an_already_resumed_control():
    supervisor = FakeSupervisor()
    control = FakeAdmissionControl()
    loop = WatchdogLoop(settings(), 45 * 1024**3, supervisor, control)

    asyncio.run(loop.tick(stats=HostStats(pressure_ratio=0.3, swap_used_mb=0.0), now=100.0))

    # resume_admission() is still called each healthy tick (idempotent no-op
    # when already resumed) -- what matters is the end state, not call count.
    assert control.admission_paused is False
