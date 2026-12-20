# FolioSimLab frontend

Vue 3 + TypeScript + Vite. Node 24+, pnpm (version pinned in `packageManager`).

- `pnpm dev` – dev server on `127.0.0.1:5173`; `/api` is proxied to the backend
  (`FOLIOSIMLAB_BACKEND`, default `http://127.0.0.1:8765`).
- `pnpm lint | typecheck | test | build | e2e` – all part of `scripts/check.sh`. `pnpm e2e` is
  Playwright (API mocked, screenshots to `test-results/`); needs `pnpm exec playwright install chromium`.
- Every `pnpm e2e` run builds this checkout and serves it with its own `vite preview` on a free
  port, so runs of different checkouts do not interfere. `E2E_PORT=4173 pnpm e2e` picks the port
  (the run fails if it is taken). Do not run it twice at once in one checkout: both use `dist/`.
- Browser tests never reach a running FolioSimLab: the preview server has no `/api` proxy, and
  specs import `test` from `e2e/test.ts`, which fails a test with method and path when it leaves a
  request below `/api` unanswered. Answer it with `page.route`. To replace a mock within a test,
  add the new route on top; `page.unroute` first would leave a gap for the running page.
- **Build output: `frontend/dist/`** – the backend static serving mounts this directory.
- UI text only via `vue-i18n` keys (`src/locales/de.json`; `en.json` prepared, locale switch hidden).
  ESLint (`@intlify/vue-i18n/no-raw-text`) rejects raw text.
- Colours only via tokens in `src/theme/` (`light` shipped; `dark`, `hc-light`, `hc-dark` stubs
  with identical token names, enforced by a test). `data-theme` on `<html>`.
- Views: `Einstellungen` (tax profile, broker fee profiles, storage info) and `Daten` (data status,
  update with progress) talk to `/api/settings/...` and `/api/data/...`. The first-run disclaimer
  dialog is shown until the backend has stored the acceptance (`setting` table).
