"""Rule txt storage and model/family binding (design doc §12.3).

Binding priority: model_id exact match > family match > default.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "MovieBar"
RULES_DIR = APP_SUPPORT_DIR / "rules"
INDEX_PATH = RULES_DIR / "index.json"

MAX_RULE_BYTES = 32 * 1024


class RuleTooLargeError(Exception):
    pass


@dataclass
class Binding:
    match: dict[str, str]  # {"model_id": ...} or {"family": ...}
    rule: str


@dataclass
class RuleIndex:
    default: str = "generic-video"
    bindings: list[Binding] = field(default_factory=list)

    @classmethod
    def load(cls) -> "RuleIndex":
        if not INDEX_PATH.exists():
            return cls()
        data = json.loads(INDEX_PATH.read_text())
        return cls(
            default=data.get("default", "generic-video"),
            bindings=[Binding(**b) for b in data.get("bindings", [])],
        )

    def save(self) -> None:
        from moviebar.settings import atomic_write_json

        atomic_write_json(INDEX_PATH, {
            "schema": 1,
            "default": self.default,
            "bindings": [{"match": b.match, "rule": b.rule} for b in self.bindings],
        })

    def resolve(self, *, model_id: str | None, family: str | None) -> str:
        for b in self.bindings:
            if "model_id" in b.match and b.match["model_id"] == model_id:
                return b.rule
        for b in self.bindings:
            if "family" in b.match and b.match["family"] == family:
                return b.rule
        return self.default

    def bind(self, match: dict[str, str], rule: str) -> None:
        self.bindings = [b for b in self.bindings if b.match != match]
        self.bindings.append(Binding(match=match, rule=rule))
        self.save()


def save_rule(rule_id: str, content: str) -> None:
    data = content.encode("utf-8")
    if len(data) > MAX_RULE_BYTES:
        raise RuleTooLargeError(f"rule {rule_id!r} exceeds {MAX_RULE_BYTES} bytes")
    RULES_DIR.mkdir(parents=True, exist_ok=True)
    (RULES_DIR / f"{rule_id}.txt").write_text(content, encoding="utf-8")


def load_rule(rule_id: str) -> str:
    path = RULES_DIR / f"{rule_id}.txt"
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def delete_rule(rule_id: str) -> None:
    (RULES_DIR / f"{rule_id}.txt").unlink(missing_ok=True)


def list_rules() -> list[str]:
    if not RULES_DIR.exists():
        return []
    return sorted(p.stem for p in RULES_DIR.glob("*.txt"))
