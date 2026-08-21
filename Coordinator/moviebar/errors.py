"""Structured MB_* error codes (design doc §18)."""

from __future__ import annotations

from typing import Any


class MovieBarError(Exception):
    """Base class for all structured MovieBar errors.

    Every error surfaces as {"error": {"code", "message", "hint", "job_id", "retryable"}}.
    """

    code: str = "MB_INTERNAL_ERROR"
    http_status: int = 500
    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        hint: str | None = None,
        job_id: str | None = None,
        retryable: bool | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.job_id = job_id
        if retryable is not None:
            self.retryable = retryable
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.hint is not None:
            body["hint"] = self.hint
        if self.job_id is not None:
            body["job_id"] = self.job_id
        if self.details:
            body.update(self.details)
        return {"error": body}


def _err(name: str, code: str, http_status: int, retryable: bool = False) -> type[MovieBarError]:
    return type(name, (MovieBarError,), {"code": code, "http_status": http_status, "retryable": retryable})


# Runtime
NoCompatibleRuntimeError = _err("NoCompatibleRuntimeError", "MB_NO_COMPATIBLE_RUNTIME", 409)
RuntimeInstallFailedError = _err("RuntimeInstallFailedError", "MB_RUNTIME_INSTALL_FAILED", 422)
RuntimeProbeFailedError = _err("RuntimeProbeFailedError", "MB_RUNTIME_PROBE_FAILED", 422, retryable=True)

# Model / catalog
ModelNeedsConversionError = _err("ModelNeedsConversionError", "MB_MODEL_NEEDS_CONVERSION", 409)
ModelFormatUnknownError = _err("ModelFormatUnknownError", "MB_MODEL_FORMAT_UNKNOWN", 422)

# Memory / admission
ExceedsModelLimitError = _err("ExceedsModelLimitError", "MB_EXCEEDS_MODEL_LIMIT", 409)
ExceedsTotalBudgetError = _err("ExceedsTotalBudgetError", "MB_EXCEEDS_TOTAL_BUDGET", 409)
QueuedMultiLoadBudgetError = _err("QueuedMultiLoadBudgetError", "MB_QUEUED_MULTILOAD_BUDGET", 202)
OomModelLimitError = _err("OomModelLimitError", "MB_OOM_MODEL_LIMIT", 409, retryable=True)
HostMemoryPressureError = _err("HostMemoryPressureError", "MB_HOST_MEMORY_PRESSURE", 503, retryable=True)

# Generation parameters
InvalidFramesError = _err("InvalidFramesError", "MB_INVALID_FRAMES", 400)
InvalidSizeError = _err("InvalidSizeError", "MB_INVALID_SIZE", 400)
UnsupportedParameterError = _err("UnsupportedParameterError", "MB_UNSUPPORTED_PARAMETER", 400)

# Prompt rewriter
RewriterUnavailableError = _err("RewriterUnavailableError", "MB_REWRITER_UNAVAILABLE", 502, retryable=True)

# Worker / infra
WorkerCrashedError = _err("WorkerCrashedError", "MB_WORKER_CRASHED", 500, retryable=True)
TimeoutErrorMB = _err("TimeoutErrorMB", "MB_TIMEOUT", 504, retryable=False)
