"""Queue re-evaluation loop (design doc §11).

Re-evaluates admission whenever the world changes: a job completes, a worker
unloads, or settings change. `maxConcurrentJobs=1` is fixed in v1.0 (design
doc §25-5), so this scheduler only ever admits one RUNNING job at a time even
if multiple models are concurrently loaded.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable

from moviebar.jobs.models import Job, JobState
from moviebar.jobs.queue import JobQueue
from moviebar.memory.admission import AdmissionDecision, WorkerMemoryUsage, admit
from moviebar.settings import Settings


class Scheduler:
    def __init__(
        self,
        conn: sqlite3.Connection,
        settings_provider: Callable[[], Settings],
        *,
        estimate_fn: Callable[[Job], int],
        loaded_workers_fn: Callable[[], list[WorkerMemoryUsage]],
        host_pressure_fn: Callable[[], float],
        run_job_fn: Callable[[Job], Awaitable[None]],
        max_concurrent_jobs: int = 1,
        admission_paused_fn: Callable[[], bool] = lambda: False,
    ):
        self.queue = JobQueue(conn)
        self.settings_provider = settings_provider
        self.estimate_fn = estimate_fn
        self.loaded_workers_fn = loaded_workers_fn
        self.host_pressure_fn = host_pressure_fn
        self.run_job_fn = run_job_fn
        self.max_concurrent_jobs = max_concurrent_jobs
        # ★ design doc §10.2 layer 3 soft-pressure PAUSE_ADMISSION action: previously
        # set on a no-op stub nothing ever read, so soft memory pressure never
        # actually blocked new admissions. Queued jobs stay queued (not rejected)
        # while paused; running jobs are unaffected.
        self.admission_paused_fn = admission_paused_fn
        self._running_count = 0
        self._wake = asyncio.Event()
        self._stop = asyncio.Event()

    def notify(self) -> None:
        """Call after any state change that might unblock a queued job."""
        self._wake.set()

    async def run(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            self._tick()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=5.0)
            except TimeoutError:
                pass

    def stop(self) -> None:
        self._stop.set()

    def _tick(self) -> None:
        if self._running_count >= self.max_concurrent_jobs:
            return
        if self.admission_paused_fn():
            return
        job = self.queue.next_queued()
        if job is None:
            return

        settings = self.settings_provider()
        estimated = self.estimate_fn(job)
        result = admit(
            model_id=job.model_id,
            estimated_bytes=estimated,
            memory=settings.memory,
            loaded_workers=self.loaded_workers_fn(),
            host_pressure_ratio=self.host_pressure_fn(),
        )

        if result.decision == AdmissionDecision.ALLOW:
            job.transition(JobState.ADMITTED)
            self.queue.save(job)
            self._running_count += 1
            asyncio.create_task(self._run_and_release(job))
        elif result.decision == AdmissionDecision.QUEUE:
            if job.queue_reason != result.reason:
                job.queue_reason = result.reason
                self.queue.save(job)
        else:  # REJECT
            job.error = {"code": result.reason, "message": "admission rejected"}
            job.transition(JobState.FAILED)
            self.queue.save(job)

    async def _run_and_release(self, job: Job) -> None:
        try:
            await self.run_job_fn(job)
        finally:
            self._running_count -= 1
            self.notify()
