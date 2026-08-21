# MovieBar 保守メモ（非公開）

このファイルは共通ルール6に基づく非公開の保守メモ。公開サイトには載せない。

## Phase 0 実機検証結果（2026-08-20〜21 実施）

開発機: Apple Silicon (arm64) / macOS 26.4 / 96GB RAM。設計書の想定(45GB環境)より潤沢。

### 1. mlx-video インストール

- `mlx-video @ git+https://github.com/Blaizzy/mlx-video.git@87db56a5` を `uv venv --python 3.12` 上に正常インストール。
- 実際にインストールされた `mlx` は **0.32.1**（設計書記載の `mlx>=0.22.0` 要件は満たすが、開発時点の最新は0.32系）。
- `mlx_video/__init__.py` の公開シンボルは設計書の記載と一致（`LTXModel`/`WanModel`/`load_config`/`load_safetensors` 等）。

### 2. ★ 重要な差異: Tier1 の patch_targets が設計書の記載と異なる

設計書 §7.3 の manifest 例は `mlx_video.models.wan_2.utils:load_safetensors` /
`load_config` を patch_targets としていたが、**実際の `utils.py` にはこれらの関数は存在しない**。

実際に `generate.py` が使っているのは:

```python
from mlx_video.models.wan_2.utils import (
    encode_text, load_t5_encoder, load_vae_decoder, load_vae_encoder, load_wan_model,
)
```

- ★ さらに重要: これらは `from ... import ...` で `generate.py` の名前空間に**値としてコピー**されているため、
  パッチは `mlx_video.models.wan_2.utils.load_wan_model` ではなく
  **`mlx_video.models.wan_2.generate.load_wan_model` 側を書き換えないと効果がない**（Python の名前束縛の性質）。
- `Runtimes/registry/mlx-video.runtime.json` は本セッションで正しい patch_targets に修正済み:
  `mlx_video.models.wan_2.generate:load_t5_encoder` / `:load_wan_model` /
  `:load_vae_decoder` / `:load_vae_encoder`。
- **今後 manifest を書く際の教訓**: patch_targets は「関数が定義されているモジュール」ではなく
  「呼び出し側が import した先のモジュール」を指定すること。probe.py 実装時にこの前提で実装済み。

### 3. Wan2.2-TI2V-5B ダウンロード・変換の実測

- HF `Wan-AI/Wan2.2-TI2V-5B` の実サイズは **34.2GB**（設計書執筆時の見積り 10〜15GB より大幅に大きい。
  内訳: diffusion_pytorch_model ×3 ≈19.8GB、T5エンコーダ(bf16) ≈11.4GB、VAE ≈2.8GB）。
  → §3.3 の表に実測値として追記が必要（本書末尾の「設計書への反映」参照）。
- 4bit量子化変換（`--quantize --bits 4 --group-size 64`）は **約1分で完了**（想定は「数十分」だったが実際は極めて高速）。
  変換後サイズ: **16GB**（transformer q4 ≈2.9GB + T5エンコーダ bf16のまま ≈11.3GB + VAE bf16のまま ≈2.8GB）。
  → 設計書§3.4の「Wan2.2 TI2V-5B q4 + T5 bf16 ≈14GB」という見積りとほぼ一致（実測 active memory 27.89GB は
    「重み16GB + activation/中間バッファ」を含む値であり、常駐重みだけなら見積りに近い）。

### 4. CLI 生成の実測（832×480 / 21フレーム / 10ステップ）

| 実行 | T5エンコード | モデルロード | 拡散 | VAEデコード | 合計 |
|---|---|---|---|---|---|
| CLI 1回目 | 11.3s | 0.1s | 30.5s | 21.0s | 64.3s |
| CLI 2回目（別プロセス、ページキャッシュ温） | 5.0s | 0.5s | 28.3s | 17.5s | 51.8s |

- CLIを毎回起動する構成（Tier3相当）でも、OSページキャッシュが温まっていれば
  重みロード自体は既に非常に速い（0.1〜0.5s）。設計書§9.3.0の「都度CLI実行=重みロード5〜15秒」という
  見積りより大幅に高速（quantized 16GBモデル + mmap のため）。
- 2回目の「拡散以外の合計」= 5.0+0.5+17.5 = 23.0s。設計書§22.1手順4の基準「15秒未満ならTier0不要」には
  該当しないが、これは**別プロセス起動**のケースであり、Tier1（同一プロセス常駐）の実測（下記5）で
  さらに改善することを確認済み。

### 5. ★ Tier1 成立性検証（最重要項目・design §22.1手順5）

同一Pythonプロセス内で `generate_video()` を3回連続で呼び出し、`load_t5_encoder` /
`load_wan_model` / `load_vae_decoder` / `load_vae_encoder` をメモ化パッチし、`tqdm` もフックした。

