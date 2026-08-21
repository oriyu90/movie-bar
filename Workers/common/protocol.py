"""Stdlib-only mirror of Coordinator/moviebar/workers/protocol.py.

Workers run inside a per-runtime venv (e.g. mlx-video's own venv) that does
NOT have the `moviebar` Coordinator package installed, so this file must not
import it. Keep this in sync with moviebar/workers/protocol.py by hand;
Tests/contract/test_worker_protocol.py checks both sides agree on the wire
format (newline-delimited JSON over a UNIX domain socket).
"""

from __future__ import annotations

ADAPTER_API_VERSION = 1


def response_msg(id_: str, *, ok: bool, result: dict | None = None, error: dict | None = None) -> dict:
    msg: dict = {"id": id_, "ok": ok}
    if result is not None:
        msg["result"] = result
    if error is not None:
        msg["error"] = error
    return msg


def event_msg(event: str, **payload) -> dict:
    return {"event": event, **payload}
