import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// A fund without a year-end price (#293). Mocked, synthetic data; the backend contract is covered
// by backend/tests/test_vorab_price_missing.py.

const fund = { instrument_id: 'DE000SYNTH10', name: 'Synthetik Fonds mit Monatskursen', ticker: null, home_ticker: null, data_from: null, manual_prices: true }
const params = { instrument_id: fund.instrument_id, name: fund.name, year: '2023' }

const feeProfile = { name: 'Synthetik', flat: '1', percent: '0', minimum: '0', maximum: null, savings_plan_flat: '0', savings_plan_percent: '0', free_savings_plans: true, is_example: true }

async function mockApi(page: Page, language: 'de' | 'en') {
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const job = { job_id: 'j', state: 'failed', done_days: 43, total_days: 87, error: `sim.vorab_price_missing:${fund.instrument_id}:2023`, error_params: params }
    if (path === '/api/portfolios/p/advance') return route.fulfill({ status: 202, json: job })
    const responses: Record<string, unknown> = {
      '/api/jobs/j': job,
      '/api/settings/language': { language },
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/data/status': { instruments: [], fx: [], fx_attribution: '', as_of: '2024-02-29' },
      '/api/data/update': { state: 'idle', total: 0, done: 0, current: null, errors: [] },
      '/api/instruments': [fund],
      '/api/portfolios': [{ portfolio_id: 'p', name: 'Fonds', config: { strategy: { kind: 'passive' }, fee_profile: feeProfile }, last_day: '2023-12-29', total_value: '999', unpriced_positions: 0 }],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [{ day: '2023-12-29', value: '999', flags: [] }], series: [] },
      '/api/portfolios/p/holdings': [{ instrument_id: fund.instrument_id, quantity: '9.99', cost: '1000', value: '999', pnl: '-1', weight: '1', price_status: 'ok', price_manual: true, lots: [] }],
      '/api/portfolios/p/savings-plans': { savings_amount: '0', savings_day: 1, versions: [] },
      '/api/portfolios/p/withdrawals': { has_plan: false, years: [], total: null, flags: [] },
      '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/p/journal': [],
      '/api/portfolios/p/decisions': [],
    }
    return route.fulfill({ status: path in responses ? 200 : 404, json: responses[path] ?? {} })
  })
}

const texts = {
  de: {
    run: 'Bis zu den neuesten Daten fortsetzen',
    message: `Für ${fund.name} (${fund.instrument_id}) fehlt ein Kurs vom Jahresende 2023`,
    way: 'vom 27. bis 31.12.2023 ergänzen',
    hint: 'Fonds und ETFs brauchen für jedes Jahr einen Kurs vom Jahresanfang (1. bis 10.1.) und einen vom Jahresende (27. bis 31.12.).',
  },
  en: {
    run: 'Continue up to the latest data',
    message: `there is no price for ${fund.name} (${fund.instrument_id}) at the end of 2023`,
    way: 'Add a price dated 27 to 31 December 2023',
    hint: 'Funds and ETFs need for every year a price from its start (1 to 10 January) and one from its end (27 to 31 December).',
  },
}

const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
const axe = async (page: Page) => expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])

for (const language of ['de', 'en'] as const) {
  for (const width of [1440, 390]) {
    test(`a missing year-end price is explained at ${width}px (${language})`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, language)
      await page.goto('/depots/p')
      await page.getByRole('button', { name: texts[language].run }).click()
      const status = page.getByRole('status').filter({ hasText: fund.instrument_id })
      await expect(status).toContainText(texts[language].message)
      await expect(status).toContainText(texts[language].way)
      await expect(page.getByRole('alert')).toHaveCount(0)
      await fits(page)
      await axe(page)
      await page.screenshot({ path: shotPath(`message-${width}-${language}.png`), fullPage: true })
    })

    test(`the price form says that funds need year-end prices at ${width}px (${language})`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, language)
      await page.goto('/daten')
      const hint = page.getByTestId('fund-year-end-hint')
      await expect(hint).toContainText(texts[language].hint)
      await fits(page)
      await axe(page)
      await page.screenshot({ path: shotPath(`hint-${width}-${language}.png`), fullPage: true })
    })
  }
}