**結果（すべて合格）**:

- a) 3回とも正常に完走（内部の `gc.collect()`/`mx.clear_cache()` 後も再入可能）。**PASS**
- b) 2回目以降、対象4関数はすべて `HIT`（キャッシュから返却）を確認。ロード時間はほぼ0秒に短縮。**PASS**
- c) `mx.get_active_memory()` は call1後・call2後ともに **27.890GB で完全に同一** — 二重保持なし。**PASS**
- d) `tqdm` フックで10ステップ分の進捗イベントを正しく取得（`(desc, current, total)`）。**PASS**

**タイミング傾向**（同一プロンプトを使った再検証、call1→call2→call3で単調減少を確認）:

```
call1: T5=?  denoise=?  vae=?   合計 53.13s
call2: (別プロンプト)            合計 50.56s
call3: (call1と同一プロンプト)   T5=4.3s denoise=28.4s vae=9.6s  合計 42.7s
```

※ 別セッションの1回目の試行では call2 のT5エンコードが 24.0s に一時的に悪化する現象が観測されたが、
  再実行では観測されず、システム負荷（バックグラウンドの34GBダウンロード等）によるノイズと判断。
  **本番運用では、ワーカープロセスは生成専用でバックグラウンドI/Oと共存しないため、この種の変動は起きにくい想定。**
  ただし将来 Tests/contract/test_adapter_ladder.py 等で複数回実測して分散を確認することを推奨。

**結論（設計書§22.1の判定基準に基づく）**:

- a) が成立 → Tier2へのスキップは不要。
- b) も成立（メモ化が機能する）→ **Tier1で確定**。Tier0（自前パイプライン実装）は不要、v1.1送りでよい
  （設計書§25-1の既定判断のとおり）。
- Wan2.2-TI2V-5B / mlx-video@87db56a5 の組み合わせでは **Tier1が実用上妥当な既定** であることを実機で確認した。

### 6. MLX メモリ制御 API の実測

- `mx.set_memory_limit(64MB)` を設定した状態で `mx.random.normal((4096,4096,20))`（約1.3GB相当）を
  確保しても **例外は発生しなかった**（`active_memory` は 1.3GB のまま増加）。
- `mx.set_memory_limit` の docstring を確認したところ、「上限を超えてもRAM(+swap)に余裕があれば
  例外にならない」という仕様が明記されており、設計書§3.5・§10.2の記述と整合する。
- ★ **実装上の含意**: 96GBのような大容量RAM環境では、`mx.set_memory_limit` は
  「実RAM枯渇時の最終防波堤」としてほぼ発火しない。**R8（モデル別メモリ上限)の実効的な強制は
  Coordinatorのアドミッション制御（層2 / `moviebar/memory/admission.py`）が担う**という設計方針が
  実機でも裏付けられた。第1層（MLX API）はあくまでバックストップであり、単体でのテストで
  「小さいlimitを設定 → 即例外」を期待するテストケースは書かないこと（実RAM圧迫を伴わない限り発火しない）。

### 7. 未実施（時間・スコープの都合で今回はスキップ）

- Tier0成立性検証（`WanModel`等を直接使った自前パイプライン）: design §22.1手順6「時間が余った場合のみ」に該当。
  Tier1が十分機能したため v1.1 送りと判断（design §25-1の既定判断どおり）。
- `ltx-2-mlx`（dgrauet）の実機検証: 未実施。`Runtimes/registry/ltx-2-mlx.runtime.json` は
  設計書の記述のみに基づくプレースホルダ（`ref: "UNVERIFIED-PIN-BEFORE-USE"`）。
  **実装・配布前に必ず同様のPhase0検証を行い、真のcommit SHAとエントリポイント名を確認すること。**
- I2V・LoRA・キャンセルの実機検証は未実施。

---

## Phase 1 バックエンド実装状況（本セッションで着手）

`Coordinator/moviebar/` と `Workers/` の骨格・コアロジックを実装済み:

- `settings.py`（config.jsonスキーマ・原子的書き込み）, `database.py`（SQLiteスキーマ）, `errors.py`（MB_*）
- `runtimes/manifest.py`（schema1パーサ）, `registry.py`, `slots.py`, `installer.py`（uv経由）, `probe.py`, `selector.py`
- `memory/estimator.py`（§10.3）, `admission.py`（§10.2層2・要件の中核）, `watchdog.py`（§10.2層3）
- `jobs/models.py`, `queue.py`（永続FIFO）
- `workers/protocol.py`, `transport.py`（UDSフレーミング）, `supervisor.py`（孤児回収・再起動）
- `Workers/common/`: `server.py`（ワーカー本体イベントループ）, `memory_guard.py`, `progress.py`, `protocol.py`
- `Workers/adapters/`: `base.py`, `ladder.py`, `resident_call.py`（Tier1/2, Phase0で確認した正しいpatch_targets反映済み）,
  `cli_generic.py`（Tier3）, `memo.py`, `tqdm_hook.py`

