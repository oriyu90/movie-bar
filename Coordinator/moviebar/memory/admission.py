"""Admission control — layer 2 of the 3-layer memory defense (design doc §10.2).

This is the primary enforcement point for R7-R11: it decides Allow / Queue / Reject
*before* a worker is asked to load anything. Layer 1 (mx.set_memory_limit inside the
worker) is a backstop that only fires once real RAM+swap is exhausted (confirmed by
Phase 0 measurement — it is NOT a strict per-process ceiling on a machine with ample
free RAM), so admission here must not assume the worker will reject on its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Literal

from moviebar.settings import MemorySettings


class WorkerState(str, Enum):
    LOADED = "loaded"
    RUNNING = "running"


@dataclass
class WorkerMemoryUsage:
    """A currently loaded/running worker's contribution to the memory ledger."""

    worker_id: str
    model_id: str
    tier: int  # 0/1 = resident weights count; 2/3 = only running-job peak counts (§9.3.6)
    state: WorkerState
    resident_bytes: int = 0
    running_peak_estimate: int = 0

    @property
    def counted_bytes(self) -> int:
        if self.tier <= 1:
            return self.resident_bytes
        return self.running_peak_estimate if self.state == WorkerState.RUNNING else 0


class AdmissionDecision(str, Enum):
    ALLOW = "allow"
    QUEUE = "queue"
    REJECT = "reject"


@dataclass
class AdmissionResult:
    decision: AdmissionDecision
    reason: str | None = None
    estimated_bytes: int = 0

    @property
    def allowed(self) -> bool:
        return self.decision == AdmissionDecision.ALLOW


def per_model_max(model_id: str, memory: MemorySettings) -> int:
    override = memory.perModel.get(model_id)
    if override is not None and override.maxBytes is not None:
        return override.maxBytes
    return memory.defaultPerModelMaxBytes


def per_model_cache_limit(model_id: str, memory: MemorySettings) -> int:
    override = memory.perModel.get(model_id)
    if override is not None and override.sessionCacheBytes is not None:
        return override.sessionCacheBytes
    return memory.defaultSessionCacheBytes


def per_model_wired_limit(model_id: str, memory: MemorySettings) -> int:
    override = memory.perModel.get(model_id)
    if override is not None and override.wiredBytes is not None:
        return override.wiredBytes
    return memory.defaultWiredBytes


def admit(
    *,
    model_id: str,
    estimated_bytes: int,
    memory: MemorySettings,
    loaded_workers: list[WorkerMemoryUsage],
    host_pressure_ratio: float,
) -> AdmissionResult:
    """Pure decision function — deterministic and testable without a real worker.

    `loaded_workers` should include every worker in LOADED or RUNNING state,
    including the one about to be admitted's siblings but NOT itself.
    """
    e = estimated_bytes
    model_limit = per_model_max(model_id, memory)

    if e > model_limit:
        return AdmissionResult(AdmissionDecision.REJECT, "MB_EXCEEDS_MODEL_LIMIT", e)

    used = sum(w.counted_bytes for w in loaded_workers)
    n_loaded = len(loaded_workers)

    if n_loaded == 0:
        if e <= memory.totalBudgetBytes:
            return AdmissionResult(AdmissionDecision.ALLOW, None, e)
        # ★ was "MB_EXCEEDS_MODEL_LIMIT" — that condition (e > model_limit) was
        # already checked and returned above; this is a distinct failure
        # (fits under the per-model cap but not under the *total* budget even
        # with nothing else loaded) and needs its own code so the hint text
        # a client shows isn't describing the wrong constraint.
        return AdmissionResult(AdmissionDecision.REJECT, "MB_EXCEEDS_TOTAL_BUDGET", e)

    if not memory.multiLoad.enabled:
        return AdmissionResult(AdmissionDecision.QUEUE, "REASON_SINGLE_LOAD_POLICY", e)

    if n_loaded >= memory.multiLoad.maxModels:
        return AdmissionResult(AdmissionDecision.QUEUE, "REASON_MAX_MODELS", e)

    if used + e > memory.multiLoad.budgetBytes:
        return AdmissionResult(AdmissionDecision.QUEUE, "MB_QUEUED_MULTILOAD_BUDGET", e)

    if host_pressure_ratio > memory.watchdog.softPressureRatio:
        return AdmissionResult(AdmissionDecision.QUEUE, "REASON_PRESSURE", e)

    return AdmissionResult(AdmissionDecision.ALLOW, None, e)
