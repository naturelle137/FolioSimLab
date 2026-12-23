import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// A fund without a price at the start of a year (#302). Mocked, synthetic data; the backend
// contract is covered by backend/tests/test_vorabpauschale.py. The hint at the manual price
// form is covered by year-end-price.spec.ts and screenshotted here.

const fund = { instrument_id: 'DE000SYNTH10', name: 'Synthetik Fonds mit Monatskursen', ticker: null, home_ticker: null, data_from: null, manual_prices: true }
const FLAG = 'vorabpauschale_start_price_late'
const notices = [2023, 2024].map((year) => ({ code: FLAG, instrument_id: fund.instrument_id, name: fund.name, year }))
const feeProfile = { name: 'Synthetik', flat: '1', percent: '0', minimum: '0', maximum: null, savings_plan_flat: '0', savings_plan_percent: '0', free_savings_plans: true, is_example: true }

async function mockApi(page: Page, language: 'de' | 'en') {
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    const responses: Record<string, unknown> = {
      '/api/settings/language': { language },
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/data/status': { instruments: [], fx: [], fx_attribution: '', as_of: '2025-01-02' },
      '/api/data/update': { state: 'idle', total: 0, done: 0, current: null, errors: [] },
      '/api/instruments': [fund],
      '/api/portfolios': [{ portfolio_id: 'p', name: 'Fonds', config: { strategy: { kind: 'passive' }, fee_profile: feeProfile }, last_day: '2025-01-02', total_value: '14998.50', unpriced_positions: 0 }],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [{ day: '2025-01-02', value: '14998.50', flags: [FLAG] }], series: [], tax_notices: notices },
      '/api/portfolios/p/holdings': [{ instrument_id: fund.instrument_id, quantity: '99.99', cost: '10000', value: '14998.50', pnl: '4998.50', weight: '1', price_status: 'ok', price_manual: true, lots: [] }],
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
    notice: `Für ${fund.name} (${fund.instrument_id}) fehlt der Kurs vom Jahresanfang 2024.`,
    effect: 'die Steuer kann zu hoch oder zu niedrig sein',
  },
  en: {
    notice: `For ${fund.name} (${fund.instrument_id}) the price at the start of 2024 is missing.`,
    effect: 'the tax can be too high or too low',
  },
}

const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)

for (const language of ['de', 'en'] as const) {
  for (const width of [1440, 390]) {
    test(`a late start price is named at ${width}px (${language})`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, language)
      await page.goto('/depots/p')
      await page.getByTestId('data-notices').locator('summary').click()
      const lines = page.getByTestId('vorab-start-price')
      await expect(lines).toHaveCount(2)
      await expect(lines.nth(1)).toContainText(texts[language].notice)
      await expect(lines.nth(1)).toContainText(texts[language].effect)
      // Only the named lines, no second general note with the raw key.
      await expect(page.getByText(FLAG)).toHaveCount(0)
      for (const line of await lines.all()) {
        const box = await line.boundingBox()
        expect(box!.x).toBeGreaterThanOrEqual(0)
        expect(box!.x + box!.width).toBeLessThanOrEqual(width)
      }
      await fits(page)
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
      await page.screenshot({ path: shotPath(`notice-${width}-${language}.png`), fullPage: true })
    })

    test(`the price form asks for both prices at ${width}px (${language})`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, language)
      await page.goto('/daten')
      const hint = page.getByTestId('fund-year-end-hint')
      await expect(hint).toContainText(language === 'de' ? '(1. bis 10.1.)' : '(1 to 10 January)')
      await fits(page)
      await hint.scrollIntoViewIfNeeded()
      await page.screenshot({ path: shotPath(`hint-${width}-${language}.png`) })
    })
  }
}
