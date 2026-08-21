"""Tier 3 adapter: manifest-driven CLI subprocess (design doc §9.3.4).

Always succeeds — this is the ladder's final rung. Weights are never resident
(`capabilities.resident_load = false`); each generate() call spawns a fresh
subprocess and re-loads everything.
"""

from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from adapters.base import AdapterBase, AdapterError, UnsupportedParameterError


class CliGenericAdapter(AdapterBase):
    tier = 3

    def __init__(self, manifest_adapter: dict[str, Any], *, venv_python: Path, log_dir: Path):
        self.manifest_adapter = manifest_adapter
        self.venv_python = venv_python
        self.log_dir = log_dir
        self._model_path: str | None = None
        self._proc: subprocess.Popen | None = None

    def load(self, *, model_path: str, family: str, quantization: str, options: dict[str, Any]) -> None:
        # Tier 3 only validates the path exists; no weights are actually loaded.
        if not Path(model_path).exists():
            raise AdapterError("MB_MODEL_FORMAT_UNKNOWN", f"model path does not exist: {model_path}")
        self._model_path = model_path

    def unload(self) -> None:
        self._model_path = None

    def _build_argv(self, params: dict[str, Any]) -> list[str]:
        entry = [
            str(self.venv_python) if p == "{venv_python}" else p
            for p in self.manifest_adapter["entry"]
        ]
        arg_map: dict[str, list[str]] = self.manifest_adapter.get("arg_map", {})
        argv = list(entry)
        full_params = {**params, "model_dir": self._model_path}
        unsupported = []
        for key, value in full_params.items():
            if value is None:
                continue
            spec = arg_map.get(key)
            if spec is None:
                if key not in ("mode", "audio_path", "loras", "pipeline", "fps"):
                    unsupported.append(key)
                continue
            flag, placeholder = spec
            argv.extend([flag, placeholder.replace("{v}", str(value))])
        if unsupported:
            raise UnsupportedParameterError(unsupported)
        return argv

    def generate(
        self,
        params: dict[str, Any],
        *,
        on_progress: Callable[[dict[str, Any]], None],
        cancel_check: Callable[[], bool],
    ) -> dict[str, Any]:
        argv = self._build_argv(params)
        env = dict(self.manifest_adapter.get("env", {}))
        self.log_dir.mkdir(parents=True, exist_ok=True)
        stderr_path = self.log_dir / f"cli-{int(time.time())}.stderr.log"
        progress_re = None
        progress_cfg = self.manifest_adapter.get("progress")
        if progress_cfg and progress_cfg.get("regex"):
            progress_re = re.compile(progress_cfg["regex"])

        started = time.monotonic()
        # ★ stderr MUST be redirected to a file — an unread pipe can fill its buffer
        # and hang generation (design doc §9.3.4, same bug class as MLXBar v1.0.0).
        with open(stderr_path, "wb") as stderr_file:
            self._proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=stderr_file,
                text=True,
                env={**_inherit_env(), **env},
                start_new_session=True,  # own process group, for SIGTERM->SIGKILL cancel
            )
            assert self._proc.stdout is not None
            canceled = False
            for line in self._proc.stdout:
                if cancel_check():
                    canceled = True
                    self.cancel()
                    break
                if progress_re is not None:
                    m = progress_re.search(line)
                    if m:
                        gd = m.groupdict()
                        on_progress({
                            "phase": "denoise",
                            "current": int(gd.get("current", 0)),
                            "total": int(gd.get("total", 0)),
                        })
            returncode = self._proc.wait()

        elapsed = time.monotonic() - started
        if canceled:
            raise AdapterError("MB_CANCELED", "generation was canceled", retryable=False)
        exit_ok = self.manifest_adapter.get("exit_ok", [0])
        if returncode not in exit_ok:
            raise AdapterError(
                "MB_WORKER_CRASHED",
                f"CLI adapter exited with code {returncode}",
                hint=f"see {stderr_path}",
            )
        return {"output_path": params.get("output_path"), "elapsed_sec": elapsed, "peak_bytes": 0}

    def cancel(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            return
        import os
        import signal

        try:
            os.killpg(self._proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            self._proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(self._proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def stats(self) -> dict[str, int]:
        # Tier 3 has no resident weights; admission counts running-job peak instead (§9.3.6).
        return {"active": 0, "peak": 0, "cache": 0}


def _inherit_env() -> dict[str, str]:
    import os

    return dict(os.environ)
