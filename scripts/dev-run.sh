#!/usr/bin/env bash
# Runs the Coordinator standalone for development — no GUI, no LaunchAgent
# registration (design doc §22.4 dev loop). Mirrors HANDOFF.md §5.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT/Coordinator"

if [[ ! -d .venv ]]; then
    echo "creating .venv (uv, Python 3.12)…"
    uv venv --python 3.12 .venv
    uv pip install --python .venv/bin/python -e .
fi

echo "starting Coordinator (Ctrl-C to stop)…"
exec .venv/bin/python -m moviebar.main
