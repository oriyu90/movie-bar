# HANDOFF — Session 1 → Session 2

引き継ぎは1回しかできない（設計書§22.5）。次セッションはこのファイルと
[movie-bar.md](movie-bar.md)（詳細な実測値・バグ修正の経緯）を必ず読んでから着手すること。

作成日: 2026-08-21。開発機: Apple Silicon (arm64) / macOS 26.4 / 96GB RAM。

---

## 1. 完了した Phase と、実際に動作確認したコマンド

### Phase 0（技術検証）— 完了

- `uv venv --python 3.12` + `mlx-video @ git+https://github.com/Blaizzy/mlx-video.git@87db56a5` のインストールに成功。
- `Wan-AI/Wan2.2-TI2V-5B`（実測34.2GB）をDL → `python -m mlx_video.models.wan_2.convert --quantize --bits 4 --group-size 64` で4bit変換（実測約1分、出力16GB）。
- CLI 1本生成（832×480/21フレーム/10ステップ）が64.3秒で完走。
- **Tier1成立性検証に合格**（同一プロセス内3回連続 `generate_video()` 呼び出し、メモ化HIT・
  `mx.get_active_memory()` 二重保持なし・`tqdm`フック進捗取得のすべて確認）。
- `mx.set_memory_limit()` の実機挙動確認（上限超過だけでは例外にならず、実RAM+swap枯渇時のみ発火）。

### Phase 1（コアバックエンド）— 完了

`Coordinator/moviebar/` 一式（settings/database/errors/runtimes/memory/jobs/workers/catalog/prompt/api/main.py）と
`Workers/`（common/adapters）を実装。実際にコマンドを実行して確認済み:

```bash
cd Coordinator
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e .
source .venv/bin/activate
python -m moviebar.main &          # UDS + TCP:11470 起動
moviebarctl status --json           # -> {"version": "0.1.0", "workers": [], ...}
```

### Phase 2（CLIとアダプタラダー）— 完了

- `moviebarctl` 全サブコマンド実装（`job watch` の SSE ストリーミング、
  `queue reorder`、`prompt rules list/add/rm/bind/test` を含む）。
- `Tests/` **34件、全パス**（`test_memory_admission.py` 15件・`test_surface_parity.py` 3件を含む、両方MUST）。

```bash
cd /path/to/movie-bar
Coordinator/.venv/bin/python -m pytest Tests/ -v
# => 34 passed
```

### ★ ワーカー End-to-End 実機検証 — 完了（設計書に無い追加達成）

以下のフルパスを実機で1本通した（出力は851KBのmp4、ユーザーに送付済み）:

```bash
# 1. Coordinator起動
cd Coordinator && source .venv/bin/activate && python -m moviebar.main &

# 2. ランタイム追加（同梱manifest）→ probe → 自動activate
curl -s -X POST --unix-socket ~/Library/"Application Support"/MovieBar/control/coordinator.sock \
  -H "Content-Type: application/json" \
  -d "$(python3 -c "import json; m=json.load(open('Runtimes/registry/mlx-video.runtime.json')); print(json.dumps({'manifest': m, 'url': m['source']['url']}))")" \
  http://coordinator/api/v1/runtimes
# => {"runtime_id":"mlx-video","slot_id":"...","probe":{"tier":1,...},"activated":true}

# 3. モデル追加（既存の変換済みディレクトリを再利用）
curl -s -X POST --unix-socket .../coordinator.sock -H "Content-Type: application/json" \
  -d '{"source": "/path/to/Wan2.2-TI2V-5B-mlx-q4", "as_model": true, "quantization": "q4", "memory_hint_bytes": 15032385536}' \
  http://coordinator/api/v1/models
# => {"model_id":"local_folder:...","family":"wan2.2-ti2v-5b","runtime_hint":"mlx-video","confidence":1.0,...}

# 4. モデル別メモリ上限を引き上げ（既定24GiBだとTi2V-5Bの推定30GB超で拒否されるため）
curl -s -X PUT .../models/{model_id}/memory -d '{"max": 34359738368, "cache": 2147483648}'

# 5. 生成ジョブ投入
curl -s -X POST .../generate -d '{"model_id":"...","mode":"t2v","prompt":"...","width":832,"height":480,"num_frames":21,"steps":10}'
# => {"job_id":"...","state":"queued"}  -> ポーリングで "succeeded" に到達、output.mp4 生成
```