### 追記（同セッション continuation で完了）

以下も実装・実機動作確認済み（`python -m moviebar.main` を起動し、`moviebarctl` からUDS経由で
`status`/`generate`/`job list`/`memory show`/`config get` 等を実行して疎通確認済み）:

- `Coordinator/moviebar/main.py`（FastAPI app, UDS+TCP二重リスナ）✅ 起動確認済み
- `Coordinator/moviebar/cli.py`（`moviebarctl`, typer製）✅ 動作確認済み（終了コードマッピング含む）
- `Coordinator/moviebar/api/management.py`（§14.1の主要エンドポイント）✅
- `Coordinator/moviebar/api/generate_public.py`（§14.2 公開API、APIキー検証含む）✅
- `Coordinator/moviebar/api/sse.py`（JobEventBus, SSE配信）✅
- `Coordinator/moviebar/api/images.py`（SSRF対策・i2v画像検証）✅
- `Coordinator/moviebar/catalog/resolver.py`（HF/GitHub/local判定、SSRF防止、正規化ID）✅
- `Coordinator/moviebar/catalog/classifier.py`（§8.3形式判定）✅
- `Coordinator/moviebar/catalog/converter.py`（変換ジョブ、Phase0実測値で見積り式を較正済み）✅
- `Coordinator/moviebar/jobs/scheduler.py`（§11再評価ループ）✅
- `Coordinator/moviebar/prompt/rewriter.py` / `rulebook.py` / `provider.py`（§12一式）✅
  - ★ Keychain連携は未実装（`provider.py:_resolve_api_key`にTODO）。GUI実装時に着手。
- `Tests/test_memory_admission.py`（§23.4・§24 MUST、15件、**全パス**）✅
- `Tests/test_core.py`（frames/size validator、ジョブ状態機械、6件）✅
- `Tests/test_settings.py`（config.json ロード/セーブ/restart_required、4件）✅
  - 現時点で **Tests/ 合計25件、全パス**。目標150件にはまだ遠い。

### End-to-Endワイヤリング中に発見・修正したバグ（2026-08-21）

実際にCoordinator起動→ランタイムインストール→モデル追加→生成ジョブ投入という
フルパスを実機で通す過程で、以下の実装バグを発見・修正した。ユニットテストだけでは
決して見つからない類のバグで、実機E2Eの価値を裏付けている。

1. **FastAPI startup/shutdownイベントの二重発火**（`main.py`）:
   UDS用とTCP用の2つの`uvicorn.Server`が同一`app`インスタンスを共有していたため、
   `@app.on_event("startup")`が2回発火し、2つ目の初期化が1つ目の`CoordinatorState`を
   上書き。結果としてSQLite接続が閉じられ`sqlite3.ProgrammingError`が発生していた。
   → `app.state.coordinator`の存在チェックによる冪等化ガードで解決。
2. **長寿命DB接続がコミットされない**（`database.py`）: `connect()`は
   「with блок終了時にまとめてcommit」という短命スクリプト向けの設計だったが、
   Coordinatorのプロセス全体で保持する接続にそのまま使ってしまい、
   ジョブがキューに積まれても他の接続（`sqlite3`コマンド等）や別タスクから
   見えない状態になっていた。→ `open_connection()`（`isolation_level=None`の
   自動コミット接続）を新設し、長寿命接続はこちらを使うよう分離。
3. **ウォッチドッグのハートビート未更新でワーカーが即座に強制終了される**
   （`workers/supervisor.py`）: `last_heartbeat_at`をワーカー起動時に1回設定するだけで、
   その後更新する仕組みがなかった。既定の`heartbeatTimeoutSec=5`秒を過ぎると
   ウォッチドッグが「ハング」とみなしてワーカーをkillしていた。
   → `WorkerSupervisor.heartbeat_loop()`（1秒周期で`stats`をping）を追加。
4. **★ ウォッチドッグのスワップ判定が「増分」ではなく「絶対値」だった**
   （`memory/watchdog.py`）: 設計書§10.2は「スワップ**増分**がswapAbortMB超」と
   明記しているが、実装は`sysctl vm.swapusage`の絶対値をそのまま比較していた。
   開発機は他プロセス由来で常時30GB超のスワップが存在しており、
   既定`swapAbortMB=2048`(2GB)を常時超過 → **ワーカーロード直後に問答無用でEVICT**
   されるバグとなっていた。実機でなければ絶対に踏まなかった類のバグ。
   → `WatchdogLoop`起動時にスワップ使用量をbaselineとして記録し、
   `evaluate()`は`swap_used_mb - baseline`のdeltaで判定するよう修正。
