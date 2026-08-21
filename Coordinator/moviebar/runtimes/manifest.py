"""moviebar.runtime.json (schema 1) parser and validator (design doc §7.3)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

RUNTIME_ID_RE = re.compile(r"^[a-z0-9-]{1,32}$")


class SourceSpec(BaseModel):
    type: Literal["git", "pypi", "local"]
    url: str
    ref: str | None = None
    ref_kind: Literal["commit", "tag", "version"] | None = None


class InstallSpec(BaseModel):
    method: Literal["uv-pip"] = "uv-pip"
    spec: str
    extra_requirements: list[str] = Field(default_factory=list)
    convert_requirements: list[str] = Field(default_factory=list)


class AdapterSpec(BaseModel):
    kind: Literal["native", "resident_call", "cli"]
    module: str | None = None
    callable: str | None = None
    patch_targets: dict[str, list[str]] = Field(default_factory=dict)
    arg_map_python: dict[str, str] = Field(default_factory=dict)
    # Tier 3 (cli) fields
    entry: list[str] | None = None
    arg_map: dict[str, list[str]] = Field(default_factory=dict)
    progress: dict[str, Any] | None = None
    env: dict[str, str] = Field(default_factory=dict)
    exit_ok: list[int] = Field(default_factory=lambda: [0])
    fallback: list[str] = Field(default_factory=list)
    min_adapter_api: int = 1


class CapabilitiesSpec(BaseModel):
    resident_load: bool = False
    modes: list[str] = Field(default_factory=list)
    streaming_progress: bool = False
    cancel: Literal["step", "process", "none"] = "none"
    lora: bool = False
    audio: bool = False
    quantization: list[str] = Field(default_factory=list)


class DetectRule(BaseModel):
    all: list[dict[str, Any]] = Field(default_factory=list)


class FamilyConstraints(BaseModel):
    frames_formula: str = "4n+1"
    size_multiple: int = 16
    preferred_sizes: list[list[int]] = Field(default_factory=list)


class FamilySpec(BaseModel):
    id: str
    display_name: str
    detect: DetectRule
    constraints: FamilyConstraints = Field(default_factory=FamilyConstraints)
    defaults: dict[str, Any] = Field(default_factory=dict)
    memory_hint_bytes: dict[str, int] = Field(default_factory=dict)


class RuntimeManifest(BaseModel):
    schema_: int = Field(alias="schema")
    id: str
    display_name: str
    homepage: str = ""
    license: str = ""
    source: SourceSpec
    python: str = ">=3.11,<3.14"
    install: InstallSpec
    adapter: AdapterSpec
    capabilities: CapabilitiesSpec = Field(default_factory=CapabilitiesSpec)
    families: list[FamilySpec] = Field(default_factory=list)

    model_config = {"populate_by_name": True}

    @field_validator("id")
    @classmethod
    def _validate_id(cls, v: str) -> str:
        if not RUNTIME_ID_RE.match(v):
            raise ValueError(f"runtime id {v!r} must match [a-z0-9-]{{1,32}}")
        return v

    @field_validator("schema_")
    @classmethod
    def _validate_schema(cls, v: int) -> int:
        if v != 1:
            raise ValueError(f"unsupported manifest schema {v}, expected 1")
        return v


def parse_manifest(data: dict[str, Any]) -> RuntimeManifest:
    return RuntimeManifest.model_validate(data)


def load_manifest_file(path: Path) -> RuntimeManifest:
    with open(path, encoding="utf-8") as f:
        return parse_manifest(json.load(f))


def dump_manifest(manifest: RuntimeManifest, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest.model_dump(mode="json", by_alias=True), f, indent=2, ensure_ascii=False)
