"""Persisted model catalog (design doc §7.2 `models/catalog.json`, §8.4).

Minimal v1.0 store: enough to resolve a model_id back to a real path, family,
and pinned runtime for the load/generate path. Written atomically like config.json.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from moviebar.settings import atomic_write_json

APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "MovieBar"
CATALOG_PATH = APP_SUPPORT_DIR / "models" / "catalog.json"


@dataclass
class ModelEntry:
    model_id: str
    path: str
    source: str
    family: str | None
    runtime_hint: str | None
    quantization: str = "q4"
    requires_conversion: bool = False
    modes: list[str] = field(default_factory=list)
    display_name: str = ""
    pinned_runtime: str | None = None
    memory_hint_bytes: int | None = None


class ModelCatalog:
    def __init__(self, path: Path = CATALOG_PATH):
        self.path = path
        self._entries: dict[str, ModelEntry] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        data = json.loads(self.path.read_text())
        for e in data.get("models", []):
            entry = ModelEntry(**e)
            self._entries[entry.model_id] = entry

    def save(self) -> None:
        atomic_write_json(self.path, {"schema": 1, "models": [asdict(e) for e in self._entries.values()]})

    def upsert(self, entry: ModelEntry) -> None:
        self._entries[entry.model_id] = entry
        self.save()

    def get(self, model_id: str) -> ModelEntry | None:
        return self._entries.get(model_id)

    def list(self) -> list[ModelEntry]:
        return list(self._entries.values())

    def remove(self, model_id: str) -> None:
        self._entries.pop(model_id, None)
        self.save()

    def pin_runtime(self, model_id: str, runtime_id: str) -> None:
        entry = self._entries.get(model_id)
        if entry is None:
            raise KeyError(model_id)
        entry.pinned_runtime = runtime_id
        self.save()