5. **正規化された`guidance`パラメータ（dict形式）がアダプタで未変換のまま渡っていた**
   （`Workers/adapters/resident_call.py`）: §9.2の正規化パラメータは
   `{"kind":"single","value":5.0}`のようなdictだが、`mlx_video.generate_video()`は
   `guide_scale: str | float | tuple`を期待する。dictをそのまま渡すと
   ワーカー内部で`TypeError`（'<=' not supported between 'dict' and 'float'）。
   → `_normalize_guidance()`を追加し、single→float、dual→"low,high"文字列に変換。

### ★ End-to-End成功（2026-08-21）

上記5件の修正後、**Coordinator起動 → `mlx-video`ランタイムのURL追加・probe・自動アクティベート →
モデルのローカル追加・分類 → メモリ予算設定 → `generate`ジョブ投入 → スケジューラ admission →
WorkerSupervisorによるワーカー起動 → configure_memory→load→generate → mp4出力 → `succeeded`**
という設計書の全パスが実機で通ることを確認した（`output.mp4`、851KB、ISO Media/MP4）。

デバッグの最終段階で「worker connection closed」が断続的に再現した根本原因は、
**手動デバッグ中に自分で起動して放置していたワーカープロセスが複数オーファン化し、
同一Metal/メモリリソースを取り合っていたこと**だった（コード側のバグではなく、
検証作業中の後片付け漏れ）。3プロセス分のWan2.2重み（各14〜28GB相当）が同時に
常駐しようとして機材を圧迫していた。★ **今後、手動でワーカーを起動してデバッグする際は
必ず `pkill -f "Workers/common/server.py"` で確実に後片付けすること。**

なお、上記4番目の「スワップ増分 vs 絶対値」の修正自体は正しいバグ修正であり、
今回の最終原因ではなかったが、それとは独立に必要な修正だった
（この開発機は他プロセス由来で常時30GB超のスワップがあり、絶対値判定のままでは
どのみち初回admissionから機能しなかった）。

**教訓**: ユニットテスト（admission等）だけでは発見できないクラスのバグが
実機E2Eで4件見つかった。特に3・4はこの開発機（他プロセスでスワップ・メモリ使用量が
高い状態）でなければ再現しなかった可能性が高く、**「45GB環境を想定したデフォルト値」が
実際の運用環境（他アプリ多数起動中など）でどう振る舞うかは、単体テストのモックだけでは
検証しきれない**ことを示している。次セッションでも、コードを書いたら早めに実機で
一度通しておくことを強く推奨する。

### 未着手（次セッションへの引き継ぎ事項）

**★ ワーカーEnd-to-Endワイヤリングは完了・実機で成功済み**（2026-08-21、上記参照）。
`catalog/store.py`（永続カタログ）・`jobs/runner.py`（ジョブ実行本体）を追加し、
`main.py`にスケジューラ・ハートビートループを配線。`moviebarctl`/管理API経由で
モデル追加→ランタイム自動選択→ワーカー起動→生成→mp4出力までが1本通ることを確認した。

残る未着手事項:

- `Workers/adapters/mlx_video_wan.py` 等のTier0実装（v1.1送りと判断したため優先度低）
- `Tests/contract/`（test_worker_protocol.py / test_adapter_contract.py / test_adapter_ladder.py /
  **test_surface_parity.py**）— 未着手。特に`test_surface_parity.py`はR6の機械的担保としてMUST。
- `Tests/integration/test_coordinator_e2e.py`（実機で手動確認したフローをコード化する）、
  `Tests/fault/*`、`Tests/stub_adapter.py` — 未着手。現時点で **Tests/ 合計31件、全パス**。
- I2V・LoRA・キャンセル・複数モデル同時ロード（multiLoad）の実機検証は未実施
  （admissionロジック自体はユニットテスト済みだが、実ワーカーでの動作は未確認）。
- ジョブキャンセル（`cancel`）はrunning状態のジョブに対する実際のワーカー転送が未接続
  （`api/management.py:cancel_job`にTODO残存）。
- GUI（Swift/SwiftUI）一式（Phase 3、未着手）
- 配布・署名・DMG・website（Phase 5、未着手）
- Keychain連携（APIキー・プロンプト書き換えバックエンドキーの実際の読み書き）
- 設定変更（`PUT /api/v1/memory/budget`等）が実行中のWatchdogLoop/Schedulerに
  動的反映されない（`total_budget_bytes`等はプロセス起動時の値を握ったまま）。
  再起動すれば反映されるが、無停止反映が必要ならリファクタが要る。

### 次セッション開始時に実行すべきコマンド

