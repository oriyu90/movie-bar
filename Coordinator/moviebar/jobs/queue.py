"""Persistent global FIFO job queue (design doc §11).

Backed by SQLite so `queued` jobs survive a Coordinator restart; `running`
jobs are demoted to `failed` on restart by database.init_db().
"""

from __future__ import annotations

import json
import sqlite3
import time

from moviebar.errors import MovieBarError
from moviebar.jobs.models import GenerationParams, Job, JobState


class DuplicateIdempotencyKeyError(MovieBarError):
    code = "MB_DUPLICATE_IDEMPOTENCY_KEY"
    http_status = 409


class JobQueue:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def enqueue(self, job: Job) -> Job:
        if job.idempotency_key:
            existing = self.find_by_idempotency_key(job.idempotency_key)
            if existing is not None:
                return existing
        max_order = self.conn.execute("SELECT MAX(queue_order) AS m FROM jobs").fetchone()["m"]
        job.queue_order = (max_order or 0) + 1
        self.conn.execute(
            """
            INSERT INTO jobs (id, state, queue_reason, model_id, runtime_id, slot_id,
                               params_json, idempotency_key, output_path, error_json,
                               created_at, updated_at, started_at, finished_at, queue_order)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                job.id, job.state.value, job.queue_reason, job.model_id, job.runtime_id, job.slot_id,
                json.dumps(job.params.to_dict()), job.idempotency_key, job.output_path,
                json.dumps(job.error) if job.error else None,
                job.created_at, job.updated_at, job.started_at, job.finished_at, job.queue_order,
            ),
        )
        return job

    def find_by_idempotency_key(self, key: str) -> Job | None:
        row = self.conn.execute("SELECT * FROM jobs WHERE idempotency_key = ?", (key,)).fetchone()
        return _row_to_job(row) if row else None

    def get(self, job_id: str) -> Job | None:
        row = self.conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _row_to_job(row) if row else None

    def list(self, state: JobState | None = None) -> list[Job]:
        if state is not None:
            rows = self.conn.execute(
                "SELECT * FROM jobs WHERE state = ? ORDER BY queue_order ASC", (state.value,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM jobs ORDER BY queue_order ASC").fetchall()
        return [_row_to_job(r) for r in rows]

    def next_queued(self) -> Job | None:
        row = self.conn.execute(
            "SELECT * FROM jobs WHERE state = 'queued' ORDER BY queue_order ASC LIMIT 1"
        ).fetchone()
        return _row_to_job(row) if row else None

    def save(self, job: Job) -> None:
        job.updated_at = time.time()
        self.conn.execute(
            """
            UPDATE jobs SET state=?, queue_reason=?, runtime_id=?, slot_id=?, output_path=?,
                            error_json=?, updated_at=?, started_at=?, finished_at=?, queue_order=?
            WHERE id=?
            """,
            (
                job.state.value, job.queue_reason, job.runtime_id, job.slot_id, job.output_path,
                json.dumps(job.error) if job.error else None,
                job.updated_at, job.started_at, job.finished_at, job.queue_order, job.id,
            ),
        )

    def reorder(self, ordered_job_ids: list[str]) -> None:
        for i, job_id in enumerate(ordered_job_ids):
            self.conn.execute("UPDATE jobs SET queue_order = ? WHERE id = ?", (i, job_id))

    def promote(self, job_id: str) -> None:
        min_order = self.conn.execute("SELECT MIN(queue_order) AS m FROM jobs WHERE state='queued'").fetchone()["m"]
        new_order = (min_order or 1) - 1
        self.conn.execute("UPDATE jobs SET queue_order = ? WHERE id = ?", (new_order, job_id))

    def delete(self, job_id: str) -> None:
        self.conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))


def _row_to_job(row: sqlite3.Row) -> Job:
    return Job(
        id=row["id"],
        model_id=row["model_id"],
        params=GenerationParams.from_dict(json.loads(row["params_json"])),
        state=JobState(row["state"]),
        queue_reason=row["queue_reason"],
        runtime_id=row["runtime_id"],
        slot_id=row["slot_id"],
        idempotency_key=row["idempotency_key"],
        output_path=row["output_path"],
        error=json.loads(row["error_json"]) if row["error_json"] else None,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        queue_order=row["queue_order"],
    )
