"""Tier 1/2 adapter: call a runtime's `generate_video()` inside a resident process
(design doc §9.3.2).

Tier 1 additionally memoizes the runtime's loader functions so a second call with
the same weights skips the reload. Tier 2 is the same adapter with memoization
disabled/failed — the process still stays resident (skipping Python startup, MLX
JIT warmup, and subprocess overhead) but weights are re-read from disk every call.

★ Patch targets are declared in the runtime manifest's `adapter.patch_targets`
(never hardcoded here) so upstream module reshuffles only require a manifest
update. They MUST be patched on the *importing* module (e.g.
`mlx_video.models.wan_2.generate`), not on the module that originally defines
them — Python binds names at `from x import y` time, so patching `x.y` after
the fact does not affect the importer's already-bound reference. Confirmed by
inspecting mlx-video@87db56a5: `generate.py` does
`from .utils import load_t5_encoder, load_wan_model, load_vae_decoder, load_vae_encoder`.
"""

from __future__ import annotations

import importlib
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from adapters.base import AdapterBase, AdapterError, UnsupportedParameterError
from adapters.memo import MemoCache, trim_to_budget
from adapters.tqdm_hook import install_tqdm_hook

TEXT_CACHE_MAX_ENTRIES = 32
TEXT_CACHE_MAX_BYTES = 2 * 1024**3  # 2 GiB


def _normalize_guidance(value: Any) -> float | str:
    """Converts the normalized §9.2 guidance shape into what mlx-video's
    `generate_video(guide_scale=...)` expects: a bare float for single-CFG,
    or a "low,high" string for dual-CFG (its own --guide-scale CLI parses
    this same "low,high" string format)."""
    if isinstance(value, (int, float, str)):
        return value
    if isinstance(value, dict):
        if value.get("kind") == "dual":
            return f"{value['low']},{value['high']}"
        return float(value.get("value", 5.0))
    return value


def _resolve(target: str):
    """`module.path:attr` -> (module, attr_name, current_value)."""
    module_path, _, attr = target.partition(":")
    module = importlib.import_module(module_path)
    return module, attr, getattr(module, attr, None)


class ResidentCallAdapter(AdapterBase):
    def __init__(self, manifest_adapter: dict[str, Any], *, max_active_bytes: int):
        self.manifest_adapter = manifest_adapter
        self.max_active_bytes = max_active_bytes
        self._callable: Callable | None = None
        self._weight_cache = MemoCache()
        self._text_cache = MemoCache(max_entries=TEXT_CACHE_MAX_ENTRIES, max_bytes=TEXT_CACHE_MAX_BYTES)
        self._patched_symbols: list[tuple[Any, str, Any]] = []  # (module, attr, original) for restore
        self.tier = 2  # upgraded to 1 in load() if all weight patch_targets resolve
        self._cancel_requested = False
        self._model_dir: str | None = None

    # -- lifecycle -----------------------------------------------------

    def load(self, *, model_path: str, family: str, quantization: str, options: dict[str, Any]) -> None:
        module_path, _, attr = self.manifest_adapter["callable"].partition(":")
        module = importlib.import_module(module_path)
        self._callable = getattr(module, attr)
        self._model_dir = model_path
        self._install_patches()

    def _install_patches(self) -> None:
        weight_targets = self.manifest_adapter.get("patch_targets", {}).get("weights", [])
        all_resolved = bool(weight_targets)
        for target in weight_targets:
            try:
                module, attr, original = _resolve(target)
                if original is None:
                    all_resolved = False
                    continue
                self._make_memoized(module, attr, original)
            except (ImportError, AttributeError):
                all_resolved = False

        self.tier = 1 if all_resolved else 2

        progress_targets = self.manifest_adapter.get("patch_targets", {}).get("progress", [])
        for target in progress_targets:
            try:
                module, attr, _ = _resolve(target)
                install_tqdm_hook(module, self._on_tqdm_progress)
            except (ImportError, AttributeError):
                pass

    def _make_memoized(self, module, attr: str, original: Callable) -> None:
        cache = self._weight_cache

        def _memoized(*args, **kwargs):
            key = (attr, args[:1], tuple(sorted(kwargs.items())) if kwargs else ())
            # First positional arg is typically the path; resolve it for a stable key.
            if args:
                try:
                    key = (attr, str(Path(args[0]).resolve()))
                except (TypeError, OSError):
                    pass
            return cache.get_or_load(key, lambda: original(*args, **kwargs))

        self._patched_symbols.append((module, attr, original))
        setattr(module, attr, _memoized)

    def _restore_patches(self) -> None:
        for module, attr, original in self._patched_symbols:
            setattr(module, attr, original)
        self._patched_symbols.clear()

    def unload(self) -> None:
        self._restore_patches()
        self._weight_cache.clear()
        self._text_cache.clear()
        self._callable = None

    # -- generation ------------------------------------------------------

    _progress_cb: Callable[[dict[str, Any]], None] | None = None

    def _on_tqdm_progress(self, current: int, total: int, desc: str) -> None:
        if self._progress_cb is not None:
            self._progress_cb({"phase": "denoise", "current": current, "total": total, "desc": desc})

    def generate(
        self,
        params: dict[str, Any],
        *,
        on_progress: Callable[[dict[str, Any]], None],
        cancel_check: Callable[[], bool],
    ) -> dict[str, Any]:
        if self._callable is None:
            raise AdapterError("MB_WORKER_CRASHED", "adapter not loaded")

        arg_map = self.manifest_adapter.get("arg_map_python", {})
        kwargs: dict[str, Any] = {}
        unsupported = []
        for norm_key, value in params.items():
            if value is None:
                continue
            if norm_key == "guidance":
                value = _normalize_guidance(value)
            target_key = arg_map.get(norm_key)
            if target_key is None:
                if norm_key not in ("mode", "audio_path", "loras", "pipeline", "fps"):
                    unsupported.append(norm_key)
                continue
            kwargs[target_key] = value
        if unsupported:
            raise UnsupportedParameterError(unsupported)

        kwargs.setdefault("model_dir", self._model_dir)

        self._progress_cb = on_progress
        self._cancel_requested = False
        started = time.monotonic()
        try:
            trim_to_budget(self._weight_cache, max_active_bytes=self.max_active_bytes)
            self._callable(**kwargs)
        finally:
            self._progress_cb = None
        elapsed = time.monotonic() - started

        if self._cancel_requested:
            # ★ mlx-video's generate_video() has no in-loop cancel hook (see
            # module docstring), so a Tier 1/2 cancel can't abort the call
            # early — but once it does return, the result must be discarded
            # and the job reported canceled rather than succeeded (design
            # doc §17 Generating -cancel-> canceled).
            raise AdapterError("MB_CANCELED", "generation was canceled", retryable=False)

        try:
            import mlx.core as mx

            peak = mx.get_peak_memory()
        except ImportError:
            peak = 0

        return {
            "output_path": kwargs.get("output_path"),
            "elapsed_sec": elapsed,
            "peak_bytes": peak,
        }

    def cancel(self) -> None:
        # Tier 1/2 has no in-loop cancel hook from mlx-video's generate_video();
        # cancellation degrades to "let the current step finish, discard the result"
        # unless capabilities.cancel == "step" per-runtime support is added.
        self._cancel_requested = True

    def stats(self) -> dict[str, int]:
        try:
            import mlx.core as mx

            return {"active": mx.get_active_memory(), "peak": mx.get_peak_memory(), "cache": mx.get_cache_memory()}
        except ImportError:
            return {"active": 0, "peak": 0, "cache": 0}
