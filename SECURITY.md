# Security Policy

## Reporting a vulnerability

Please report security issues privately rather than opening a public GitHub
issue: reach the maintainer via Discord (https://discord.gg/KbTAMnkvQz) or
through the contact links on https://studio-rizi.pages.dev/. Include enough
detail to reproduce; you'll get an acknowledgment and a fix timeline.

## Scope and design-level mitigations

MovieBar runs entirely on your own Mac. The main attack surfaces are:

- **Remote code execution via runtime installation.** Adding a runtime from a
  URL (`moviebarctl runtime add`, or the GUI's Runtimes screen) installs and
  runs its code. Bundled runtimes (`mlx-video`, `ltx-2-mlx`) are pinned to a
  reviewed commit SHA — branch-name pinning is intentionally disallowed.
  Anything else requires `runtimes.allowUnsignedManifest=true` and an
  explicit confirmation showing the source URL, pinned commit, and install
  spec before it runs (design doc §19.1).
- **The management API (`/api/v1/*`) is UNIX-domain-socket only** and is
  never exposed on the public TCP listener (design doc §14.1). Only the
  public generation API (`/v1/videos/*`) can be bound to a network interface,
  and doing so on `0.0.0.0` requires an API key (design doc §14.2, §19.2).
- **SSRF protection**: direct-URL model downloads and remote image URLs (both
  off by default) reject private/loopback/link-local IP destinations, and
  redirects are not followed across a host change (design doc §19.2).
- **Secrets** (the public API key, the prompt-rewriter provider key) live in
  the macOS Keychain; `config.json` only ever stores a `keychain:<service>`
  reference (design doc §19.3). `/api/v1/diagnostics` masks keys, tokens, and
  the username portion of absolute paths.
- **Prompt injection**: rule-txt documents used by the prompt-rewrite
  extension are treated as untrusted external data. A fixed guardrail is
  prepended ahead of the rule text, and every rewrite response is schema-
  validated before being trusted (design doc §12.4).

## Signing status

Releases are ad-hoc signed only — Apple notarization is not yet set up
(design doc §25 item 6). Gatekeeper will require right-click → Open on first
launch. This is tracked as an open item, not a silent gap.