---

## 2. Phase 0 実測値サマリ（詳細は movie-bar.md）

| 項目 | 実測値 |
|---|---|
| Wan2.2-TI2V-5B ダウンロードサイズ | **34.2GB**（設計書の想定10〜15GBより大） |
| 4bit変換所要時間 | 約1分（設計書の想定「数十分」より高速） |
| 変換後サイズ | 16GB（transformer q4 2.9GB + T5/VAE bf16のまま） |
| CLI 1本生成（832×480/21f/10step） | 64.3秒 |
| Tier1 実測（同一プロセス3回呼び出し） | active_memory 二重保持なし・weight load ~0秒に短縮 |
| **成立した Tier** | **Tier 1**（設計書§9.3の既定本命どおり。Tier0は不要と判断） |
| ワーカー実測ピークメモリ（generate 1本） | 39.3GB（`peak_bytes` フィールドで記録） |

---

## 3. 設計書からの逸脱点とその理由

1. **§7.3 manifest例の patch_targets が誤り** → 実際は `mlx_video.models.wan_2.generate:load_t5_encoder` /
   `load_wan_model` / `load_vae_decoder` / `load_vae_encoder`（`utils:load_safetensors`/`load_config`は存在しない）。
   `Runtimes/registry/mlx-video.runtime.json` と設計書本体を修正済み。
2. **§10.2層1（`mx.set_memory_limit`）は「実RAM枯渇時のみ発火」**であることを実機確認。
   大容量RAM機ではほぼバックストップとして機能せず、層2（admission）が実効的な強制手段。
3. **§10.2層3のスワップ判定は「絶対値」ではなく「増分（起動時ベースラインとの差）」で実装し直した**。
   設計書の文言（「スワップ増分が」）どおりに修正。絶対値のままだと、既に高スワップ状態の
   マシンで初回ロード直後にワーカーが強制退避されるバグになる。
4. `ltx-2-mlx`（dgrauet）は未検証。`Runtimes/registry/ltx-2-mlx.runtime.json` は
   `ref: "UNVERIFIED-PIN-BEFORE-USE"` のプレースホルダ。実装・配布前に必ず
   Phase0相当の検証（実コミットSHA・エントリポイント名の確認）が必要。

---

## 4. 未着手タスク一覧

### コード

- `Coordinator/moviebar/api/management.py`:
  - `cancel_job` は QUEUED/ADMITTED 状態のみ実装済み。RUNNING 状態のジョブを
    実際のワーカーへ `cancel` RPC転送する経路が未接続。
  - `PUT /api/v1/memory/budget` 等の設定変更が、稼働中の `WatchdogLoop` /
    `Scheduler` の `total_budget_bytes` 等に動的反映されない（プロセス起動時の値を保持したまま）。
- `Workers/adapters/mlx_video_wan.py` / `mlx_video_ltx2.py` / `ltx2_mlx_dgrauet.py`
  （Tier0実装）— Phase0でTier1が十分機能したため未着手（v1.1送り、設計書§25-1の既定判断どおり）。
- `Coordinator/moviebar/catalog/` の `resolver.py` は HF/local対応のみ実装。GitHub直リンクの
  ダウンロード・展開（tar/zip）は未実装。
- Keychain連携（`prompt/provider.py:_resolve_api_key` に TODO）— APIキーは平文設定を使う暫定実装。
- `moviebarctl runtime add <url>`（bare URL からの manifest 推定）は未実装（`501`を返す）。
  現状は `--manifest FILE` 経由のみ動作する。

### テスト（未通過・未作成）

