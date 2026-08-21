"""Coordinator <-> Worker adapter API v1 message definitions (design doc §9.1).

Wire format: newline-delimited JSON over a UNIX domain socket. This module is
intentionally stdlib-only so `Workers/common/protocol.py` can mirror it without
depending on the `moviebar` package (workers run inside per-runtime venvs that
do not have the Coordinator installed).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ADAPTER_API_VERSION = 1

RequestMethod = Literal[
    "health", "configure_memory", "load", "unload", "generate", "cancel", "stats", "probe", "shutdown"
]


@dataclass
class Request:
    id: str
    method: RequestMethod
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "method": self.method, "params": self.params}


@dataclass
class Response:
    id: str
    ok: bool
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Response":
        return cls(id=d["id"], ok=d["ok"], result=d.get("result"), error=d.get("error"))


EventType = Literal["progress", "log", "done", "error"]


@dataclass
class Event:
    event: EventType
    payload: dict[str, Any]

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Event":
        payload = {k: v for k, v in d.items() if k != "event"}
        return cls(event=d["event"], payload=payload)

    def to_dict(self) -> dict[str, Any]:
        return {"event": self.event, **self.payload}


def is_event(msg: dict[str, Any]) -> bool:
    return "event" in msg


def is_response(msg: dict[str, Any]) -> bool:
    return "id" in msg and "ok" in msg
