"""Bundled + installed runtime manifest registry (design doc §7.3 "入手経路")."""

from __future__ import annotations

from pathlib import Path

from moviebar.runtimes.manifest import RuntimeManifest, load_manifest_file

BUNDLED_REGISTRY_DIR = Path(__file__).resolve().parents[3] / "Runtimes" / "registry"
APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "MovieBar"
INSTALLED_REGISTRY_DIR = APP_SUPPORT_DIR / "runtimes" / "registry"


class Registry:
    def __init__(
        self,
        bundled_dir: Path = BUNDLED_REGISTRY_DIR,
        installed_dir: Path = INSTALLED_REGISTRY_DIR,
    ):
        self.bundled_dir = bundled_dir
        self.installed_dir = installed_dir

    def list_manifests(self) -> list[RuntimeManifest]:
        seen: dict[str, RuntimeManifest] = {}
        for d in (self.bundled_dir, self.installed_dir):
            if not d.exists():
                continue
            for path in sorted(d.glob("*.runtime.json")):
                try:
                    m = load_manifest_file(path)
                except Exception:
                    continue
                seen[m.id] = m  # installed_dir (scanned second) overrides bundled
        return list(seen.values())

    def get(self, runtime_id: str) -> RuntimeManifest | None:
        for m in self.list_manifests():
            if m.id == runtime_id:
                return m
        return None

    def is_bundled(self, runtime_id: str) -> bool:
        return any(p.stem.removesuffix(".runtime") == runtime_id for p in self.bundled_dir.glob("*.runtime.json"))

    def cache_installed(self, manifest: RuntimeManifest) -> Path:
        from moviebar.runtimes.manifest import dump_manifest

        path = self.installed_dir / f"{manifest.id}.runtime.json"
        dump_manifest(manifest, path)
        return path