```bash
cd "/Users/user/places/Project/movie-barの開発"
# Phase0検証用venv（本番の一部ではない。参考実測用に保持）
ls .phase0-validation/models/Wan2.2-TI2V-5B-mlx-q4  # 変換済みモデル(16GB)が残っている

# Coordinatorの依存関係インストール（未実施）
cd Coordinator && uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e .
```

---

## 設計書への反映（本書と併読すること）

`設計書_v1.1.md` は以下の点で本メモの実測と差異がある。次回の設計書改訂（v1.2）で反映予定:

1. §3.3 の表: Wan2.2-TI2V-5B の実DLサイズは34.2GB（bf16ソース一式）。表の脚注に追記が必要。
2. §7.3 のmanifest例: `patch_targets.weights` のシンボル名が実態と異なる（本書「2.」参照）。
   `Runtimes/registry/mlx-video.runtime.json` は既に修正済みだが、設計書の例示コードも合わせて直すこと。
3. §9.3.1 tier表: Tier1が実機で確認・確定した（v1.0の既定として運用可）。
4. §22.1 手順4の判定基準（「2回目の固定オーバーヘッドが15秒未満ならTier0不要」）は
   CLI別プロセス起動を前提にしており、実際にはTier1（同一プロセス）側の実測で判断すべき。
   本書「5.」のとおりTier1は確定済みなので、この項目は結論に影響しない。

## 既知の課題・今後の予定（非公開）

- Apple公証（Notarization）未対応（設計書§25-6のとおり、ad-hoc署名で進める）。
- `ltx-2-mlx` は未検証。Tier0(native)を名乗る前に必ずPhase0相当の検証が必要。
- 96GB環境で開発しているため、45GB環境（設計書の主要ターゲット）でのメモリ逼迫系テスト
  （§23.4のwatchdog項目等）は実機では検証できていない。スタブアダプタでのテストに委ねる。

---

## Session 2（Phase 3〜5）で実施した内容

引き継ぎは1回のみ（設計書§22.5）のため、Session 1のHANDOFF.mdを起点にPhase 3〜5を
このセッション内で完結させた。以下、Session 1の記法に合わせて実測・逸脱点を記録する。

### 完了したこと

1. **Phase 3: GUI（`Sources/MovieBar/`）** — SwiftUI `MenuBarExtra` アプリ一式。
   `swift build`（`swift-tools-version:5.9`、`platforms: [.macOS(.v14)]`）で実際にビルドが通ることを確認済み
   （このマシンには Xcode.app と CommandLineTools の両方があるが、`xcode-select` は
   CommandLineTools を指したまま — `swift build` はそれで通るが `swift test`（XCTest）は
   通らない。SwiftPM用のテストターゲットは作らなかった〈設計書の`Tests/`は元々Python専用〉）。
   - `Services/CoordinatorClient.swift`: `URLSession` はmacOSでUnixドメインソケットに
     対応していないため、`Services/UDSTransport.swift` で生のPOSIXソケット
     （`socket(AF_UNIX,...)`）によるHTTP/1.1クライアントを自前実装した
     （1リクエスト1接続・`Connection: close`・EOFまで読み切る方式。SSEだけは
     `Services/SSEClient.swift` で行単位読み出しに分けている）。
   - ★ `Tests/contract/test_surface_parity.py` のPython正規表現
     `"(/api/v1[^"{}]*(?:\{[a-zA-Z_]+\}[^"{}]*)*)"` は Swift の文字列補間
     （`"\(x)"`）ではなく `{model_id}` のようなOpenAPIテンプレート風リテラルを要求する。
     そのため `CoordinatorClient.swift` は `"/api/v1/models/{model_id}/load"` を
     リテラルのまま保持し、`.replacingOccurrences(of:with:)` で実際の値に置換する
     実装にした（文字列補間だとparity testがパスを検出できずGUI未実装扱いになる）。
   - `test_surface_parity.py` の2テストとも例外登録なしで通過（`parity_exceptions.toml`は空）。
     実装済み30エンドポイント（設計書§14.1の全量ではなく、Session 1で実際に実装された
     サブセット）を`CoordinatorClient.swift`が全カバーしている。
   - GUIは「実際に動くAPI」だけを呼ぶように作った。設計書§13.3・§21が想定する
     モデル削除・スキャン・変換ジョブ・ランタイムのstage/activate/manifest取得などは
     Coordinator側に未実装のため、`ConversionJobView.swift`のように
     「未実装である」旨を明示するプレースホルダに留めた画面が一部ある
     （フェイクのボタンを置いて404を返すよりは正直な状態を優先）。
   - `GET /api/v1/memory` は現状 `budget`（設定値）のみを返し、実測使用量
     （resident_bytes）は常に0（`admission.py`のloaded_workers_fn参照）。
     `MemoryGaugeView`は0/予算を表示するが、これは嘘ではなく現在の実測未対応を
     正直に反映した結果。UIにも注記を出している。
