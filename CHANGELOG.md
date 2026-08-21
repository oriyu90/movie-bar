# Changelog

All notable changes to MovieBar are documented here.

## 1.0.0 — 2026-08-21

First tagged release. Built on top of 0.1.0's GUI/CLI/backend with a
security and correctness pass plus one new integration surface.

### Fixed (security)

- **Management API was reachable from the public TCP listener.** Both the
  UDS (management, `/api/v1/*`) and TCP (public, `/v1/*`) listeners served
  the *same* FastAPI app instance, so binding the public API non-locally
  also exposed runtime installation (arbitrary code execution), local model
  paths, and settings changes. Split into two separate app instances
  (`management_app`, `public_app`) sharing one `CoordinatorState`; route
  disjointness is now enforced by `Tests/contract/test_listener_isolation.py`.
- **Public API auth was structurally broken.** Binding to a non-loopback
  address with no API key configured silently allowed every request; a
  configured key compared its own `keychain:<ref>` string against the
  client's header, which no real client could ever satisfy. Both fixed in
  the new `moviebar/api/auth.py` (resolves the real secret via `security
  find-generic-password`).
- **SSRF guard for image URLs was dead code.** `validate_image_source()`
  existed but was never called from any generate endpoint; now wired into
  `/api/v1/generate`, `/v1/videos/generations`, and the new ComfyUI-style
  `/prompt`.
- **Remote-code confirmation gate for runtime installs was unenforced.**
  design doc §19.1 requires a per-installation confirmation in addition to
  the `allowUnsignedManifest` setting; only the setting was actually
  checked. Both GUI and CLI now send an explicit `confirmed` flag, required
  server-side for anything not already known.

### Fixed (correctness)

- **Real memory usage was never tracked.** `/api/v1/status`, `/api/v1/memory`,
  and every admission decision hardcoded `resident_bytes=0` — the worker's
  `stats` RPC response was fetched every heartbeat and discarded. Now stored
  on `WorkerProcess` and fed into admission and the GUI's memory gauge.
- **Soft memory-pressure admission pause never worked.** The watchdog called
  a no-op stub instead of the real `CoordinatorState.pause_admission()`, and
  the scheduler never checked any pause flag. Now wired end-to-end, with
  automatic resume once pressure returns to normal.
- **`PUT /api/v1/settings` used a shallow merge**, so any partial update
  (exactly what `moviebarctl config set` and the GUI's settings save both
  send) silently reset sibling fields under the same top-level key back to
  their defaults. Replaced with a recursive deep merge.
- **Cancelling a running job did nothing.** `POST /jobs/{id}/cancel` never
  forwarded to the worker for a RUNNING job; Tier 3 cancellation killed the
  process but reported it as a crash; Tier 1/2 cancellation didn't discard
  the in-flight result. All three fixed — cancellation now reaches the
  worker and the job correctly lands in `canceled`, not `failed`.
- **`moviebarctl model load --runtime` was silently ignored.** The
  catalog-level pin-runtime plumbing already existed but no endpoint called
  it. Added `PUT /api/v1/models/{id}/pin-runtime`, wired into the CLI and a
  new GUI control.
- Public `/v1/models` returned an empty list unconditionally; now backed by
  the real catalog (id + display name only, no local paths). Public
  `/v1/videos/generations/{id}` no longer leaks a local filesystem path.
- `moviebarctl api test-port` was a no-op stub; now actually attempts a
  local bind.

### Added

- **ComfyUI-compatible endpoints** (`/prompt`, `/history`, `/history/{id}`,
  `/queue`, `/interrupt`, `/view`) on the public API, so ComfyUI-ecosystem
  clients can point at MovieBar without a custom integration. Not a workflow
  graph executor — walks a submitted graph for recognizable literal values
  (prompt/negative text via `KSampler`-shaped links, resolution, frame
  count, steps, cfg, seed, checkpoint name) rather than running arbitrary
  custom nodes; see `Coordinator/moviebar/api/comfyui_compat.py`.
- Test suite grew from 34 to 68 passing tests, covering every fix above.

## 0.1.0 — 2026-08-21

Initial implementation, built across two Claude Code sessions per the design
document's Phase 0–5 plan (§22).

### Backend (Coordinator, `moviebarctl`)

- Runtime manifest schema, installer (`uv`-managed venvs), slot management,
  capability probing, and auto-selection (§7, §8.6).
- Model catalog: HF-repo / local-folder resolution and format classification
  (§8). GitHub/direct-URL model sources are not yet wired to `POST /models`.
- Adapter ladder (Tier 0→3) with Tier 1 (resident process + loader memoization)
  confirmed viable on Wan2.2-TI2V-5B / `mlx-video`@`87db56a5` in Phase 0
  validation (see `movie-bar.md`); Tier 0 deferred to v1.1.
- Three-layer memory defense: MLX-level limit, pre-load admission control,
  and a running watchdog (§10) — the project's central requirement.
- Job queue + scheduler, SSE progress streaming.
- Prompt-rewrite extension: OpenAI-compatible provider client, rule-txt
  rulebook with model/family binding, guardrailed system prompt (§12).
- `moviebarctl` covering every implemented `/api/v1/*` endpoint.

### GUI (`Sources/MovieBar`)

- SwiftUI `MenuBarExtra` app: menu-bar status (§13.1), navigation menu (§13.2),
  and window-based screens for Generate, Queue, Models, Runtimes, Memory, and
  Prompt Rules (§13.3).
- `CoordinatorClient.swift`: a from-scratch HTTP/1.1-over-AF_UNIX client
  (`URLSession` has no unix-domain-socket support on macOS) covering every
  management-API endpoint the Coordinator implements — verified against
  `Tests/contract/test_surface_parity.py` with zero exceptions needed.
- `SSEClient.swift` for live per-job progress.
- Prompt-rewrite diff sheet (accept/discard) and rule-book manager.
- Japanese/English localization via `LS()` / `Bundle.module` (design doc's
  documented `Bundle.main` pitfall from MLXBar, §13.4).
- Keychain-backed secrets for the public API key and prompt-rewriter provider
  key — never written to `config.json` in plaintext.

### Packaging (`Packaging/`, `scripts/`)

- `Info.plist`, entitlements, LaunchAgent plist, and a generated app icon.
- `build-release.sh` (PyInstaller ×2 + `swift build -c release` + codesign +
  DMG), `verify-release.sh`, `dev-run.sh`, `bump-version.sh`.
- Ad-hoc code signing only — Apple notarization is deferred (design doc §25
  item 6).

### Known gaps (see `HANDOFF.md` for the full list)

- No `DELETE /models/{id}`, `POST /models/{id}/convert`, or runtime
  stage/activate/manifest endpoints yet — the GUI and CLI only expose what
  the Coordinator actually implements.
- Live resident-memory usage isn't reported by `/api/v1/memory` yet (always
  reads as 0 used); budgets and admission decisions are still enforced
  correctly, just not visualized with real numbers.
- `Tests/contract/test_worker_protocol.py`, `test_adapter_contract.py`,
  `test_adapter_ladder.py`, `integration/`, and `fault/` suites are not
  written yet — current total is 34 passing tests, short of the design
  doc's 150+ target (§24).
