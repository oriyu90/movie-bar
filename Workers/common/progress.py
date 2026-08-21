"""Progress event helpers shared by all adapters (design doc §9.1 event schema)."""

from __future__ import annotations

import time
from typing import Any


def progress_event(
    request_id: str,
    *,
    phase: str,
    current: int,
    total: int,
    memory: dict[str, int],
    eta_sec: float | None = None,
) -> dict[str, Any]:
    if eta_sec is None and current > 0 and hasattr(progress_event, "_started_at"):
        pass  # ETA is computed by the caller, which tracks per-request start times.
    return {
        "event": "progress",
        "request_id": request_id,
        "phase": phase,
        "current": current,
        "total": total,
        "eta_sec": eta_sec,
        "memory": memory,
    }


class EtaTracker:
    def __init__(self):
        self._started_at: dict[str, float] = {}

    def start(self, request_id: str) -> None:
        self._started_at[request_id] = time.monotonic()

    def eta_sec(self, request_id: str, current: int, total: int) -> float | None:
        started = self._started_at.get(request_id)
        if started is None or current <= 0 or total <= 0:
            return None
        elapsed = time.monotonic() - started
        rate = elapsed / current
        return max(0.0, rate * (total - current))

    def finish(self, request_id: str) -> None:
        self._started_at.pop(request_id, None)
