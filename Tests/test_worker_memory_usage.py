"""moviebar.workers.supervisor.worker_memory_usage() — the conversion that
feeds real per-worker memory stats (from the "stats" RPC / heartbeat_loop)
into the admission ledger. Previously every call site hardcoded
resident_bytes=0/running_peak_estimate=0, so the admission ledger never saw
real usage at all.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Coordinator"))

from moviebar.memory.admission import WorkerState  # noqa: E402
from moviebar.workers.supervisor import WorkerProcess, worker_memory_usage  # noqa: E402


def make_worker(**overrides) -> WorkerProcess:
    defaults = dict(
        worker_id="wan-ti2v-5b", model_id="hf_repo:abcd", runtime_id="mlx-video", slot_id="slot-a",
        tier=1, venv_python=Path("/venv/bin/python"), socket_path=Path("/tmp/w.sock"),
        manifest_path=Path("/tmp/manifest.json"), log_dir=Path("/tmp/logs"),
    )
    defaults.update(overrides)
    return WorkerProcess(**defaults)


def test_loaded_worker_reports_real_resident_bytes():
    w = make_worker(state="loaded", resident_bytes=14_000_000_000, peak_bytes=15_000_000_000)
    usage = worker_memory_usage(w)
    assert usage.state == WorkerState.LOADED
    assert usage.resident_bytes == 14_000_000_000
    # tier<=1 counts resident_bytes even when idle (not running).
    assert usage.counted_bytes == 14_000_000_000


def test_running_worker_counts_peak_for_high_tier():
    w = make_worker(tier=3, state="running", resident_bytes=0, peak_bytes=9_000_000_000)
    usage = worker_memory_usage(w)
    assert usage.state == WorkerState.RUNNING
    # tier>1: only a *running* job's peak counts (design doc §9.3.6).
    assert usage.counted_bytes == 9_000_000_000


def test_idle_high_tier_worker_counts_nothing():
    w = make_worker(tier=3, state="loaded", resident_bytes=0, peak_bytes=9_000_000_000)
    usage = worker_memory_usage(w)
    assert usage.counted_bytes == 0


def test_starting_worker_has_no_stats_yet():
    w = make_worker(state="starting")
    usage = worker_memory_usage(w)
    assert usage.resident_bytes == 0
    assert usage.counted_bytes == 0
