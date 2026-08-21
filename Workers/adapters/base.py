"""AdapterBase — common interface every tier (0/1/2/3) implements (design doc §9.3.1)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any


class AdapterError(Exception):
    def __init__(self, code: str, message: str, *, hint: str | None = None, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.retryable = retryable


class UnsupportedParameterError(AdapterError):
    def __init__(self, unsupported: list[str]):
        super().__init__(
            "MB_UNSUPPORTED_PARAMETER",
            f"parameters not supported by this runtime: {unsupported}",
        )
        self.unsupported = unsupported


class AdapterBase(ABC):
    """One instance lives for the lifetime of a worker process (1 process = 1 model)."""

    tier: int

    @abstractmethod
    def load(self, *, model_path: str, family: str, quantization: str, options: dict[str, Any]) -> None: ...

    @abstractmethod
    def unload(self) -> None: ...

    @abstractmethod
    def generate(
        self,
        params: dict[str, Any],
        *,
        on_progress: Callable[[dict[str, Any]], None],
        cancel_check: Callable[[], bool],
    ) -> dict[str, Any]:
        """Returns {"output_path": ..., "elapsed_sec": ..., "peak_bytes": ...}."""
        ...

    @abstractmethod
    def cancel(self) -> None: ...

    @abstractmethod
    def stats(self) -> dict[str, int]:
        """{"active": int, "peak": int, "cache": int} in bytes."""
        ...
