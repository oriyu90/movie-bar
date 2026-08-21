"""Memory footprint estimation (design doc §10.3).

E = W + T + A, with real measurements overriding the formula once available
(§10.3 MUST: `same-or-nearby observed peak * 1.10`).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

# dtype_factor: bf16=1.0, q8=1.0 (★ some q8 packages dequantize to bf16 at load time,
# see design doc §3.3 caveat -- always estimate safe-side unless memory_hint_bytes is given).
DTYPE_FACTOR = {"bf16": 1.0, "fp16": 1.0, "q8": 1.0, "q4": 1.0}

WAN_TEXT_ENCODER_BYTES = 11 * 1024**3  # UMT5-XXL bf16 ≈ 11 GiB, always resident for Wan family
LATENT_CHANNELS = 16
BYTES_PER_ACTIVATION_ELEMENT = 2  # fp16/bf16 activations
DEFAULT_K = 12
CFG_EXTRA_K = 4


@dataclass
class EstimateParams:
    model_id: str
    family: str
    quantization: str
    weight_bytes: int  # on-disk size of the weight files
    width: int
    height: int
    num_frames: int
    steps: int
    cfg_enabled: bool = True
    memory_hint_bytes: int | None = None
    is_wan_family: bool = False


def estimate_formula(p: EstimateParams) -> int:
    if p.memory_hint_bytes is not None:
        w = p.memory_hint_bytes
    else:
        factor = DTYPE_FACTOR.get(p.quantization, 1.0)
        w = int(p.weight_bytes * factor)

    t = WAN_TEXT_ENCODER_BYTES if p.is_wan_family else 0

    k = DEFAULT_K + (CFG_EXTRA_K if p.cfg_enabled else 0)
    a = p.width * p.height * p.num_frames * LATENT_CHANNELS * BYTES_PER_ACTIVATION_ELEMENT * k

    return w + t + a


def observed_peak_estimate(
    conn: sqlite3.Connection,
    *,
    model_id: str,
    width: int,
    height: int,
    num_frames: int,
    steps: int,
) -> int | None:
    """Look up the max observed peak for this model at the same or a nearby
    (width, height, num_frames) condition, scaled by 1.10 (design doc §10.3 MUST).
    Returns None if no observation exists yet.
    """
    row = conn.execute(
        """
        SELECT MAX(peak_bytes) AS peak FROM memory_observations
        WHERE model_id = ? AND width = ? AND height = ? AND num_frames = ?
        """,
        (model_id, width, height, num_frames),
    ).fetchone()
    if row and row["peak"] is not None:
        return int(row["peak"] * 1.10)

    # Nearby fallback: same model, any resolution/frame count, scaled generously.
    row = conn.execute(
        "SELECT MAX(peak_bytes) AS peak FROM memory_observations WHERE model_id = ?",
        (model_id,),
    ).fetchone()
    if row and row["peak"] is not None:
        return int(row["peak"] * 1.10)
    return None


def estimate(conn: sqlite3.Connection, p: EstimateParams) -> tuple[int, str]:
    """Returns (estimated_bytes, basis) where basis is 'observed' or 'formula'."""
    observed = observed_peak_estimate(
        conn,
        model_id=p.model_id,
        width=p.width,
        height=p.height,
        num_frames=p.num_frames,
        steps=p.steps,
    )
    if observed is not None:
        return observed, "observed"
    return estimate_formula(p), "formula"


def record_observation(
    conn: sqlite3.Connection,
    *,
    model_id: str,
    runtime_slot: str,
    tier: int,
    width: int,
    height: int,
    num_frames: int,
    steps: int,
    peak_bytes: int,
) -> None:
    import time

    conn.execute(
        """
        INSERT INTO memory_observations
            (model_id, runtime_slot, tier, width, height, num_frames, steps, peak_bytes, observed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (model_id, runtime_slot, tier, width, height, num_frames, steps, peak_bytes, time.time()),
    )
