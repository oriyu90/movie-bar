"""LRU memoization for resident weights / text-encoder cache (design doc §9.3.2).

★ Cache size is monitored via `mx.get_active_memory()` and MUST be trimmed
before the per-model memory budget is exceeded — this is a precondition for
the Coordinator's admission control to remain correct (the cache must not
silently grow past what admission thinks is resident).
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any


class MemoCache:
    def __init__(self, *, max_entries: int | None = None, max_bytes: int | None = None):
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self._store: OrderedDict[Any, Any] = OrderedDict()
        self._sizes: dict[Any, int] = {}

    def get_or_load(self, key: Any, loader) -> Any:
        if key in self._store:
            self._store.move_to_end(key)
            return self._store[key]
        value = loader()
        self.put(key, value)
        return value

    def put(self, key: Any, value: Any, size_bytes: int = 0) -> None:
        self._store[key] = value
        self._sizes[key] = size_bytes
        self._store.move_to_end(key)
        self._evict_if_needed()

    def _evict_if_needed(self) -> None:
        import gc

        while self.max_entries is not None and len(self._store) > self.max_entries:
            self._pop_oldest()
        if self.max_bytes is not None:
            while sum(self._sizes.values()) > self.max_bytes and self._store:
                self._pop_oldest()
        if len(self._store) == 0:
            return
        gc.collect()

    def _pop_oldest(self) -> None:
        key, _ = self._store.popitem(last=False)
        self._sizes.pop(key, None)

    def clear(self) -> None:
        self._store.clear()
        self._sizes.clear()
        try:
            import mlx.core as mx

            mx.clear_cache()
        except ImportError:
            pass

    def __len__(self) -> int:
        return len(self._store)


def trim_to_budget(cache: MemoCache, *, max_active_bytes: int) -> None:
    """Evict entries until mx.get_active_memory() is back under budget."""
    try:
        import mlx.core as mx
    except ImportError:
        return
    while mx.get_active_memory() > max_active_bytes and len(cache) > 0:
        cache._pop_oldest()
        mx.clear_cache()
