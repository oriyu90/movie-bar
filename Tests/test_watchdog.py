"""Watchdog decision logic tests (design doc §10.2 layer 3).

Covers the swap-delta bug found during E2E wiring (2026-08-21, movie-bar.md):
`evaluate()` must compare swap *growth* against a baseline, not the machine's
absolute swap usage — a dev machine can already be sitting on tens of GB of
swap from unrelated processes.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Coordinator"))

from moviebar.memory.watchdog import (  # noqa: E402
    HostStats,
    WatchdogAction,
    WorkerHeartbeat,
    evaluate,
)
from moviebar.settings import WatchdogSettings  # noqa: E402


def settings(**overrides) -> WatchdogSettings:
    s = WatchdogSettings(softPressureRatio=0.85, hardPressureRatio=0.95, swapAbortMB=2048, heartbeatTimeoutSec=5)
    for k, v in overrides.items():
        setattr(s, k, v)
    return s


def worker(worker_id="w1", loaded_at=0.0, last_heartbeat_at=100.0) -> WorkerHeartbeat:
    return WorkerHeartbeat(worker_id=worker_id, last_heartbeat_at=last_heartbeat_at, loaded_at=loaded_at)


def test_high_absolute_swap_does_not_evict_when_delta_is_small():
    """★ Regression test for the E2E bug: 38GB of pre-existing swap from other
    processes must NOT trigger eviction if it hasn't grown since baseline."""
    stats = HostStats(pressure_ratio=0.5, swap_used_mb=38000.0)
    actions = evaluate(
        stats=stats, settings=settings(), workers=[worker(last_heartbeat_at=100.0)],
        now=100.0, swap_baseline_mb=38000.0,
    )
    assert actions == []


def test_swap_growth_beyond_threshold_evicts_latest():
    stats = HostStats(pressure_ratio=0.5, swap_used_mb=40500.0)
    actions = evaluate(
        stats=stats, settings=settings(swapAbortMB=2048), workers=[worker(loaded_at=5.0, last_heartbeat_at=100.0)],
        now=100.0, swap_baseline_mb=38000.0,
    )
    assert (WatchdogAction.EVICT_LATEST, "w1") in actions


def test_hard_pressure_ratio_evicts_latest_loaded_worker():
    stats = HostStats(pressure_ratio=0.96, swap_used_mb=0.0)
    workers = [worker("older", loaded_at=1.0, last_heartbeat_at=100.0), worker("newer", loaded_at=5.0, last_heartbeat_at=100.0)]
    actions = evaluate(stats=stats, settings=settings(), workers=workers, now=100.0)
    assert (WatchdogAction.EVICT_LATEST, "newer") in actions


def test_soft_pressure_only_pauses_admission():
    stats = HostStats(pressure_ratio=0.9, swap_used_mb=0.0)
    actions = evaluate(stats=stats, settings=settings(), workers=[], now=100.0)
    assert actions == [(WatchdogAction.PAUSE_ADMISSION, None)]


def test_stale_heartbeat_flags_hung_worker():
    stats = HostStats(pressure_ratio=0.1, swap_used_mb=0.0)
    actions = evaluate(
        stats=stats, settings=settings(heartbeatTimeoutSec=5), workers=[worker(last_heartbeat_at=10.0)], now=20.0,
    )
    assert (WatchdogAction.KILL_HUNG_WORKER, "w1") in actions


def test_healthy_state_produces_no_actions():
    stats = HostStats(pressure_ratio=0.3, swap_used_mb=100.0)
    actions = evaluate(
        stats=stats, settings=settings(), workers=[worker(last_heartbeat_at=100.0)], now=100.5, swap_baseline_mb=100.0,
    )
    assert actions == []
