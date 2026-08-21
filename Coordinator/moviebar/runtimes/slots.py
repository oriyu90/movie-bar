"""Slot / active.json management (design doc §7.2, §7.7)."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from moviebar.settings import atomic_write_json

APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "MovieBar"
RUNTIMES_DIR = APP_SUPPORT_DIR / "runtimes"

MAX_SLOTS_PER_RUNTIME = 3


def runtime_dir(runtime_id: str) -> Path:
    return RUNTIMES_DIR / runtime_id


def slots_dir(runtime_id: str) -> Path:
    return runtime_dir(runtime_id) / "slots"


def slot_dir(runtime_id: str, slot_id: str) -> Path:
    return slots_dir(runtime_id) / slot_id


def active_json_path(runtime_id: str) -> Path:
    return runtime_dir(runtime_id) / "active.json"


@dataclass
class ActiveState:
    active_slot: str | None = None
    previous_slot: str | None = None
    switched_at: float | None = None
    verification: dict | None = None

    @classmethod
    def load(cls, runtime_id: str) -> "ActiveState":
        path = active_json_path(runtime_id)
        if not path.exists():
            return cls()
        data = json.loads(path.read_text())
        return cls(**data)

    def save(self, runtime_id: str) -> None:
        atomic_write_json(active_json_path(runtime_id), {
            "active_slot": self.active_slot,
            "previous_slot": self.previous_slot,
            "switched_at": self.switched_at,
            "verification": self.verification,
        })

    def activate(self, runtime_id: str, new_slot: str, verification: dict | None = None) -> None:
        self.previous_slot = self.active_slot
        self.active_slot = new_slot
        self.switched_at = time.time()
        self.verification = verification
        self.save(runtime_id)

    def rollback(self, runtime_id: str) -> str:
        if self.previous_slot is None:
            raise ValueError("no previous slot to roll back to")
        new_active, new_previous = self.previous_slot, self.active_slot
        self.active_slot, self.previous_slot = new_active, new_previous
        self.switched_at = time.time()
        self.save(runtime_id)
        return new_active


def list_slots(runtime_id: str) -> list[str]:
    d = slots_dir(runtime_id)
    if not d.exists():
        return []
    return sorted(p.name for p in d.iterdir() if p.is_dir())


def protected_slots(runtime_id: str) -> set[str]:
    """Active and previous slots MUST NOT be deleted (design doc §7.7)."""
    state = ActiveState.load(runtime_id)
    return {s for s in (state.active_slot, state.previous_slot) if s is not None}


def prune_slots(runtime_id: str, *, keep: int = MAX_SLOTS_PER_RUNTIME) -> list[str]:
    """Delete oldest slots beyond `keep`, never touching active/previous (§7.7)."""
    import shutil

    protected = protected_slots(runtime_id)
    all_slots = list_slots(runtime_id)
    deletable = [s for s in all_slots if s not in protected]
    deletable.sort(key=lambda s: (slot_dir(runtime_id, s)).stat().st_mtime)

    removed: list[str] = []
    while len(all_slots) - len(removed) > keep and deletable:
        victim = deletable.pop(0)
        shutil.rmtree(slot_dir(runtime_id, victim), ignore_errors=True)
        removed.append(victim)
    return removed
