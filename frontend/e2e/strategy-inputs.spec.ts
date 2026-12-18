import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import de from '../src/locales/de.json' with { type: 'json' }
import en from '../src/locales/en.json' with { type: 'json' }

// Synthetic data; the backend contract is covered by backend/tests/test_strategy_inputs.py.
const SHOTS = '../docs/pr-artifacts/agent-9622-200-strategies-naming-instruments-outsid'
const CATALOGUES = { de, en } as const
type Lang = keyof typeof CATALOGUES

// An id without break points, long enough to overflow a 390 px card if it could not wrap.
const LONG_ID = 'SYNTHETIC_WORLD_EQUITY_INDEX_DISTRIBUTING_SHARE_CLASS'
const CASES = [
  ['sim.instrument_not_in_portfolio:' + LONG_ID, 'instrument_not_in_portfolio', LONG_ID],
  ['sim.instrument_unknown:TYPO', 'instrument_unknown', 'TYPO'],
  ["sim.invalid_config:unknown strategy parameter 'min_advantge' for kind 'hybrid'", 'unknown_parameter', 'min_advantge'],
  ["sim.invalid_config:unknown crisis parameter 'benchmrk'", 'unknown_parameter', 'benchmrk'],
] as const

async function mockApi(page: Page, lang: Lang, state: { detail: string; sent?: string }) {
  const guardrails = { max_position_weight: null, max_single_stock_weight: null, max_direct_stock_allocation: null, min_cash_weight: null, max_monthly_turnover: null }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (req.method() === 'POST' && path === '/api/portfolios/p/strategy-versions') {
      state.sent = req.postDataJSON().strategy_yaml
      return route.fulfill({ status: 422, json: { detail: state.detail } })
    }
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/language': { language: lang },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/onboarding': { status: 'done', step: 'portfolio' },
      '/api/data/status': { instruments: [] },
      '/api/portfolios': [{ portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: null, total_value: null, unpriced_positions: 0 }],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
      '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/journal': [],
      '/api/portfolios/p/decisions': [],
      // as the setup form stores it: no "version"
      '/api/portfolios/p/strategy-versions': [{ version: 1, effective_from: '2021-01-01', created_at: '2021-01-01T00:00:00+00:00', reason: 'initial', strategy: { kind: 'passive', instrument: 'SYN' }, guardrails }],
    }
    await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
}

for (const width of [1440, 390]) {
  for (const lang of ['de', 'en'] as const) {
    test(`strategy tab names the rejected instrument or key (${lang}, ${width}px)`, async ({ page }) => {
      const c = CATALOGUES[lang]
      const state: { detail: string; sent?: string } = { detail: '' }
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, lang, state)
      await page.goto('/depots/p')
      await page.getByRole('tab', { name: c.portfolio.strategy }).click()
      await page.getByLabel(c.strategyConfig.reason).fill('Test')
      for (const [detail, key, name] of CASES) {
        state.detail = detail
        await page.getByRole('button', { name: c.strategyConfig.save }).click()
        const alert = page.getByRole('alert')
        await expect(alert).toHaveText(c.strategyConfig.errors[key].replace('{name}', name))
        // the message stays inside its form card
        const card = (await page.locator('section.card', { has: alert }).boundingBox())!
        expect(await alert.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
        const box = (await alert.boundingBox())!
        expect(box.x + box.width).toBeLessThanOrEqual(card.x + card.width)
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
        await page.locator('section.card', { has: alert }).screenshot({ path: `${SHOTS}/${key === 'unknown_parameter' && name === 'benchmrk' ? 'unknown_crisis_parameter' : key}-${lang}-${width}.png` })
      }
      expect(JSON.parse(state.sent!)).toEqual({ version: 1, kind: 'passive', instrument: 'SYN' })
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
    })
  }
}
