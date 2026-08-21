"""Async UDS transport with newline-delimited JSON framing (design doc §9.1, §19.4).

★ UDS path length is capped at 104 bytes on macOS — callers MUST pass short
socket paths (e.g. `control/w-{hash8}.sock`), never a path under a deep temp dir.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path

from moviebar.workers.protocol import Event, Request, Response, is_event, is_response

MAX_UDS_PATH_BYTES = 104


def check_socket_path(path: Path) -> None:
    encoded = str(path).encode("utf-8")
    if len(encoded) > MAX_UDS_PATH_BYTES:
        raise ValueError(
            f"UDS socket path exceeds {MAX_UDS_PATH_BYTES} bytes ({len(encoded)}): {path}"
        )


class WorkerConnection:
    """One connection to a worker's UDS socket. Not safe for concurrent callers on
    the same request id — the supervisor owns exactly one connection per worker and
    serializes `call()` invocations, dispatching events to a callback as they arrive.
    """

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self._reader = reader
        self._writer = writer
        self._pending: dict[str, asyncio.Future[Response]] = {}
        self._event_handler: Callable[[Event], None] | None = None
        self._read_task: asyncio.Task | None = None

    @classmethod
    async def connect(cls, socket_path: Path) -> "WorkerConnection":
        check_socket_path(socket_path)
        reader, writer = await asyncio.open_unix_connection(path=str(socket_path))
        conn = cls(reader, writer)
        conn._read_task = asyncio.create_task(conn._read_loop())
        return conn

    def on_event(self, handler: Callable[[Event], None]) -> None:
        self._event_handler = handler

    async def _read_loop(self) -> None:
        try:
            while True:
                line = await self._reader.readline()
                if not line:
                    break
                msg = json.loads(line)
                if is_event(msg):
                    evt = Event.from_dict(msg)
                    if self._event_handler is not None:
                        self._event_handler(evt)
                elif is_response(msg):
                    resp = Response.from_dict(msg)
                    fut = self._pending.pop(resp.id, None)
                    if fut is not None and not fut.done():
                        fut.set_result(resp)
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        finally:
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("worker connection closed"))

    async def call(self, method: str, params: dict | None = None, timeout: float = 30.0) -> Response:
        req = Request(id=str(uuid.uuid4()), method=method, params=params or {})
        fut: asyncio.Future[Response] = asyncio.get_event_loop().create_future()
        self._pending[req.id] = fut
        self._writer.write((json.dumps(req.to_dict()) + "\n").encode("utf-8"))
        await self._writer.drain()
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(req.id, None)

    async def close(self) -> None:
        if self._read_task is not None:
            self._read_task.cancel()
        self._writer.close()
        try:
            await self._writer.wait_closed()
        except Exception:
            pass


async def iter_worker_events(conn: WorkerConnection) -> AsyncIterator[Event]:
    """Convenience async generator alternative to the callback-based on_event()."""
    queue: asyncio.Queue[Event] = asyncio.Queue()
    conn.on_event(queue.put_nowait)
    while True:
        yield await queue.get()
