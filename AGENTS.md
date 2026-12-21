# AGENTS.md – FolioSimLab

Instructions for every agent. `CLAUDE.md` imports this file.

## Read first
`docs/vision.md` → `docs/architecture.md` → `docs/strategy.md` → the issue
you work on → `docs/roadmap.md` milestone. Founding concept (German, long):
`docs/research/` — read only the sections your issue needs.

## Languages
- Code, comments, commit messages, PRs, docs: English.
- Product UI: German in v0.1.x, English added in v0.9.0. Every user-visible
  string goes through `vue-i18n` keys (`frontend/src/locales/de.json`);
  no hard-coded UI text. Backend messages shown to users carry message keys.
- `README.md` German, `README.en.md` English; keep both in sync.

## Toolchain
- Backend: `uv` (Python 3.12 pinned in `backend/.python-version`).
- Frontend: Node 24+, `pnpm` (version pinned in `packageManager`; host has
  `pnpm` on PATH, CI uses Corepack).
- Gate: `scripts/check.sh` (same steps as CI). Must pass before push.

## Rules
- Money: `Decimal`, never float. Rounding rules explicit and tested.
- Ledger events are immutable; derived state must be rebuildable by replay.
- Tax/fee logic: every rule cites its legal source in a docstring and has a
  golden test with a hand-computed example. Unimplemented cases raise a
  visible "not modelled" flag, never silently approximate.
- Point-in-time: simulation code reads data only through `as_of` queries.
- No float prices invented to fill gaps. Simulated trading stops on missing
  data with a visible status; valuation and briefings of a real depot may use
  the last known close, shown with its date and age.
- Colours only via theme tokens (`frontend/src/theme/`); themes `light`,
  `dark`, `hc-light`, `hc-dark` share token names. MVP ships `light`.
- No real-order or broker-execution code. No telemetry. Server binds
  `127.0.0.1` only.
- Dependencies: OSI licence compatible with EUPL-1.2; record new ones in the
  PR description. No vectorbt, no non-commercial model weights.
- Cross-platform: no shell-specific paths; use `pathlib`/`platformdirs`.
- Disclaimer: never present output as investment advice.

## Definition of done
Gate green locally and in CI; tests prove the behaviour; frontend changes
include screenshots in the PR; docs updated where behaviour changed.
E2E screenshots use `shotPath()` and land in `test-results/`; set `E2E_SCREENSHOT_DIR` (relative to `frontend/`) to write PR evidence or guide images.
