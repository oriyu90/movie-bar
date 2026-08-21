"""Worker process entry point and UDS event loop (design doc §9.1, §6.1).

One worker process = one loaded model. Runs standalone inside the runtime's
own venv (invoked as `{venv_python} -m moviebar_worker --socket ... --slot ...`
by moviebar.workers.supervisor). Talks newline-delimited JSON over a UNIX
domain socket; never imports the `moviebar` Coordinator package.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # make `adapters` importable

from adapters.base import AdapterBase, AdapterError  # noqa: E402
from adapters.ladder import build_adapter  # noqa: E402
from common.memory_guard import apply_memory_limits, clear_after_job, current_stats  # noqa: E402
from common.protocol import event_msg, response_msg  # noqa: E402


class WorkerServer:
    def __init__(self, manifest: dict[str, Any], venv_python: Path, log_dir: Path):
        self.manifest = manifest
        self.venv_python = venv_python
        self.log_dir = log_dir
        self.adapter: AdapterBase | None = None
        self._max_active_bytes = 24 * 1024**3  # overwritten by configure_memory
        self._writer: asyncio.StreamWriter | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._cancel_flag = threading.Event()
        self._generating = False

    async def handle_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writer = writer
        self._loop = asyncio.get_event_loop()
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                req = json.loads(line)
                await self._dispatch(req)
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        finally:
            writer.close()

    def _send(self, msg: dict[str, Any]) -> None:
        if self._writer is None:
            return
        self._writer.write((json.dumps(msg) + "\n").encode("utf-8"))
        # best-effort; drain is skipped here since this can be called from a worker thread

    async def _dispatch(self, req: dict[str, Any]) -> None:
        req_id = req["id"]
        method = req["method"]
        params = req.get("params", {})
        try:
            if method == "health":
                self._send(response_msg(req_id, ok=True, result={"alive": True}))
            elif method == "configure_memory":
                apply_memory_limits(
                    max_bytes=params["max_bytes"],
                    cache_bytes=params["cache_bytes"],
                    wired_bytes=params.get("wired_bytes", 0),
                )
                self._max_active_bytes = params["max_bytes"]
                self._send(response_msg(req_id, ok=True, result={}))
            elif method == "load":
                self.adapter = build_adapter(
                    self.manifest,
                    venv_python=self.venv_python,
                    log_dir=self.log_dir,
                    max_active_bytes=self._max_active_bytes,
                )
                self.adapter.load(
                    model_path=params["model_path"],
                    family=params["family"],
                    quantization=params["quantization"],
                    options=params.get("options", {}),
                )
                self._send(response_msg(req_id, ok=True, result={"tier": self.adapter.tier}))
            elif method == "unload":
                if self.adapter is not None:
                    self.adapter.unload()
                    self.adapter = None
                self._send(response_msg(req_id, ok=True, result={}))
            elif method == "generate":
                asyncio.create_task(self._run_generate(req_id, params))
            elif method == "cancel":
                if self.adapter is not None:
                    self.adapter.cancel()
                self._cancel_flag.set()
                self._send(response_msg(req_id, ok=True, result={}))
            elif method == "stats":
                stats = self.adapter.stats() if self.adapter else {"active": 0, "peak": 0, "cache": 0}
                self._send(response_msg(req_id, ok=True, result=stats))
            elif method == "probe":
                self._send(response_msg(req_id, ok=True, result={
                    "tier": self.adapter.tier if self.adapter else None,
                    "adapter_api": 1,
                }))
            elif method == "shutdown":
                self._send(response_msg(req_id, ok=True, result={}))
                asyncio.get_event_loop().call_later(0.2, sys.exit, 0)
            else:
                self._send(response_msg(req_id, ok=False, error={"code": "MB_UNKNOWN_METHOD", "message": method}))
        except AdapterError as e:
            self._send(response_msg(req_id, ok=False, error={
                "code": e.code, "message": e.message, "hint": e.hint, "retryable": e.retryable,
            }))
        except Exception as e:  # noqa: BLE001 — must not crash the event loop on adapter bugs
            self._send(response_msg(req_id, ok=False, error={
                "code": "MB_WORKER_CRASHED", "message": str(e), "retryable": True,
            }))

    async def _run_generate(self, req_id: str, params: dict[str, Any]) -> None:
        if self.adapter is None:
            self._send(response_msg(req_id, ok=False, error={"code": "MB_WORKER_CRASHED", "message": "no model loaded"}))
            return
        self._cancel_flag.clear()
        self._generating = True

        def on_progress(evt: dict[str, Any]) -> None:
            mem = self.adapter.stats() if self.adapter else {"active": 0, "peak": 0, "cache": 0}
            self._send(event_msg("progress", request_id=req_id, memory=mem, **evt))

        def cancel_check() -> bool:
            return self._cancel_flag.is_set()

        loop = asyncio.get_event_loop()
        try:
            result = await loop.run_in_executor(
                None, lambda: self.adapter.generate(params, on_progress=on_progress, cancel_check=cancel_check)
            )
            clear_after_job()
            self._send(event_msg("done", request_id=req_id, **result))
            self._send(response_msg(req_id, ok=True, result=result))
        except AdapterError as e:
            self._send(event_msg("error", request_id=req_id, code=e.code, message=e.message, hint=e.hint))
            self._send(response_msg(req_id, ok=False, error={"code": e.code, "message": e.message}))
        except Exception as e:  # noqa: BLE001
            self._send(event_msg("error", request_id=req_id, code="MB_WORKER_CRASHED", message=str(e)))
            self._send(response_msg(req_id, ok=False, error={"code": "MB_WORKER_CRASHED", "message": str(e)}))
        finally:
            self._generating = False


async def amain(socket_path: Path, manifest_path: Path, venv_python: Path, log_dir: Path) -> None:
    manifest = json.loads(manifest_path.read_text())
    server_state = WorkerServer(manifest, venv_python, log_dir)
    socket_path.parent.mkdir(parents=True, exist_ok=True)
    if socket_path.exists():
        socket_path.unlink()
    server = await asyncio.start_unix_server(server_state.handle_connection, path=str(socket_path))
    async with server:
        await server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--venv-python", required=True, type=Path)
    parser.add_argument("--log-dir", required=True, type=Path)
    args = parser.parse_args()
    asyncio.run(amain(args.socket, args.manifest, args.venv_python, args.log_dir))


if __name__ == "__main__":
    main()
