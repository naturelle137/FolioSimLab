# Accessibility

## Conformance target

FolioSimLab targets **WCAG 2.2 level AA** for every route and dialog of the web UI, in the `light` and
`hc-dark` themes (the other themes share the same token names; `hc-light` and `dark` are covered by the
contrast tests in `frontend/tests/theme.test.ts`). The statement describes the engineering target, not a
third-party certification.

## What is enforced automatically

`frontend/e2e/accessibility.spec.ts` (part of `pnpm e2e`, hence of `scripts/check.sh` and CI):

- **axe-core** (`@axe-core/playwright`, tags `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`, `wcag22aa`) on all
  routes (`/`, `/depots`, `/depots/:id`, `/daten`, `/forschung`, `/wissen`, `/vergleich`, `/einstellungen`) at
  1440 px and 390 px, the portfolio strategy tab, the disclaimer dialog and all four onboarding steps, each in
  `light` and `hc-dark`. **Zero violations is the gate.**
- Keyboard contract: focus trap, Escape and focus return in dialogs; arrow keys, Home and End on tabs; skip link;
  a visible focus indicator on every tab stop.
- Target size of at least 24x24 CSS px for buttons, fields, summaries and links (2.5.8).
- `prefers-reduced-motion: reduce` leaves no running transition or animation (charts are drawn without animation anyway).
- Text alternative of charts: the portfolio chart and the projection chart offer their data as a table
  (`<details>` below the chart); the forecast chart already has a fold table.

The API is mocked with synthetic data; no network is used.

## Implementation notes

- Landmarks: banner (header), `nav`, `main` (target of the skip link), footer; one `h1` per view.
- Modal dialogs (`role="dialog"`, `aria-modal`): `frontend/src/a11y.ts` (`useDialog`) traps Tab, closes on Escape
  (onboarding: "later") and returns focus to the opener. The disclaimer dialog has no Escape: it must be accepted.
- Horizontally scrollable tables are keyboard focusable (`tabindex="0"`), so they can be scrolled without a mouse.
- Colour only through theme tokens; contrast of all token pairs is tested per theme.
- Every user-visible string, including accessible names, is a `vue-i18n` key.

## Manual keyboard walk

Recorded for the main flow (create portfolio, simulate, compare), 2026-12-12; screenshots in
`docs/pr-artifacts/agent-9008-137-wcag-2-2-aa-audit/`.

1. Start: first Tab shows the skip link; Enter moves focus to the main content.
2. Onboarding: Tab and Shift+Tab stay inside the dialog; fields, selects and buttons operate with Enter, Space and
   arrows; Escape postpones the setup, focus returns to where it was.
3. Depots: links, "create portfolio" form fields (native date input) and the submit button are reachable in reading order.
4. Portfolio: tabs "Überblick"/"Strategie" with Left/Right/Home/End; "continue simulation" with Enter; the chart data
   table opens with Enter/Space on its summary; lot details likewise.
5. Comparison: selection controls and tables are reachable; wide tables take focus and scroll with the arrow keys.

## Known limitations

- The ECharts canvases themselves are not keyboard-navigable and tooltips are pointer-only; the tables above are the
  equivalent. The forecast and projection charts are only as complete as their tables.
- axe-core finds roughly a third of WCAG issues; the contrast of text over the canvas and the reading order of
  dynamic status messages are checked by hand only.
- Screen-reader testing was not done with a physical NVDA/VoiceOver/Orca setup; the packaged desktop window
  (pywebview) uses the platform web view and is expected to behave like the browser.
- Only the German and English locales exist; `lang` follows the selected language.
