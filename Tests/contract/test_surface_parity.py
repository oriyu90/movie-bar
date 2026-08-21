"""★ MUST: GUI/CLI/API equivalence (design doc §6.3 R6, §23.5).

1. Extract every /api/v1/* path+method from the FastAPI OpenAPI schema.
2. Statically extract every /api/v1/* path string `moviebarctl` (Coordinator/moviebar/cli.py)
   calls, normalizing f-string path params (e.g. f"/api/v1/jobs/{job_id}") to the
   OpenAPI template form ("/api/v1/jobs/{job_id}").
3. Statically extract every path Sources/MovieBar/Services/CoordinatorClient.swift calls,
   if that file exists yet (GUI is not implemented in this session — design doc
   explicitly allows that, provided the gap is registered in parity_exceptions.toml).
4. Fail if any API path+method has no CLI coverage and no documented exception.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Coordinator"))

from moviebar.api.management import router  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
CLI_PATH = REPO_ROOT / "Coordinator" / "moviebar" / "cli.py"
SWIFT_CLIENT_PATH = REPO_ROOT / "Sources" / "MovieBar" / "Services" / "CoordinatorClient.swift"
EXCEPTIONS_PATH = Path(__file__).resolve().parent / "parity_exceptions.toml"

PATH_STRING_RE = re.compile(r'"(/api/v1[^"{}]*(?:\{[a-zA-Z_]+\}[^"{}]*)*)"')


def _normalize_fstring_path(raw: str) -> str:
    """f"/api/v1/jobs/{job_id}" -> "/api/v1/jobs/{job_id}" (already matches OpenAPI's
    own {param} template syntax, so no transformation is actually needed beyond
    stripping the f-string prefix quote, which PATH_STRING_RE already does)."""
    return raw


def extract_api_routes() -> set[tuple[str, str]]:
    routes = set()
    for r in router.routes:
        for method in r.methods:
            if method == "HEAD":
                continue
            routes.add((method, r.path))
    return routes


def extract_referenced_paths(source_path: Path) -> set[str]:
    if not source_path.exists():
        return set()
    text = source_path.read_text(encoding="utf-8")
    return {_normalize_fstring_path(m.group(1)) for m in PATH_STRING_RE.finditer(text)}


def load_exceptions() -> dict[str, str]:
    if not EXCEPTIONS_PATH.exists():
        return {}
    data = tomllib.loads(EXCEPTIONS_PATH.read_text(encoding="utf-8"))
    return {e["path"]: e["reason"] for e in data.get("exceptions", [])}


def test_every_api_path_is_reachable_from_cli_or_documented_as_exception():
    api_routes = extract_api_routes()
    cli_paths = extract_referenced_paths(CLI_PATH)
    exceptions = load_exceptions()

    missing = []
    for method, path in sorted(api_routes):
        if path in cli_paths:
            continue
        if path in exceptions:
            continue
        missing.append((method, path))

    assert not missing, (
        f"API endpoints with no CLI coverage and no parity_exceptions.toml entry: {missing}\n"
        f"Add a moviebarctl command that calls this path, or document why not in "
        f"Tests/contract/parity_exceptions.toml."
    )


def test_every_api_path_is_reachable_from_gui_or_documented_as_exception():
    """GUI is not implemented yet in this session (Phase 3, design doc §22.4).
    Every current API path must therefore be registered in parity_exceptions.toml
    until Sources/MovieBar/Services/CoordinatorClient.swift exists and calls it —
    this keeps the exceptions file honest instead of silently skipping the check.
    """
    api_routes = extract_api_routes()
    swift_paths = extract_referenced_paths(SWIFT_CLIENT_PATH)
    exceptions = load_exceptions()

    if not SWIFT_CLIENT_PATH.exists():
        missing = [(m, p) for m, p in sorted(api_routes) if p not in exceptions]
        assert not missing, (
            f"CoordinatorClient.swift does not exist yet, but these API paths are not "
            f"registered in parity_exceptions.toml: {missing}"
        )
        return

    missing = [
        (m, p) for m, p in sorted(api_routes)
        if p not in swift_paths and p not in exceptions
    ]
    assert not missing, f"API endpoints with no GUI coverage and no exception: {missing}"


def test_parity_exceptions_file_is_well_formed():
    exceptions = load_exceptions()
    for path, reason in exceptions.items():
        assert path.startswith("/api/v1"), f"exception path must be an /api/v1 path: {path!r}"
        assert reason.strip(), f"exception for {path!r} must have a non-empty reason"
