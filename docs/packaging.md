# Packaging

Every build produces apps that bring their own Python runtime, backend and the
built frontend (PyInstaller one-folder bundle). Release artifacts per OS:

| OS | Artifacts |
|---|---|
| Windows x64 | `FolioSimLab-<v>-windows-x64-setup.exe` (Inno Setup, per-user, no admin), `…-portable.zip` |
| macOS arm64 | `FolioSimLab-<v>-macos-arm64.dmg` (`.app`, ad-hoc signed) |
| Linux x64 | `FolioSimLab-<v>-linux-x64.AppImage`, `…-linux-x64.tar.gz` |

Each release also carries `SHA256SUMS`. Third-party licence notices
(`THIRD_PARTY_LICENSES.txt`: runtime Python packages via `pip-licenses`, frontend
production deps via `pnpm licenses`) and `LICENSE` are inside every bundle.

## Launcher
`foliosimlab desktop` (the bundled executable's default): starts the server on a free
`127.0.0.1` port, then opens a native `pywebview` window (Windows WebView2, macOS
WKWebView) or, on Linux, the default browser. `--headless` serves without a window.
Single instance: a lock in the data dir; a second launch opens the running instance's
URL (`instance.json` in the data dir holds the port) and exits. SIGINT/SIGTERM or
closing the window shuts the server down.

Portable mode: `portable.flag` next to the executable → data in `./data`
(the `.zip` and `.tar.gz` ship with the flag; installers do not).

## Build locally
Needs `uv`, `pnpm`; Windows: Inno Setup 6; Linux: `appimagetool` (`APPIMAGETOOL=/path`).

    python packaging/build.py [--version X.Y.Z]   # artifacts in packaging/out/

It builds the frontend, icons (from `assets/brand/source/mark.png`), licence notices,
the bundle, the installers, then runs `packaging/smoke.py` (start, `GET /api/health`,
`GET /`, stop). Packaging-only dependencies live in the `packaging` dependency group,
`pywebview` in the `desktop` extra (Windows/macOS only).

## CI
- `bundle.yml` (matrix `windows-latest`, `macos-latest` (arm64), `ubuntu-22.04`): build + smoke test,
  artifacts uploaded per OS. Called by `ci.yml` on pushes to `main` and on PRs touching
  `packaging/`, dependency manifests/lockfiles or the workflows; its result is part of
  `ci-ok` only when it ran. `scripts/check.sh` stays platform-neutral.
- `release.yml`: on tag `v*` builds everything, writes `SHA256SUMS`, creates a GitHub
  release with generated notes (pre-release below 0.9.0). `workflow_dispatch` with
  `dry_run` (default on) builds all artifacts and publishes nothing.

## Optional gradient boosting (`gbm` extra)
The ranking kind `lgbm` (see architecture.md, "Ranking baselines") uses LightGBM
(MIT, © Microsoft) from the optional extra `gbm` (`pip install "foliosimlab[gbm]"`,
`uv sync --extra gbm`). Measured on Linux x64, CPython 3.12 (`uv sync`, installed
size): `lightgbm` 4.7.0 ≈ 10 MB plus `scipy` 1.18.1 ≈ 82 MB (a LightGBM dependency,
not otherwise needed) — about +92 MB uncompressed. Therefore the desktop bundles do
**not** ship it: `packaging/build.py` and `licenses.py` use only the `desktop` extra
and the PyInstaller spec excludes `lightgbm`. The packaged app reports
"kind 'lgbm' needs the optional extra"; GBM research runs from a source/pip install.
Its licence is therefore not part of `THIRD_PARTY_LICENSES.txt`; it must be added
there if the extra is ever bundled. CatBoost (Apache-2.0) is not integrated.

## Known limits
- macOS is ad-hoc signed, not notarised (no Developer ID).
- Windows smoke test stops the app with a hard terminate; clean shutdown is covered on
  POSIX by `backend/tests/test_desktop.py`.

## macOS first launch (Gatekeeper)
German user-facing version: [user-guide.de.md](user-guide.de.md).
Die App ist nicht notarisiert. Beim ersten Start: `FolioSimLab.app` aus dem DMG nach
„Programme“ ziehen, dann **Rechtsklick → Öffnen → Öffnen** bestätigen. Alternativ in
„Systemeinstellungen → Datenschutz & Sicherheit“ unten „Trotzdem öffnen“ wählen, oder im
Terminal `xattr -dr com.apple.quarantine /Applications/FolioSimLab.app`. Nur einmal nötig.
