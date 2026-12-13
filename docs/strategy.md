# Development strategy and tactics

## Strategy
1. **Walking skeleton first.** The first merged code already builds,
   tests and packages on all three OS in CI. Every later feature lands in a
   releasable product.
2. **Vertical slices.** Each issue delivers a usable slice through the
   layers it touches (domain → service → API/MCP → UI where relevant) with
   tests. No layer-only "framework" issues beyond the foundation.
3. **Correctness core before intelligence.** Ledger, tax, fees and
   performance are golden-tested against hand-computed reference cases with
   cited official sources (EStG §§ 20, 32d; InvStG §§ 20, 18; BMF
   letters). ML starts only after v0.3.0 research infrastructure.
4. **Product constraints from day one, content later.** i18n keys and theme
   tokens are mandatory from the first UI commit, so English (v0.9.0) and
   extra themes are catalogue/token work, not refactoring.
5. **Licence hygiene.** Only OSI-licensed dependencies compatible with
   EUPL-1.2; model weights and data checked separately; third-party notices
   generated in the release build.
6. **No invented data.** Tests use synthetic fixtures committed to the repo;
   real data only via provider adapters at runtime.

## Tactics
- **Issues are work orders.** One issue = one agent job = one PR. Acceptance
  criteria in the issue. Order via milestone and GitHub "blocked by" links.
- **Gate:** `scripts/check.sh` runs exactly what CI runs for the touched
  parts; aggregate required check `ci-ok`.
- **CI:** lint/type/test on Linux for every PR; bundle smoke test on
  Windows, macOS arm64 and Linux for every PR touching packaging or
  dependencies and on `main`.
- **Releases:** tag `vX.Y.Z` → release workflow builds and attaches
  installers, portable archives, checksums and third-party notices.
  Pre-0.9 releases are marked pre-release.
  Release notes: grouped change lines only, no author credits or
  "by @user in #N" and no auto-generated contributor sections.
- **Review:** one independent review per PR; blocking only for broken
  function, red CI, wrong money/tax math, data loss, PIT leakage or
  directive violations.
- **Frontend PRs:** run the app, exercise the flow, attach screenshots
  (light theme, German).
- **Determinism:** fixed seeds, Decimal money, replay test on every ledger
  change.
- **Docs:** code and docs in English; product UI German (MVP); README in
  German and English.
