"""Tier 0 -> 1 -> 2 -> 3 automatic degradation ladder (design doc §9.3.1).

Called once per slot activation (probe) and once per worker startup (load).
Upgrades only happen on re-probe — a running worker never changes tier mid-job.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from adapters.base import AdapterBase
from adapters.cli_generic import CliGenericAdapter
from adapters.resident_call import ResidentCallAdapter


def build_adapter(
    manifest: dict[str, Any],
    *,
    venv_python: Path,
    log_dir: Path,
    max_active_bytes: int,
) -> AdapterBase:
    """Constructs the adapter for the tier declared as `kind` in the manifest.

    kind == "native"        -> Tier 0 (not implemented in v1.0; falls back to cli
                                per design doc §9.3.3, "v1.1 送り可")
    kind == "resident_call"  -> Tier 1/2, decided at load() time by whether all
                                patch_targets resolve (see ResidentCallAdapter)
    kind == "cli"            -> Tier 3, always succeeds
    """
    adapter_spec = manifest["adapter"]
    kind = adapter_spec["kind"]

    if kind == "native":
        # Tier 0 adapters (Workers/adapters/mlx_video_wan.py etc.) are v1.1 scope
        # per design doc §9.3.3/§25-1. Degrade to the declared fallback.
        fallback = adapter_spec.get("fallback", ["cli"])
        if "resident_call" in fallback:
            return ResidentCallAdapter(adapter_spec, max_active_bytes=max_active_bytes)
        return CliGenericAdapter(adapter_spec, venv_python=venv_python, log_dir=log_dir)

    if kind == "resident_call":
        return ResidentCallAdapter(adapter_spec, max_active_bytes=max_active_bytes)

    if kind == "cli":
        return CliGenericAdapter(adapter_spec, venv_python=venv_python, log_dir=log_dir)

    raise ValueError(f"unknown adapter kind: {kind}")


def probe_tier(adapter: AdapterBase) -> int:
    """After load(), read back the tier the adapter actually achieved."""
    return getattr(adapter, "tier", 3)
