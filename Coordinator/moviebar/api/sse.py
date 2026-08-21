"""SSE endpoints for job progress (design doc §9.1, §14.1)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from sse_starlette.sse import EventSourceResponse


class JobEventBus:
    """In-process pub/sub of worker events, keyed by job id.

    The worker supervisor pushes events here as they arrive over the UDS
    connection; SSE handlers subscribe per job_id.
    """

    def __init__(self):
        self._subscribers: dict[str, list[asyncio.Queue]] = {}

    def subscribe(self, job_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subscribers.setdefault(job_id, []).append(q)
        return q

    def unsubscribe(self, job_id: str, q: asyncio.Queue) -> None:
        subs = self._subscribers.get(job_id, [])
        if q in subs:
            subs.remove(q)
        if not subs:
            self._subscribers.pop(job_id, None)

    def publish(self, job_id: str, event: dict) -> None:
        for q in self._subscribers.get(job_id, []):
            q.put_nowait(event)


async def _event_stream(bus: JobEventBus, job_id: str) -> AsyncIterator[dict]:
    q = bus.subscribe(job_id)
    try:
        while True:
            event = await q.get()
            yield {"event": event.get("event", "message"), "data": json.dumps(event)}
            if event.get("event") in ("done", "error"):
                break
    finally:
        bus.unsubscribe(job_id, q)


def job_events_response(bus: JobEventBus, job_id: str) -> EventSourceResponse:
    return EventSourceResponse(_event_stream(bus, job_id))