- `Tests/contract/test_worker_protocol.py` — 未作成
- `Tests/contract/test_adapter_contract.py` — 未作成
- `Tests/contract/test_adapter_ladder.py` — 未作成
- `Tests/integration/test_coordinator_e2e.py` — 未作成（本HANDOFFの§1で実施した手動E2Eをコード化する）
- `Tests/fault/test_worker_crash.py` / `test_oom_paths.py` / `test_runtime_rollback.py` — 未作成
- `Tests/stub_adapter.py`（決定論的スタブ）— 未作成
- 現時点のテスト総数: **34件、全パス**（目標150件にはまだ遠い）

### 未着手フェーズ

- **Phase 3: GUI**（Swift/SwiftUI、`Sources/MovieBar/` は空ディレクトリのみ存在）
- **Phase 4: プロンプト書き換え拡張のGUI差分シート**（バックエンドは実装済み）
- **Phase 5: 配布品質**（LaunchAgent plist、`build-release.sh`、署名、DMG、README/LICENSE/CHANGELOG、website）

---

## 5. 次セッションの最初に実行すべきコマンド（環境再構築手順）

```bash
cd "/Users/user/places/Project/movie-barの開発"

# 1. Coordinatorのvenvと依存関係（既に.venvがあれば再作成不要）
cd Coordinator
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e .
uv pip install --python .venv/bin/python pytest
cd ..

# 2. テストが全部通ることを確認
Coordinator/.venv/bin/python -m pytest Tests/ -v

# 3. Coordinatorを起動して動作確認
cd Coordinator && source .venv/bin/activate
python -m moviebar.main &
moviebarctl status --json
```

Phase 0 で使った検証用モデル（4bit変換済み Wan2.2-TI2V-5B、16GB）は
`.phase0-validation/models/Wan2.2-TI2V-5B-mlx-q4/` に残してある
（`.gitignore` 対象、リポジトリには含まれない）。実機での生成テストに再利用できる。

---

## 6. 既知の落とし穴（実装中に踏んだもの。詳細は movie-bar.md）

1. ★ **UDS用とTCP用、2つの`uvicorn.Server`が同一`app`インスタンスを共有すると
   `startup`/`shutdown`イベントが2回発火する。** `app.state.coordinator` の存在チェックで
   冪等化しないと、2回目の初期化が1回目の状態を破壊する（DB接続closeなど）。
2. ★ **長寿命DB接続には `database.connect()`（with блок終了時にcommitする短命スクリプト用）
   ではなく `database.open_connection()`（autocommit）を使うこと。** 前者を使うと、
   ジョブがキューに積まれても他の接続やタスクから見えない状態になる。
3. ★ **ワーカーのハートビートは自動更新されない。** `WorkerSupervisor.heartbeat_loop()` を
   必ずバックグラウンドタスクとして起動しておかないと、`heartbeatTimeoutSec`（既定5秒）で
   ウォッチドッグが正常なワーカーを「ハング」と誤判定してkillする。
4. ★ **ウォッチドッグのスワップ判定は絶対値ではなく増分で。** 開発機に他プロセス由来の
   高スワップがあると、絶対値判定では初回ロード直後にワーカーが即座にevictされる。
5. **手動でワーカーをデバッグ起動したら、必ず `pkill -f "Workers/common/server.py"` で
   後始末すること。** オーファン化した複数ワーカープロセスが同時にMLX/Metalリソースを
   取り合い、正規のワーカーの接続が不可解に切断される（"worker connection closed"）。
6. `resident_call.py` の `arg_map_python` で渡される正規化パラメータのうち、
   `guidance` は `{"kind":"single","value":5.0}` 等のdict形式のままでは
   `mlx_video.generate_video(guide_scale=...)` に渡せない（`float | str` を期待）。
   アダプタ側で変換すること（`_normalize_guidance()` 参照）。
7. `mlx-video` の `generate.py` は `from .utils import load_t5_encoder, ...` のように
   関数を直接importしているため、Tier1のメモ化パッチは **importしたモジュール側**
   （`generate` モジュール）で行う必要がある。import元（`utils`モジュール）を
   書き換えても効果がない（Pythonの名前束縛の性質）。
