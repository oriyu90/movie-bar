"""Automatic runtime selection for a model load (design doc §8.6)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class SlotCandidate:
    runtime_id: str
    slot_id: str
    family_id: str
    is_active_slot: bool
    detect_specificity: int  # number of matched detect conditions
    probe_tier: int | None
    probe_ok: bool
    supports_mode: bool
    supports_quantization: bool
    success_count: int = 0
    total_count: int = 0
    failed_in_last_24h: bool = False
    slot_created_at: float = 0.0


TIER_SCORE = {0: 60, 1: 50, 2: 20, 3: 0}


@dataclass
class ScoredCandidate:
    candidate: SlotCandidate
    score: float
    breakdown: dict[str, float] = field(default_factory=dict)


def score_candidate(c: SlotCandidate) -> ScoredCandidate:
    breakdown: dict[str, float] = {}
    breakdown["detect_specificity"] = c.detect_specificity * 100
    breakdown["tier"] = TIER_SCORE.get(c.probe_tier, 0) if c.probe_tier is not None else 0
    success_rate = (c.success_count / c.total_count) if c.total_count > 0 else 0.0
    breakdown["success_history"] = success_rate * 20
    breakdown["recent_failure_penalty"] = -40 if c.failed_in_last_24h else 0
    breakdown["active_slot_bonus"] = 10 if c.is_active_slot else 0
    total = sum(breakdown.values())
    return ScoredCandidate(candidate=c, score=total, breakdown=breakdown)


def select_runtime(
    candidates: list[SlotCandidate],
    *,
    required_mode: str,
    required_quantization: str | None,
    pinned_runtime_id: str | None = None,
) -> ScoredCandidate | None:
    """Returns the best candidate, or None if nothing is viable (-> MB_NO_COMPATIBLE_RUNTIME)."""
    if pinned_runtime_id is not None:
        pinned = [c for c in candidates if c.runtime_id == pinned_runtime_id]
        if pinned:
            candidates = pinned

    viable = [
        c for c in candidates
        if c.supports_mode
        and c.supports_quantization
        and c.probe_ok
    ]
    if not viable:
        return None

    scored = [score_candidate(c) for c in viable]
    scored.sort(key=lambda s: (-s.score, -s.candidate.slot_created_at))
    return scored[0]