2. **Phase 4: プロンプト書き換えGUI** — `Prompt/PromptRewriteSheet.swift`（差分表示・採用/破棄）、
   `Prompt/RuleBookManagerView.swift`（ルール一覧・追加・削除・束縛）。バックエンド
   （`prompt/rewriter.py`等）とCLI（`moviebarctl prompt ...`）はSession 1で完了済みのため、
   Phase 4はGUI差分シートの実装のみで完結した。
   - ルール本文を取得するAPI（`GET /api/v1/prompt/rules/{id}`相当）がCoordinator側に
     存在しないため、GUIから既存ルールの中身をプレビューすることはできない
     （一覧・新規追加・削除・束縛のみ）。
   - `Rules/generic-video.txt` / `wan22.txt` / `ltx2.txt`（設計書§12.3が要求する同梱サンプル）
     をこのセッションで新規作成し、`Coordinator/moviebar/main.py`の起動処理に
     `_seed_bundled_rules()` を追加して、初回起動時に
     `~/Library/Application Support/MovieBar/rules/` へ未存在分だけコピーするようにした
     （ユーザーが編集済みのルールを上書きしない）。
3. **Phase 5: 配布品質** — `Packaging/`（Info.plist・entitlements×2・LaunchAgent plist・icon.icns）、
   `scripts/`（`bump-version.sh`・`build-release.sh`・`verify-release.sh`・`dev-run.sh`）、
   `README.md`・`LICENSE`（MIT）・`CHANGELOG.md`・`SECURITY.md`を作成。
   - `icon.icns`はデザイン素材がないため、`swift`スクリプトで`NSImage(systemSymbolName:
     "film.fill")`を単色グラデーション背景に合成 → `sips`/`iconutil`でiconset化して生成した
     簡易版。正式なデザインに差し替える前提のプレースホルダ。
   - `build-release.sh`はPyInstaller×2＋`swift build -c release`＋codesign（既定ad-hoc
     `-`）＋DMG作成までを書いたが、**実行はしていない**（実行には有効な.appバイナリ生成が
     必要で、Developer ID未取得のため署名周りは机上のまま）。次回、実際に一度通しで
     流して`verify-release.sh`で検証すること。
   - `website/index.html`（ja/en/zh/pt、`localStorage`+`navigator.language`による
     自動切替、JSON-LD `SoftwareApplication`+`Person`）・`sitemap.xml`・`robots.txt`を
     作成し、ローカルHTTPサーバー経由でブラウザ実機確認（日本語自動検出・英語切替とも
     正常動作を確認済み）。★ **Cloudflare Pagesへの実デプロイ（Git連携）は未実施**。
     GitHubリポジトリ作成・push・Cloudflare Pagesプロジェクト作成はいずれも
     このセッションの権限外（外部サービスへの認証情報が必要）のため、
     ユーザー側での実施が必要。

### 設計書からの逸脱点（Session 2分）

5. GUIが呼べる管理APIは設計書§14.1の全量ではなく、Session 1で実装された30本
   （`Coordinator/moviebar/api/management.py`参照）に限定される。未実装分
   （モデル削除・スキャン・probe・convert・アンロード、ランタイムのcheck/stage/
   activate/manifest/削除、outputs一覧、settings/api-listener/test等）はCLIにも
   GUIにも存在しない — 両方が同じ実装済みAPIのクライアントである、という
   設計書§6.3の原則そのものは崩していない。
6. `Package.swift`は`platforms: [.macOS(.v14)]`とした（設計書に明記の指定はなし）。
   `SettingsLink`がmacOS 14以降のAPIであるため。開発機がmacOS 26.4のため実害はない。

### 未着手タスク（Session 1のリストに追加）

- `moviebarctl runtime add <bare-url>`（manifest未指定時の推定）は引き続き501のまま。
- モデル削除・スキャン・probe・変換ジョブ・アンロードAPI（Coordinator側で未実装）。
- ランタイムのcheck/stage/activate/manifest取得・削除API（同上）。
- `GET /api/v1/outputs` 系（成果物一覧・メタ情報）API（同上）。
- `POST /api/v1/settings/api-listener/test`（ポート検査）API（同上）。
- `GET /api/v1/memory` の実測使用量（resident_bytes）が常に0のまま
  （`admission.py`のloaded_workers_fnがハードコードで0を返す実装のため）。
- Apple公証・Developer ID署名・Cloudflare Pagesへの実デプロイ（いずれも外部認証情報が必要）。
- `build-release.sh`の実機での通し実行・検証（PyInstaller成果物のサイズ・起動確認含む）。

---

## Session 2 追補: 全面精査で見つかった問題・原因・修正（v1.0リリース前）

