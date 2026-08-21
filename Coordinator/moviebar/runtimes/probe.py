"""Capability probe: verify a slot before activation, decide its tier (design doc §7.5).

Runs the adapter ladder inside an isolated subprocess (the slot's own venv) so
a probe failure can never take down the Coordinator.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from moviebar.runtimes.installer import uv_pip_check
from moviebar.runtimes.manifest import RuntimeManifest


@dataclass
class ProbeResult:
    tier: int | None
    adapter_api: int | None
    mlx_version: str | None
    entrypoints: list[str] = field(default_factory=list)
    patchable: dict[str, bool] = field(default_factory=dict)
    modes: list[str] = field(default_factory=list)
    smoke: bool | None = None
    ok: bool = False
    error: str | None = None
    probed_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return asdict(self)


_PROBE_SCRIPT = """
import importlib, json, sys

def main():
    result = {"entrypoints": [], "patchable": {}, "modes": [], "tier": None, "mlx_version": None}
    try:
        import mlx.core as mx
        result["mlx_version"] = mx.__version__
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"mlx import failed: {e}"}))
        return

    manifest = json.loads(sys.argv[1])
    adapter = manifest["adapter"]
    callable_ref = adapter.get("callable")
    if callable_ref:
        mod_path, _, attr = callable_ref.partition(":")
        try:
            mod = importlib.import_module(mod_path)
            getattr(mod, attr)
            result["entrypoints"].append(callable_ref)
        except Exception as e:
            print(json.dumps({"ok": False, "error": f"callable not importable: {e}"}))
            return

    all_patchable = True
    for name, targets in adapter.get("patch_targets", {}).items():
        ok_for_name = True
        for target in targets:
            mod_path, _, attr = target.partition(":")
            try:
                mod = importlib.import_module(mod_path)
                if not hasattr(mod, attr):
                    ok_for_name = False
            except Exception:
                ok_for_name = False
        result["patchable"][name] = ok_for_name
        if name == "weights":
            all_patchable = all_patchable and ok_for_name

    result["modes"] = manifest.get("capabilities", {}).get("modes", [])
    kind = adapter.get("kind")
    if kind == "native":
        result["tier"] = 0
    elif kind == "resident_call":
        result["tier"] = 1 if (adapter.get("patch_targets", {}).get("weights") and all_patchable) else 2
    else:
        result["tier"] = 3

    result["ok"] = True
    print(json.dumps(result))

main()
"""


def run_probe(manifest: RuntimeManifest, venv_python: Path, *, timeout: float = 60.0) -> ProbeResult:
    if not uv_pip_check(venv_python):
        return ProbeResult(tier=None, adapter_api=None, mlx_version=None, ok=False, error="uv pip check failed")

    manifest_json = json.dumps(manifest.model_dump(mode="json", by_alias=True))
    try:
        proc = subprocess.run(
            [str(venv_python), "-c", _PROBE_SCRIPT, manifest_json],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return ProbeResult(tier=None, adapter_api=None, mlx_version=None, ok=False, error="probe timed out")

    last_line = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    try:
        data = json.loads(last_line)
    except (json.JSONDecodeError, IndexError):
        return ProbeResult(
            tier=None, adapter_api=None, mlx_version=None, ok=False,
            error=f"probe produced no result; stderr={proc.stderr[-2000:]}",
        )

    if not data.get("ok"):
        return ProbeResult(tier=None, adapter_api=None, mlx_version=data.get("mlx_version"), ok=False, error=data.get("error"))

    return ProbeResult(
        tier=data["tier"],
        adapter_api=manifest.adapter.min_adapter_api,
        mlx_version=data.get("mlx_version"),
        entrypoints=data.get("entrypoints", []),
        patchable=data.get("patchable", {}),
        modes=data.get("modes", []),
        smoke=None,  # smoke test requires an actual model on disk; run separately
        ok=True,
    )


def save_probe(runtime_id: str, slot_id: str, result: ProbeResult) -> None:
    from moviebar.runtimes.slots import slot_dir

    path = slot_dir(runtime_id, slot_id) / "probe.json"
    path.write_text(json.dumps(result.to_dict(), indent=2))
