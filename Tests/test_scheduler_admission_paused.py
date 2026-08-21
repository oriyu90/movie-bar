"""Scheduler must not admit new jobs while admission is paused (design doc
§10.2 layer 3 PAUSE_ADMISSION), but must leave already-queued jobs queued
rather than rejecting them.
"""

import asyncio
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Coordinator"))

from moviebar.database import _SCHEMA  # noqa: E402
from moviebar.jobs.models import GenerationParams, Job, JobState  # noqa: E402
from moviebar.jobs.queue import JobQueue  # noqa: E402
from moviebar.jobs.scheduler import Scheduler  # noqa: E402
from moviebar.memory.admission import AdmissionDecision  # noqa: E402
from moviebar.settings import Settings  # noqa: E402


def make_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def test_paused_admission_leaves_job_queued_without_running_it():
    conn = make_conn()
    queue = JobQueue(conn)
    job = Job.new("model-a", GenerationParams(prompt="a dog runs"))
    queue.enqueue(job)

    ran: list[str] = []

    async def run_job_fn(j):
        ran.append(j.id)

    scheduler = Scheduler(
        conn, lambda: Settings(), estimate_fn=lambda j: 1024,
        loaded_workers_fn=lambda: [], host_pressure_fn=lambda: 0.0,
        run_job_fn=run_job_fn, admission_paused_fn=lambda: True,
    )

    scheduler._tick()

    assert ran == []
    reloaded = queue.get(job.id)
    assert reloaded.state == JobState.QUEUED


def test_unpaused_admission_admits_and_runs_the_job():
    conn = make_conn()
    queue = JobQueue(conn)
    job = Job.new("model-a", GenerationParams(prompt="a dog runs"))
    queue.enqueue(job)

    ran: list[str] = []

    async def run_job_fn(j):
        ran.append(j.id)

    scheduler = Scheduler(
        conn, lambda: Settings(), estimate_fn=lambda j: 1024,
        loaded_workers_fn=lambda: [], host_pressure_fn=lambda: 0.0,
        run_job_fn=run_job_fn, admission_paused_fn=lambda: False,
    )

    async def drive():
        scheduler._tick()  # schedules _run_and_release() as a task
        await asyncio.sleep(0)  # let it run

    asyncio.run(drive())

    assert ran == [job.id]
