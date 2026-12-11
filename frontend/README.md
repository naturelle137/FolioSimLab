# FolioSimLab frontend

Vue 3 + TypeScript + Vite. Node 24+, pnpm (version pinned in `packageManager`).

- `pnpm dev` – dev server on `127.0.0.1:5173`; `/api` is proxied to the backend
  (`FOLIOSIMLAB_BACKEND`, default `http://127.0.0.1:8765`).
- `pnpm lint | typecheck | test | build` – part of `scripts/check.sh`.
- `pnpm e2e` – Playwright (not in the gate yet); needs `pnpm exec playwright install chromium`.
- **Build output: `frontend/dist/`** – the backend static serving mounts this directory.
- UI text only via `vue-i18n` keys (`src/locales/de.json`; `en.json` prepared, locale switch hidden).
  ESLint (`@intlify/vue-i18n/no-raw-text`) rejects raw text.
- Colours only via tokens in `src/theme/` (`light` shipped; `dark`, `hc-light`, `hc-dark` stubs
  with identical token names, enforced by a test). `data-theme` on `<html>`.