ユーザー指示により、メモリ表示の実装 + ComfyUI風API追加のあと、
CLI/GUI操作の完全性・メモリ安全性・エラー適切性・その他の観点で全コードを
再読し、見つかった問題を修正した。テストは34件→68件（pytest）に拡張。

### 最重要: 管理APIが公開TCPからも到達可能だった（★セキュリティ）

**問題**: `main.py`はUDS用・TCP用の2つの`uvicorn.Server`を起動していたが、
**両方が同一の`FastAPI` appインスタンス**を参照していたため、
`/api/v1/*`（管理API、設計書§14.1で「UDS限定・公開TCPには出さない」と明記）が
**公開TCPポートからも普通に呼べてしまっていた**。`api.bind`を`0.0.0.0`にした場合、
ランタイム追加（任意コード実行）・モデルパス閲覧・設定変更が外部から可能だった。
**原因**: 「1つのappを2つのリスナーで使い回す」実装の副作用。ドキュメント上の
区分けを、コードが実際には強制していなかった。
**修正**: `main.py`を`management_app`（UDSのみ）/`public_app`（TCPのみ、
`/v1/*` + ComfyUI互換）の2つの独立した`FastAPI`インスタンスに分離。
状態初期化は`_SharedInit`（asyncio.Lock保護）で1回だけ実行し、両appで共有する。
`Tests/contract/test_listener_isolation.py`で「両appのルート集合が非交差」を機械検証。

### メモリ使用量（ユーザー指定の最優先課題）

**問題**: `/api/v1/status`・`/api/v1/memory`・admission判定（`admit()`への入力）が
すべて`resident_bytes=0`をハードコードしていた。ワーカーは`stats` RPCで
`mx.get_active_memory()`等を正しく返していたが、`WorkerSupervisor.heartbeat_loop()`が
その戻り値を**受け取って捨てていた**。
**原因**: heartbeat取得と統計値保存が未接続のまま実装が止まっていた。
**修正**: `WorkerProcess`に`resident_bytes`/`peak_bytes`/`cache_bytes`を追加し、
`heartbeat_loop()`で実際に保存。`worker_memory_usage()`（新規）でadmission台帳へ変換し、
`main.py`・`management.py`の2箇所の呼び出しを実データに置き換え。
`/api/v1/status`に`resident_bytes`等を追加、`/api/v1/memory`に`used_bytes`/`per_worker`を追加。
GUIの`MemoryGaugeView`は実データを表示するようになった（以前は常に0）。

### メモリ安全性: ソフト圧迫時の admission 一時停止が機能していなかった

**問題**: ウォッチドッグのソフト圧迫アクション（`PAUSE_ADMISSION`）は
`WorkerSupervisor.pause_admission()`という**何もしないスタブ**を呼んでいた。
本物の`CoordinatorState.pause_admission()`は誰にも呼ばれず、
`Scheduler._tick()`も`admission_paused`フラグを一切見ていなかった。
**原因**: 実装時に同名メソッドを2箇所に作ってしまい、配線を間違えた。
**修正**: `WatchdogLoop`に`admission_control`（`CoordinatorState`）を渡すよう変更、
`Scheduler`に`admission_paused_fn`を追加して`_tick()`で確認。
圧迫解消時の自動再開も追加（以前は再開経路が存在しなかった）。

### セキュリティ: 画像URLのSSRF検証が未接続（dead code）

**問題**: `api/images.py`の`validate_image_source()`（SSRF対策）は実装済みだったが
**どこからも呼ばれていなかった**。i2v生成の`image_path`はノーチェックで通っていた。
**修正**: `/api/v1/generate`・`/v1/videos/generations`・ComfyUI互換`/prompt`の
3箇所で、`image_path`がURLのとき`validate_image_source()`を呼ぶよう追加。

### セキュリティ: 公開API認証が機能不全だった

**問題1**: `api.bind`が非ループバックでも`apiKeyRef`が未設定なら**素通り**していた
（`if not apiKeyRef: return`）。§19.2「非ループバック+キー未設定は拒否すべき」の逆。
**問題2**: 設定されたキーと比較する際、`keychain:...`という**参照文字列そのもの**を
Authorizationヘッダと比較していた。実際のシークレット値を解決していないため、
キーを設定した瞬間に**誰も認証を通せなくなる**（恒久的に401）。
**修正**: `api/auth.py`を新設し、`security find-generic-password`でKeychainから
実値を解決するよう修正。非ループバック+キー未設定は必ず401に。
`generate_public.py`・`comfyui_compat.py`で共有。

### セキュリティ: ランタイム追加の「都度確認」ゲートが未実装だった

