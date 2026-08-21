"""Table-driven tests for moviebar.memory.admission.admit() (design doc §23.4, §24 MUST).

This is the acceptance-criteria core of the whole project (R7-R11) — every
branch of the admission function must be exercised deterministically, with no
real worker or model involved.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Coordinator"))

from moviebar.memory.admission import (  # noqa: E402
    AdmissionDecision,
    WorkerMemoryUsage,
    WorkerState,
    admit,
    per_model_cache_limit,
    per_model_max,
    per_model_wired_limit,
)
from moviebar.settings import MemorySettings, MultiLoadSettings, PerModelMemory  # noqa: E402

GIB = 1024**3


def base_memory(**overrides) -> MemorySettings:
    m = MemorySettings(
        totalBudgetBytes=45 * GIB,
        defaultPerModelMaxBytes=24 * GIB,
        defaultSessionCacheBytes=4 * GIB,
        multiLoad=MultiLoadSettings(enabled=False, budgetBytes=40 * GIB, maxModels=2),
    )
    for k, v in overrides.items():
        setattr(m, k, v)
    return m


def worker(model_id="m1", tier=1, state=WorkerState.LOADED, resident=0, running_peak=0) -> WorkerMemoryUsage:
    return WorkerMemoryUsage(
        worker_id=f"w-{model_id}", model_id=model_id, tier=tier, state=state,
        resident_bytes=resident, running_peak_estimate=running_peak,
    )


# -- R8: model exceeds its own configured limit -----------------------------

def test_reject_when_estimate_exceeds_default_model_limit():
    mem = base_memory(defaultPerModelMaxBytes=10 * GIB)
    result = admit(model_id="m1", estimated_bytes=20 * GIB, memory=mem, loaded_workers=[], host_pressure_ratio=0.0)
    assert result.decision == AdmissionDecision.REJECT
    assert result.reason == "MB_EXCEEDS_MODEL_LIMIT"


def test_per_model_override_takes_priority_over_default():
    mem = base_memory(defaultPerModelMaxBytes=10 * GIB)
    mem.perModel["m1"] = PerModelMemory(maxBytes=30 * GIB)
    assert per_model_max("m1", mem) == 30 * GIB
    assert per_model_max("m2", mem) == 10 * GIB

    result = admit(model_id="m1", estimated_bytes=20 * GIB, memory=mem, loaded_workers=[], host_pressure_ratio=0.0)
    assert result.decision == AdmissionDecision.ALLOW


def test_per_model_cache_and_wired_overrides():
    mem = base_memory(defaultSessionCacheBytes=4 * GIB, defaultWiredBytes=0)
    mem.perModel["m1"] = PerModelMemory(sessionCacheBytes=1 * GIB, wiredBytes=8 * GIB)
    assert per_model_cache_limit("m1", mem) == 1 * GIB
    assert per_model_cache_limit("m2", mem) == 4 * GIB
    assert per_model_wired_limit("m1", mem) == 8 * GIB
    assert per_model_wired_limit("m2", mem) == 0


# -- first load: allowed if within total budget ------------------------------

def test_first_load_allowed_within_total_budget():
    mem = base_memory()
    result = admit(model_id="m1", estimated_bytes=20 * GIB, memory=mem, loaded_workers=[], host_pressure_ratio=0.0)
    assert result.decision == AdmissionDecision.ALLOW


def test_first_load_rejected_when_exceeding_total_budget_but_under_model_limit():
    mem = base_memory(totalBudgetBytes=10 * GIB, defaultPerModelMaxBytes=24 * GIB)
    result = admit(model_id="m1", estimated_bytes=15 * GIB, memory=mem, loaded_workers=[], host_pressure_ratio=0.0)
    assert result.decision == AdmissionDecision.REJECT


# -- R10: single-load policy queues (never fails) a 2nd load ----------------

def test_second_load_queued_when_multiload_disabled():
    mem = base_memory()
    mem.multiLoad.enabled = False
    loaded = [worker("m1", resident=10 * GIB)]
    result = admit(model_id="m2", estimated_bytes=5 * GIB, memory=mem, loaded_workers=loaded, host_pressure_ratio=0.0)
    assert result.decision == AdmissionDecision.QUEUE
    assert result.reason == "REASON_SINGLE_LOAD_POLICY"


# -- R11: multi-load enabled, budget exceeded -> QUEUE (not reject) ---------

def test_multiload_budget_exceeded_queues_not_rejects():
    mem = base_memory()
    mem.multiLoad = MultiLoadSettings(enabled=True, budgetBytes=40 * GIB, maxModels=2)
    loaded = [worker("m1", tier=1, resident=28 * GIB)]
    result = admit(model_id="m2", estimated_bytes=15 * GIB, memory=mem, loaded_workers=loaded, host_pressure_ratio=0.0)
    assert result.decision == AdmissionDecision.QUEUE
    assert result.reason == "MB_QUEUED_MULTILOAD_BUDGET"


def test_multiload_allows_when_within_budget():
    mem = base_memory()
    mem.multiLoad = MultiLoadSettings(enabled=True, budgetBytes=40 * GIB, maxModels=2)
    loaded = [worker("m1", tier=1, resident=20 * GIB)]
    result = admit(model_id="m2", estimated_bytes=15 * GIB, memory=mem, loaded_workers=loaded, host_pressure_ratio=0.0)
    assert result.decision == AdmissionDecision.ALLOW


def test_multiload_queues_when_max_models_reached():
    mem = base_memory()
    mem.multiLoad = MultiLoadSettings(enabled=True, budgetBytes=100 * GIB, maxModels=2)
    loaded = [worker("m1", resident=1 * GIB), worker("m2", resident=1 * GIB)]
    result = admit(model_id="m3", estimated_bytes=1 * GIB, memory=mem, loaded_workers=loaded, host_pressure_ratio=0.0)
    assert result.decision == AdmissionDecision.QUEUE
    assert result.reason == "REASON_MAX_MODELS"


def test_multiload_queues_under_host_pressure():
    mem = base_memory()
    mem.multiLoad = MultiLoadSettings(enabled=True, budgetBytes=100 * GIB, maxModels=4)
    mem.watchdog.softPressureRatio = 0.85
    loaded = [worker("m1", resident=1 * GIB)]
    result = admit(model_id="m2", estimated_bytes=1 * GIB, memory=mem, loaded_workers=loaded, host_pressure_ratio=0.9)
    assert result.decision == AdmissionDecision.QUEUE
    assert result.reason == "REASON_PRESSURE"


# -- §9.3.6: tier 0/1 counted by resident_bytes, tier 2/3 by running peak ---

def test_tier_2_3_counted_by_running_peak_not_resident():
    mem = base_memory()
    mem.multiLoad = MultiLoadSettings(enabled=True, budgetBytes=40 * GIB, maxModels=3)
    # Tier 3 worker sitting LOADED (not running) contributes 0 regardless of any
    # resident_bytes value someone mistakenly set, since tier>=2 never counts resident.
    loaded = [worker("m1", tier=3, state=WorkerState.LOADED, resident=999 * GIB, running_peak=0)]
    result = admit(model_id="m2", estimated_bytes=5 * GIB, memory=mem, loaded_workers=loaded, host_pressure_ratio=0.0)
    assert result.decision == AdmissionDecision.ALLOW

    # Same tier-3 worker actively RUNNING does count, via running_peak_estimate.
    loaded_running = [worker("m1", tier=3, state=WorkerState.RUNNING, resident=0, running_peak=38 * GIB)]
    result2 = admit(model_id="m2", estimated_bytes=5 * GIB, memory=mem, loaded_workers=loaded_running, host_pressure_ratio=0.0)
    assert result2.decision == AdmissionDecision.QUEUE
    assert result2.reason == "MB_QUEUED_MULTILOAD_BUDGET"


def test_tier_1_counted_by_resident_even_when_idle():
    mem = base_memory()
    mem.multiLoad = MultiLoadSettings(enabled=True, budgetBytes=40 * GIB, maxModels=3)
    loaded = [worker("m1", tier=1, state=WorkerState.LOADED, resident=38 * GIB)]
    result = admit(model_id="m2", estimated_bytes=5 * GIB, memory=mem, loaded_workers=loaded, host_pressure_ratio=0.0)
    assert result.decision == AdmissionDecision.QUEUE
    assert result.reason == "MB_QUEUED_MULTILOAD_BUDGET"


@pytest.mark.parametrize(
    ("multiload_enabled", "n_loaded", "expected_decision"),
    [
        (False, 0, AdmissionDecision.ALLOW),
        (False, 1, AdmissionDecision.QUEUE),
        (True, 0, AdmissionDecision.ALLOW),
    ],
)
def test_matrix_multiload_policy(multiload_enabled, n_loaded, expected_decision):
    mem = base_memory()
    mem.multiLoad.enabled = multiload_enabled
    mem.multiLoad.budgetBytes = 100 * GIB
    loaded = [worker(f"other{i}", resident=1 * GIB) for i in range(n_loaded)]
    result = admit(model_id="target", estimated_bytes=1 * GIB, memory=mem, loaded_workers=loaded, host_pressure_ratio=0.0)
    assert result.decision == expected_decision
