"""moviebar.api.management._deep_merge — PUT /api/v1/settings must only
replace the leaf keys a partial update actually specifies.

Regression test: this used to be a shallow `{**old, **body}` spread, so
`PUT /settings {"memory": {"totalBudgetBytes": X}}` (exactly what both
`moviebarctl config set memory.totalBudgetBytes X` and any partial GUI save
send) silently reset every *other* field under "memory" — perModel,
multiLoad, watchdog, defaultSessionCacheBytes — back to their Pydantic
defaults.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Coordinator"))

from moviebar.api.management import _deep_merge  # noqa: E402
from moviebar.settings import Settings  # noqa: E402


def test_deep_merge_preserves_sibling_fields():
    base = Settings().model_dump(mode="json")
    base["memory"]["multiLoad"]["enabled"] = True
    base["memory"]["multiLoad"]["maxModels"] = 3
    base["memory"]["defaultSessionCacheBytes"] = 7 * 1024**3

    patch = {"memory": {"totalBudgetBytes": 50_000_000_000}}
    merged = _deep_merge(base, patch)

    assert merged["memory"]["totalBudgetBytes"] == 50_000_000_000
    # siblings untouched by the patch must survive
    assert merged["memory"]["multiLoad"]["enabled"] is True
    assert merged["memory"]["multiLoad"]["maxModels"] == 3
    assert merged["memory"]["defaultSessionCacheBytes"] == 7 * 1024**3


def test_deep_merge_result_validates_as_settings():
    base = Settings().model_dump(mode="json")
    patch = {"general": {"guiLanguage": "ja"}}
    merged = _deep_merge(base, patch)
    settings = Settings.model_validate(merged)
    assert settings.general.guiLanguage == "ja"
    assert settings.general.outputDir == "~/Movies/MovieBar"  # untouched default preserved


def test_deep_merge_per_model_override_does_not_clobber_other_models():
    base = Settings().model_dump(mode="json")
    base["memory"]["perModel"] = {
        "model-a": {"maxBytes": 20 * 1024**3, "sessionCacheBytes": None, "wiredBytes": None},
        "model-b": {"maxBytes": 30 * 1024**3, "sessionCacheBytes": None, "wiredBytes": None},
    }
    patch = {"memory": {"perModel": {"model-a": {"maxBytes": 25 * 1024**3}}}}
    merged = _deep_merge(base, patch)

    assert merged["memory"]["perModel"]["model-a"]["maxBytes"] == 25 * 1024**3
    assert merged["memory"]["perModel"]["model-b"]["maxBytes"] == 30 * 1024**3