**問題**: 設計書§19.1 MUSTは「`allowUnsignedManifest=true`」に加えて
「導入の都度、URL・SHA・依存を見せて確認を取る」ことを要求しているが、
コードは設定フラグしか見ておらず、エラーヒント文言は「確認フラグで通せる」ように
読めるのに実際には何も見ていなかった。
**修正**: 未知のmanifestには`confirmed: true`（GUI: トグル、CLI:
`--i-understand-this-runs-remote-code`）を必須化。GUI/CLI双方から実際に送信するよう配線。

### 正しさ: `PUT /api/v1/settings` の浅いマージによるデータ消失

**問題**: `{**old.model_dump(), **body}`という浅いマージのため、
`{"memory": {"totalBudgetBytes": X}}`のような部分更新が
**`memory`オブジェクト全体を上書き**し、`perModel`・`multiLoad`・`watchdog`等の
既存設定を暗黙にデフォルト値へリセットしていた。`moviebarctl config set`・
GUIの設定保存はいずれもこの部分更新の形でリクエストを送るため、実運用で
確実に踏む不具合だった。
**修正**: 再帰的な`_deep_merge()`に置き換え。`config set`もJSON型推論を追加
（文字列決め打ちで送っていたのを修正）。

### 正しさ: キャンセルが実際には効かなかった

**問題**: `POST /jobs/{id}/cancel`はRUNNING状態のジョブに対して
「ワーカーへの転送」がTODOのまま放置されており、`cancel_requested`を返すだけで
実際には何も起きなかった。加えて、Tier 3の`cli_generic.py`は
プロセスkillには成功していたが結果を`MB_WORKER_CRASHED`（クラッシュ扱い）として
返しており、Tier 1/2の`resident_call.py`はキャンセル要求後も結果を
「成功」として返していた。
**修正**: `jobs/runner.py`に`request_worker_cancel()`を新設し、RUNNING時に
ワーカーへ`cancel` RPCを転送。両アダプタとも、キャンセル後は`MB_CANCELED`を
raiseするよう修正し、`run_job()`側で`MB_CANCELED`を`FAILED`ではなく
`CANCELED`へ正しく遷移させるよう分岐追加。

### 完全性: `--runtime`指定が黙って無視されていた

**問題**: `moviebarctl model load --runtime`はオプションを受け取るが
一切APIに送っていなかった。`ModelCatalog.pin_runtime()`（既存）・
`select_runtime()`の`pinned_runtime_id`対応（既存）は両方実装済みだったのに、
呼び出す手段がどこにもなかった。
**修正**: `PUT /api/v1/models/{id}/pin-runtime`を新設して配線。CLIの`--runtime`と
`model pin-runtime`サブコマンド、GUIのモデル詳細画面にも追加。

### 完全性・エラー適切性の細かい修正

- `admission.py`: 総予算超過（`n_loaded==0`かつ予算超）を、無関係な
  `MB_EXCEEDS_MODEL_LIMIT`ではなく専用の`MB_EXCEEDS_TOTAL_BUDGET`で返すよう修正。
- `/v1/models`（公開API）: 常に空配列を返していたのを実カタログ反映に修正
  （id・display_nameのみ、ローカル実パスは含めない）。
- `/v1/videos/generations/{id}`（公開API）: `output_path`（ローカル実パス）を
  そのまま返していたのを、`ready`フラグのみに変更（§14.2「実パスを含めない」MUST違反の是正）。
- `moviebarctl api test-port`: 何もしないスタブだったのを、実際に
  `127.0.0.1:<port>`へbindを試みる実装に変更（新規APIエンドポイント不要）。

### 新規: ComfyUI互換エンドポイント（ユーザー指定範囲: 「ComfyUI風エンドポイントを追加」）

`api/comfyui_compat.py`を新設し、`public_app`に`/prompt`・`/history/{id}`・
`/history`・`/queue`・`/interrupt`・`/view`を追加。ComfyUIのグラフ実行エンジンは
実装していない（スコープ外、`extract_params_from_graph()`のdocstring参照）。
`KSampler`風ノードの`positive`/`negative`リンクを辿ってプロンプトを解決し、
それ以外は既知フィールド名のフラットスキャンで拾う、という限定的な互換。

### 未修正のまま残した既知の限定事項

- Tier1/2（`resident_call.py`）はmlx-video側にin-loopキャンセルフックが無いため、
  キャンセルしても実行中の1呼び出しは最後まで走る（結果は正しく破棄されるようになった
  が、「5秒以内に効く」という受け入れ基準§23.3はTier1/2では原理的に満たせない。
  上流ライブラリ側の対応が必要）。
- `moviebarctl runtime add --version`（PyPI版指定）は受け取るがAPIに送っていない
  （サーバー側もバージョン解決ロジック自体が未実装のため、現状は`--ref`のみ有効）。
- `on_event`ベースのFastAPIライフサイクルは非推奨警告が出るが、`lifespan`への
  移行は本セッションでは見送った（動作に影響なし）。
