import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// A portfolio stored with a fraction of a cent (#317). Mocked, synthetic data.

const feeProfile = { name: 'Synthetik', flat: '1', percent: '0', minimum: '0', maximum: null, savings_plan_flat: '0', savings_plan_percent: '0', free_savings_plans: true, is_example: true }

async function mockApi(page: Page, language: 'de' | 'en') {
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    // the job as the backend returns it: see backend/tests/test_subcent_amounts.py
    const job = { job_id: 'j', state: 'failed', done_days: 0, total_days: 64, error: 'sim.amount_not_cent_exact:amount not cent-exact: 99.999', error_params: {} }
    if (path === '/api/portfolios/p/advance') return route.fulfill({ status: 202, json: job })
    const responses: Record<string, unknown> = {
      '/api/jobs/j': job,
      '/api/settings/language': { language },
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/data/status': { instruments: [], fx: [], fx_attribution: '', as_of: '2024-02-29' },
      '/api/data/update': { state: 'idle', total: 0, done: 0, current: null, errors: [] },
      '/api/instruments': [],
      '/api/portfolios': [{ portfolio_id: 'p', name: 'Altes Depot', config: { strategy: { kind: 'passive' }, fee_profile: feeProfile }, last_day: null, total_value: null, unpriced_positions: 0 }],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
      '/api/portfolios/p/holdings': [],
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
  de: { run: 'Bis zu den neuesten Daten fortsetzen', reason: 'hat Bruchteile eines Cents', way: 'Bitte ein neues Depot mit höchstens zwei Nachkommastellen anlegen.' },
  en: { run: 'Continue up to the latest data', reason: 'has fractions of a cent', way: 'Create a new portfolio with at most two decimal places.' },
}

for (const language of ['de', 'en'] as const) {
  for (const width of [1440, 390]) {
    test(`a fraction of a cent is named as the reason for the stop at ${width}px (${language})`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, language)
      await page.goto('/depots/p')
      await page.getByRole('button', { name: texts[language].run }).click()
      const status = page.getByRole('status').filter({ hasText: texts[language].reason })
      await expect(status).toContainText(texts[language].way)
      await expect(page.getByRole('alert')).toHaveCount(0)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
      await page.screenshot({ path: shotPath(`stop-${width}-${language}.png`), fullPage: true })
    })
  }
}
