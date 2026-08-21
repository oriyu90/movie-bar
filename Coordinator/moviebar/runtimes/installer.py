"""Runtime installation via bundled `uv` (design doc §7.4).

Each slot gets its own venv — slots are never shared across runtimes or
versions, to avoid dependency conflicts (§7.1 MUST).
"""

from __future__ import annotations

import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from moviebar.errors import RuntimeInstallFailedError
from moviebar.runtimes.manifest import RuntimeManifest
from moviebar.runtimes.slots import slot_dir


@dataclass
class InstallResult:
    slot_id: str
    venv_python: Path
    requirements_lock: str


def new_slot_id() -> str:
    return uuid.uuid4().hex[:12]


def _run(argv: list[str], *, cwd: Path | None = None, timeout: float = 1800.0) -> subprocess.CompletedProcess:
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)


def install_runtime(manifest: RuntimeManifest, *, uv_path: str = "uv", python_version: str = "3.12") -> InstallResult:
    """Steps 5-6 of design doc §7.4: create venv, `uv pip install`, freeze lock."""
    slot_id = new_slot_id()
    target = slot_dir(manifest.id, slot_id)
    target.mkdir(parents=True, exist_ok=True)
    venv_dir = target / ".venv"

    r = _run([uv_path, "venv", "--python", python_version, str(venv_dir)])
    if r.returncode != 0:
        raise RuntimeInstallFailedError(f"uv venv failed: {r.stderr}", hint="check python_version availability")

    venv_python = venv_dir / "bin" / "python"

    install_argv = [uv_path, "pip", "install", "--python", str(venv_python), manifest.install.spec]
    install_argv += manifest.install.extra_requirements
    r = _run(install_argv)
    if r.returncode != 0:
        shutil.rmtree(target, ignore_errors=True)
        raise RuntimeInstallFailedError(f"uv pip install failed: {r.stderr[-4000:]}")

    freeze = _run([uv_path, "pip", "freeze", "--python", str(venv_python)])
    lock_content = freeze.stdout if freeze.returncode == 0 else ""
    (target / "requirements.lock").write_text(lock_content)

    from moviebar.runtimes.manifest import dump_manifest
    dump_manifest(manifest, target / "manifest.json")

    return InstallResult(slot_id=slot_id, venv_python=venv_python, requirements_lock=lock_content)


def install_convert_deps(manifest: RuntimeManifest, venv_python: Path, *, uv_path: str = "uv") -> None:
    """Adds `install.convert_requirements` (e.g. torch) for a PyTorch->MLX conversion job.

    ★ Caller MUST delete this slot after the conversion completes — torch must
    never stay resident in the main runtime venv (design doc §8.5 step 4).
    """
    if not manifest.install.convert_requirements:
        return
    argv = [uv_path, "pip", "install", "--python", str(venv_python), *manifest.install.convert_requirements]
    r = _run(argv, timeout=1800.0)
    if r.returncode != 0:
        raise RuntimeInstallFailedError(f"convert dependency install failed: {r.stderr[-4000:]}")


def uv_pip_check(venv_python: Path, *, uv_path: str = "uv") -> bool:
    r = _run([uv_path, "pip", "check", "--python", str(venv_python)])
    return r.returncode == 0
