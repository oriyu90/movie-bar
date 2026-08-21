"""SQLite schema and migrations (design doc §6, §10.3, §11).

Stores jobs, queue state, memory observations, and runtime/model history.
Settings themselves stay in config.json (§7.2); this file only owns state
that benefits from relational queries or that must survive as an audit trail.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "MovieBar"
DB_PATH = APP_SUPPORT_DIR / "state.sqlite3"

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    state TEXT NOT NULL,               -- queued|admitted|loading|running|finalizing|succeeded|failed|canceled
    queue_reason TEXT,
    model_id TEXT NOT NULL,
    runtime_id TEXT,
    slot_id TEXT,
    params_json TEXT NOT NULL,
    idempotency_key TEXT,
    output_path TEXT,
    error_json TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    queue_order INTEGER
);

CREATE INDEX IF NOT EXISTS idx_jobs_state ON jobs(state);
CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_idempotency
    ON jobs(idempotency_key) WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS memory_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model_id TEXT NOT NULL,
    runtime_slot TEXT NOT NULL,
    tier INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    num_frames INTEGER NOT NULL,
    steps INTEGER NOT NULL,
    peak_bytes INTEGER NOT NULL,
    observed_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memobs_model ON memory_observations(model_id);

CREATE TABLE IF NOT EXISTS runtime_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    runtime_id TEXT NOT NULL,
    event TEXT NOT NULL,               -- staged|activated|rolled_back|failed|removed
    slot_id TEXT,
    detail_json TEXT,
    occurred_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS model_selection_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model_id TEXT NOT NULL,
    runtime_id TEXT NOT NULL,
    slot_id TEXT NOT NULL,
    success INTEGER NOT NULL,
    occurred_at REAL NOT NULL
);
"""


def open_connection(db_path: Path = DB_PATH) -> sqlite3.Connection:
    """Long-lived autocommit connection for the Coordinator process's whole lifetime.

    ★ Unlike `connect()` below (a short-lived, commit-on-exit contextmanager
    meant for scripts/tests), this connection commits every statement
    immediately (isolation_level=None) so concurrent readers — including the
    scheduler loop and sqlite3 CLI inspection — see writes right away instead
    of them sitting in one giant open transaction for the app's lifetime.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def connect(db_path: Path = DB_PATH):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path = DB_PATH) -> None:
    with connect(db_path) as conn:
        conn.executescript(_SCHEMA)
        row = conn.execute("SELECT value FROM schema_meta WHERE key = 'version'").fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO schema_meta(key, value) VALUES ('version', ?)",
                (str(SCHEMA_VERSION),),
            )
        # Any running job from a previous process is stale on restart (design doc §11).
        conn.execute(
            "UPDATE jobs SET state = 'failed', updated_at = strftime('%s','now') "
            "WHERE state IN ('admitted', 'loading', 'running', 'finalizing')"
        )
