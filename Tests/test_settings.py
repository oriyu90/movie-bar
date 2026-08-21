"""Settings load/save/atomic-write tests (design doc §7.2, §16)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Coordinator"))

from moviebar.settings import Settings, diff_restart_required, load_settings, save_settings  # noqa: E402


def test_default_settings_match_design_doc_defaults():
    s = Settings()
    assert s.memory.totalBudgetBytes == 48_318_382_080
    assert s.memory.defaultPerModelMaxBytes == 25_769_803_776
    assert s.memory.defaultSessionCacheBytes == 4_294_967_296
    assert s.memory.multiLoad.enabled is False
    assert s.generation.maxConcurrentJobs == 1


def test_save_and_load_roundtrip(tmp_path):
    path = tmp_path / "config.json"
    s = Settings()
    s.memory.totalBudgetBytes = 99
    save_settings(s, path)
    loaded = load_settings(path)
    assert loaded.memory.totalBudgetBytes == 99


def test_missing_config_creates_defaults(tmp_path):
    path = tmp_path / "config.json"
    assert not path.exists()
    s = load_settings(path)
    assert path.exists()
    assert s.schemaVersion == 1


def test_restart_required_only_for_api_bind_and_port():
    old = Settings()
    new = old.model_copy(deep=True)
    assert diff_restart_required(old, new) is False

    new.api.port = 12345
    assert diff_restart_required(old, new) is True

    new2 = old.model_copy(deep=True)
    new2.general.launchAtLogin = True
    assert diff_restart_required(old, new2) is False
