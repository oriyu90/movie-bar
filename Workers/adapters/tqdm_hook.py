"""Hooks a runtime's `tqdm` import to emit progress events (design doc §9.3.2).

The target runtime does `from tqdm import tqdm` at import time (confirmed for
mlx_video.models.wan_2.generate in Phase 0), so patching must replace the name
bound in *that* module, not `tqdm` itself.
"""

from __future__ import annotations

from collections.abc import Callable


class _HookedTqdm:
    """Drop-in tqdm replacement that forwards update() calls to on_progress."""

    def __init__(self, iterable=None, *args, desc: str = "", total: int | None = None, **kwargs):
        self._iterable = iterable
        self._on_progress: Callable[[int, int, str], None] | None = _CURRENT_CALLBACK
        self._total = total if total is not None else (len(iterable) if hasattr(iterable, "__len__") else None)
        self._current = 0
        self._desc = desc

    def __iter__(self):
        if self._iterable is None:
            return iter([])
        for item in self._iterable:
            yield item
            self.update(1)

    def update(self, n: int = 1) -> None:
        self._current += n
        if self._on_progress is not None and self._total:
            self._on_progress(self._current, self._total, self._desc)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self) -> None:
        pass

    def set_description(self, desc: str) -> None:
        self._desc = desc


_CURRENT_CALLBACK: Callable[[int, int, str], None] | None = None


def install_tqdm_hook(target_module, on_progress: Callable[[int, int, str], None]) -> bool:
    """Replaces `target_module.tqdm` with a hooked version.

    Returns False (caller should fall back to phase-level progress only) if the
    module has no `tqdm` attribute to patch.
    """
    global _CURRENT_CALLBACK
    if not hasattr(target_module, "tqdm"):
        return False
    _CURRENT_CALLBACK = on_progress
    target_module.tqdm = _HookedTqdm
    return True
