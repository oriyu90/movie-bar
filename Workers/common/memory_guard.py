"""Applies MLX memory limits inside a worker process (design doc §10.2 layer 1, §3.5).

★ Confirmed empirically in Phase 0: `mx.set_memory_limit()` only raises once real
RAM+swap is exhausted — on a machine with abundant free RAM it will NOT throw just
because the configured limit was exceeded. Treat it strictly as a last-resort
backstop; the Coordinator's admission control (moviebar/memory/admission.py) is the
actual enforcement point for R7-R11.
"""

from __future__ import annotations


def apply_memory_limits(*, max_bytes: int, cache_bytes: int, wired_bytes: int = 0) -> None:
    import mlx.core as mx

    mx.set_memory_limit(max_bytes)
    mx.set_cache_limit(cache_bytes)
    if wired_bytes > 0:
        mx.set_wired_limit(wired_bytes)  # macOS 15+ only; no-op/raises otherwise — caller should catch


def current_stats() -> dict[str, int]:
    import mlx.core as mx

    return {
        "active": mx.get_active_memory(),
        "peak": mx.get_peak_memory(),
        "cache": mx.get_cache_memory(),
    }


def clear_after_job() -> None:
    import mlx.core as mx

    mx.clear_cache()
    mx.reset_peak_memory()
