"""config.json schema, validation, and atomic read/write (design doc §16).

★ GUI / CLI MUST NOT write config.json directly — only the Coordinator does,
after validation, via `save_settings()`.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "MovieBar"
CONFIG_PATH = APP_SUPPORT_DIR / "config.json"

# Settings whose change requires a Coordinator restart to take effect.
RESTART_REQUIRED_KEYS = {"api.bind", "api.port"}


class GeneralSettings(BaseModel):
    launchAtLogin: bool = False
    keepServiceOnGuiQuit: bool = True
    guiLanguage: Literal["auto", "ja", "en"] = "auto"
    outputDir: str = "~/Movies/MovieBar"


class ApiSettings(BaseModel):
    enabled: bool = True
    bind: str = "127.0.0.1"
    port: int = 11470
    apiKeyRef: str | None = None
    corsOrigins: list[str] = Field(default_factory=list)


class RuntimesSettings(BaseModel):
    autoCheckIntervalDays: int = 7
    autoInstall: bool = False
    allowUnsignedManifest: bool = False
    keepSlots: int = 3


class ModelsSettings(BaseModel):
    hfCacheScan: bool = True
    customFolders: list[str] = Field(default_factory=list)
    autoSelectRuntime: bool = True
    defaultQuantizationPreference: list[str] = Field(default_factory=lambda: ["q4", "q8", "bf16"])


class PerModelMemory(BaseModel):
    maxBytes: int | None = None
    sessionCacheBytes: int | None = None
    wiredBytes: int | None = None


class MultiLoadSettings(BaseModel):
    enabled: bool = False
    budgetBytes: int = 42_949_672_960  # 40 GiB
    maxModels: int = 2


class WatchdogSettings(BaseModel):
    softPressureRatio: float = 0.85
    hardPressureRatio: float = 0.95
    swapAbortMB: int = 2048
    heartbeatTimeoutSec: int = 5


class MemorySettings(BaseModel):
    totalBudgetBytes: int = 48_318_382_080  # 45 GiB
    defaultPerModelMaxBytes: int = 25_769_803_776  # 24 GiB
    defaultSessionCacheBytes: int = 4_294_967_296  # 4 GiB
    defaultWiredBytes: int = 0
    idleUnloadSeconds: int = 0
    perModel: dict[str, PerModelMemory] = Field(default_factory=dict)
    multiLoad: MultiLoadSettings = Field(default_factory=MultiLoadSettings)
    watchdog: WatchdogSettings = Field(default_factory=WatchdogSettings)


class GenerationSettings(BaseModel):
    defaultFps: int = 24
    totalTimeoutSec: int = 5400
    keepFramesOnFailure: bool = False
    maxConcurrentJobs: int = 1  # v1.0 fixed at 1


class PromptProviderSettings(BaseModel):
    baseUrl: str = "http://127.0.0.1:11435/v1"
    apiKeyRef: str | None = None
    model: str = ""
    timeoutSec: int = 60
    maxTokens: int = 800
    temperature: float = 0.3


class PromptRewriterSettings(BaseModel):
    enabled: bool = False
    provider: PromptProviderSettings = Field(default_factory=PromptProviderSettings)
    mode: Literal["suggest", "auto"] = "suggest"
    applyTo: list[str] = Field(default_factory=lambda: ["prompt", "negative_prompt"])
    failurePolicy: Literal["passthrough", "block"] = "passthrough"


class ExtensionsSettings(BaseModel):
    promptRewriter: PromptRewriterSettings = Field(default_factory=PromptRewriterSettings)


class SecuritySettings(BaseModel):
    allowRemoteImageUrls: bool = False
    allowDirectUrlModels: bool = False


class LoggingSettings(BaseModel):
    level: str = "info"
    retainDays: int = 14
    redactPrompts: bool = False


class Settings(BaseModel):
    schemaVersion: int = 1
    general: GeneralSettings = Field(default_factory=GeneralSettings)
    api: ApiSettings = Field(default_factory=ApiSettings)
    runtimes: RuntimesSettings = Field(default_factory=RuntimesSettings)
    models: ModelsSettings = Field(default_factory=ModelsSettings)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    generation: GenerationSettings = Field(default_factory=GenerationSettings)
    extensions: ExtensionsSettings = Field(default_factory=ExtensionsSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)


def atomic_write_json(path: Path, data: dict) -> None:
    """Write JSON to `path` atomically via temp file + rename (design doc §7.2)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def load_settings(path: Path = CONFIG_PATH) -> Settings:
    if not path.exists():
        settings = Settings()
        save_settings(settings, path)
        return settings
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    return Settings.model_validate(raw)


def save_settings(settings: Settings, path: Path = CONFIG_PATH) -> None:
    atomic_write_json(path, settings.model_dump(mode="json"))


def diff_restart_required(old: Settings, new: Settings) -> bool:
    """Return True if any RESTART_REQUIRED_KEYS field changed between old and new."""
    if old.api.bind != new.api.bind:
        return True
    if old.api.port != new.api.port:
        return True
    return False
