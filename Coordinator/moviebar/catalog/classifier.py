"""Model format / family classification (design doc §8.3).

Directory-based evaluation, cheapest-first:
1. moviebar.model.json (confidence 1.0)
2. runtime manifests' families[].detect conditions, scored by match count
3. Wan/LTX-specific heuristics
4. unknown
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from moviebar.runtimes.manifest import FamilySpec, RuntimeManifest


@dataclass
class ClassificationResult:
    family_id: str | None
    runtime_id: str | None
    confidence: float
    reason: str
    requires_conversion: bool = False
    modes: list[str] = field(default_factory=list)


def _eval_condition(model_dir: Path, cond: dict[str, Any]) -> bool:
    if "file_exists" in cond:
        return (model_dir / cond["file_exists"]).exists()
    if "json_path" in cond:
        file_part, _, key = cond["json_path"].partition(":")
        path = model_dir / file_part
        if not path.exists():
            return False
        try:
            data = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return False
        value = data.get(key)
        if "equals" in cond:
            return value == cond["equals"]
        return value is not None
    return False


def _match_family(model_dir: Path, family: FamilySpec) -> int | None:
    """Returns the number of matched conditions, or None if not all matched."""
    conditions = family.detect.all
    if not conditions:
        return None
    matched = sum(1 for c in conditions if _eval_condition(model_dir, c))
    return matched if matched == len(conditions) else None


def classify_from_model_json(model_dir: Path) -> ClassificationResult | None:
    path = model_dir / "moviebar.model.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    return ClassificationResult(
        family_id=data.get("family"),
        runtime_id=None,
        confidence=1.0,
        reason="moviebar.model.json",
        requires_conversion=data.get("requires_conversion", False),
        modes=data.get("modes", []),
    )


def classify_against_manifests(model_dir: Path, manifests: list[RuntimeManifest]) -> ClassificationResult | None:
    best: tuple[int, RuntimeManifest, FamilySpec] | None = None
    for manifest in manifests:
        for family in manifest.families:
            score = _match_family(model_dir, family)
            if score is not None and (best is None or score > best[0]):
                best = (score, manifest, family)
    if best is None:
        return None
    score, manifest, family = best
    max_possible = len(family.detect.all)
    confidence = min(1.0, score / max_possible) if max_possible else 0.0
    return ClassificationResult(
        family_id=family.id,
        runtime_id=manifest.id,
        confidence=confidence,
        reason=f"matched {score}/{max_possible} detect conditions for {manifest.id}:{family.id}",
        requires_conversion=_wan_needs_conversion(model_dir),
        modes=manifest.capabilities.modes,
    )


def _wan_needs_conversion(model_dir: Path) -> bool:
    """★ design doc §8.3 step 3: an unconverted PyTorch checkpoint is detected by
    the presence of the raw T5 .pth file (converted MLX models use .safetensors)."""
    return (model_dir / "models_t5_umt5-xxl-enc-bf16.pth").exists()


def classify_model(model_dir: Path, manifests: list[RuntimeManifest]) -> ClassificationResult:
    result = classify_from_model_json(model_dir)
    if result is not None:
        return result

    result = classify_against_manifests(model_dir, manifests)
    if result is not None:
        return result

    return ClassificationResult(
        family_id=None, runtime_id=None, confidence=0.0,
        reason="no moviebar.model.json and no manifest family matched", requires_conversion=False,
    )
