"""Job data model and normalized generation parameters (design doc §9.2, §11)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal


class JobState(str, Enum):
    QUEUED = "queued"
    ADMITTED = "admitted"
    LOADING = "loading"
    RUNNING = "running"
    FINALIZING = "finalizing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"

    @property
    def terminal(self) -> bool:
        return self in (JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELED)


VALID_TRANSITIONS: dict[JobState, set[JobState]] = {
    JobState.QUEUED: {JobState.ADMITTED, JobState.CANCELED},
    JobState.ADMITTED: {JobState.LOADING, JobState.QUEUED, JobState.FAILED, JobState.CANCELED},
    JobState.LOADING: {JobState.RUNNING, JobState.FAILED, JobState.CANCELED},
    JobState.RUNNING: {JobState.FINALIZING, JobState.FAILED, JobState.CANCELED},
    JobState.FINALIZING: {JobState.SUCCEEDED, JobState.FAILED},
    JobState.SUCCEEDED: set(),
    JobState.FAILED: set(),
    JobState.CANCELED: set(),
}


class Guidance(dict):
    """{"kind": "single", "value": 5.0} or {"kind": "dual", "high": 3.0, "low": 4.0}"""


@dataclass
class GenerationParams:
    mode: Literal["t2v", "i2v", "a2v"] = "t2v"
    prompt: str = ""
    negative_prompt: str | None = None
    image_path: str | None = None
    audio_path: str | None = None
    width: int = 1280
    height: int = 704
    num_frames: int = 81
    fps: int = 24
    steps: int = 40
    guidance: dict[str, Any] = field(default_factory=lambda: {"kind": "single", "value": 5.0})
    shift: float = 5.0
    scheduler: str = "unipc"
    seed: int = -1
    loras: list[dict[str, Any]] = field(default_factory=list)
    tiling: str = "auto"
    trim_first_frames: int = 0
    pipeline: str | None = None
    output_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "prompt": self.prompt,
            "negative_prompt": self.negative_prompt,
            "image_path": self.image_path,
            "audio_path": self.audio_path,
            "width": self.width,
            "height": self.height,
            "num_frames": self.num_frames,
            "fps": self.fps,
            "steps": self.steps,
            "guidance": self.guidance,
            "shift": self.shift,
            "scheduler": self.scheduler,
            "seed": self.seed,
            "loras": self.loras,
            "tiling": self.tiling,
            "trim_first_frames": self.trim_first_frames,
            "pipeline": self.pipeline,
            "output_path": self.output_path,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "GenerationParams":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


def validate_frames(num_frames: int) -> int | None:
    """4n+1 constraint (design doc §3.3). Returns the nearest valid value, or None if already valid."""
    if (num_frames - 1) % 4 == 0 and num_frames >= 1:
        return None
    n = round((num_frames - 1) / 4)
    n = max(n, 0)
    return 4 * n + 1


def validate_size(width: int, height: int, size_multiple: int) -> bool:
    return width % size_multiple == 0 and height % size_multiple == 0


@dataclass
class Job:
    id: str
    model_id: str
    params: GenerationParams
    state: JobState = JobState.QUEUED
    queue_reason: str | None = None
    runtime_id: str | None = None
    slot_id: str | None = None
    idempotency_key: str | None = None
    output_path: str | None = None
    error: dict[str, Any] | None = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    queue_order: int = 0

    @classmethod
    def new(cls, model_id: str, params: GenerationParams, idempotency_key: str | None = None) -> "Job":
        return cls(id=str(uuid.uuid4()), model_id=model_id, params=params, idempotency_key=idempotency_key)

    def transition(self, new_state: JobState, *, queue_reason: str | None = None) -> None:
        if new_state not in VALID_TRANSITIONS[self.state]:
            raise ValueError(f"invalid job transition {self.state} -> {new_state}")
        self.state = new_state
        self.queue_reason = queue_reason
        self.updated_at = time.time()
        if new_state == JobState.RUNNING and self.started_at is None:
            self.started_at = self.updated_at
        if new_state.terminal:
            self.finished_at = self.updated_at
