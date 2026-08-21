# MovieBar

Version: 1.0.0

A macOS menu-bar app that runs local text-to-video / image-to-video generation
on Apple Silicon via [MLX](https://github.com/ml-explore/mlx), coordinating
whichever MLX video runtime you point it at (bundled: `mlx-video`, `ltx-2-mlx`)
without loading any of it into the menu-bar process itself.

Author: Yuki_Orita (折田悠希 / おりたゆうき)
Site: https://studio-rizi.pages.dev/ · X: https://x.com/InovateofRIZI · Discord: https://discord.gg/KbTAMnkvQz

日本語版は下にあります（[日本語](#moviebar-日本語)）。

## Install

Download `MovieBar-1.0.0.dmg` from the [Releases](../../releases) page, drag
`MovieBar.app` into `/Applications`, and launch it. It lives in the menu bar
only (no Dock icon) — click the icon to generate, manage models/runtimes, and
adjust memory budgets.

The DMG is ad-hoc signed (no Apple notarization yet — see `movie-bar.md`),
so the first launch needs right-click → Open instead of a double-click.

## Architecture

```
GUI (SwiftUI, MenuBarExtra)  ──UDS──▶  Coordinator (Python/FastAPI, LaunchAgent)
moviebarctl (CLI)            ──UDS──┘        │
                                              ├─ runtime manifests (Runtimes/registry)
                                              ├─ model catalog / memory admission
                                              └─ worker subprocesses (one per loaded model)
```

- **GUI and CLI are both plain clients of one management API** — no business
  logic lives in either (design doc §6.3). `Tests/contract/test_surface_parity.py`
  enforces this mechanically: every `/api/v1/*` endpoint must be reachable from
  both `moviebarctl` and `Sources/MovieBar/Services/CoordinatorClient.swift`.
- Memory is the core constraint this app manages: a configurable budget, a
  per-model override, an admission check before load, and a watchdog during
  generation (design doc §10). Exceeding it queues the job instead of letting
  macOS swap.
- Runtimes are pluggable: adding one from a URL installs it into its own venv
  and probes which "adapter tier" it can run at (resident weights vs.
  per-call subprocess) — see `Runtimes/registry/*.runtime.json`.

Full design: [設計書_v1.1.md](設計書_v1.1.md). Session handoff notes:
[HANDOFF.md](HANDOFF.md). Maintainer notes (not for end users):
[movie-bar.md](movie-bar.md).

## Development

```bash
# Coordinator (Python)
cd Coordinator
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e .
uv pip install --python .venv/bin/python pytest
cd ..
Coordinator/.venv/bin/python -m pytest Tests/ -v

# GUI (Swift)
swift build
swift run   # runs the menu-bar app from the command line

# CLI
Coordinator/.venv/bin/moviebarctl status --json
```

`scripts/dev-run.sh` starts just the Coordinator (no GUI) for backend-only work.
`scripts/build-release.sh` builds the release `.app` + DMG. See
`scripts/bump-version.sh` before cutting a release — one missed version string
(design doc §22.6) and the app refuses to start.

## License

MIT — see [LICENSE](LICENSE).

---

# MovieBar（日本語）

バージョン: 1.0.0

Apple Silicon 上でローカル完結のテキスト→動画・画像→動画生成を行う、
macOSのメニューバーアプリです。[MLX](https://github.com/ml-explore/mlx) 上で
動作する動画生成ランタイム（同梱: `mlx-video`, `ltx-2-mlx`）を、
メニューバー本体には一切ロードせずに調停します。

開発者: 折田悠希（おりたゆうき / Yuki_Orita）
サイト: https://studio-rizi.pages.dev/ · X: https://x.com/InovateofRIZI · Discord: https://discord.gg/KbTAMnkvQz

## インストール

[Releases](../../releases) から `MovieBar-1.0.0.dmg` をダウンロードし、
`MovieBar.app` を `/Applications` にドラッグして起動してください。
Dockアイコンは出ず、メニューバーにのみ常駐します。

このDMGは ad-hoc 署名のみです（Apple公証は未対応。詳細は `movie-bar.md`）。
初回起動はダブルクリックではなく、右クリック→「開く」で行ってください。

## 開発

上記「Development」セクションのコマンドをそのまま使えます（英語/日本語共通）。

## ライセンス

MIT — [LICENSE](LICENSE) を参照してください。
