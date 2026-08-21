"""PyTorch -> MLX conversion job (design doc §8.5).

Confirmed in Phase 0 (2026-08-21, movie-bar.md): converting Wan2.2-TI2V-5B to
4-bit via `mlx_video.models.wan_2.convert` takes ~1 minute and produces a 16GB
directory — much faster than the design doc's "tens of minutes" estimate, but
still run as an async subprocess with progress streaming since larger models
(e.g. 14B) will take longer.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ConversionResult:
    output_dir: Path
    elapsed_sec: float
    returncode: int
    stdout_tail: str


def convert_wan(
    *,
    venv_python: Path,
    checkpoint_dir: Path,
    output_dir: Path,
    model_version: str = "auto",
    quantize: bool = True,
    bits: int = 4,
    group_size: int = 64,
    on_progress=None,
) -> ConversionResult:
    argv = [
        str(venv_python), "-m", "mlx_video.models.wan_2.convert",
        "--checkpoint-dir", str(checkpoint_dir),
        "--output-dir", str(output_dir),
        "--model-version", model_version,
    ]
    if quantize:
        argv += ["--quantize", "--bits", str(bits), "--group-size", str(group_size)]

    started = time.monotonic()
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines: list[str] = []
    assert proc.stdout is not None
    for line in proc.stdout:
        lines.append(line.rstrip())
        if on_progress is not None:
            on_progress(line.rstrip())
    returncode = proc.wait()
    elapsed = time.monotonic() - started

    return ConversionResult(
        output_dir=output_dir,
        elapsed_sec=elapsed,
        returncode=returncode,
        stdout_tail="\n".join(lines[-40:]),
    )


def estimate_conversion_disk_and_time(checkpoint_size_bytes: int, *, bits: int = 4) -> dict[str, float]:
    """Rough pre-flight estimate for the GUI's "expected disk / time" display (§8.5 MUST).

    Calibrated against the Phase 0 Wan2.2-TI2V-5B measurement: 34.2GB source -> 16GB
    output in ~60s on an M-series Mac with the model already in the OS page cache.
    """
    output_ratio = 0.47  # 16 / 34.2 observed
    seconds_per_source_gb = 60 / (34.2)  # ~1.75s/GB observed; scale linearly as a rough default
    source_gb = checkpoint_size_bytes / 1e9
    return {
        "estimated_output_bytes": int(checkpoint_size_bytes * output_ratio),
        "estimated_seconds": max(30.0, source_gb * seconds_per_source_gb),
        "estimated_peak_disk_bytes": int(checkpoint_size_bytes * (1 + output_ratio)),  # source + output coexist
    }
