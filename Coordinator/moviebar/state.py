"""Single shared state object for the Coordinator process (design doc §6).

Everything mutable that multiple API handlers, the scheduler, and the
watchdog need to see lives here, behind one lock, so there is exactly one
source of truth for "what is loaded / running right now."
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from moviebar.api.sse import JobEventBus
from moviebar.catalog.store import ModelCatalog
from moviebar.jobs.queue import JobQueue
from moviebar.jobs.scheduler import Scheduler
from moviebar.runtimes.registry import Registry
from moviebar.settings import Settings
from moviebar.workers.supervisor import WorkerSupervisor

APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "MovieBar"


@dataclass
class CoordinatorState:
    settings: Settings
    conn: sqlite3.Connection
    registry: Registry
    supervisor: WorkerSupervisor
    queue: JobQueue
    catalog: ModelCatalog = field(default_factory=ModelCatalog)
    event_bus: JobEventBus = field(default_factory=JobEventBus)
    scheduler: Scheduler | None = None
    admission_paused: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def pause_admission(self) -> None:
        self.admission_paused = True

    def resume_admission(self) -> None:
        self.admission_paused = False
