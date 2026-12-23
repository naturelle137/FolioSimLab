import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// Synthetic data; the API is mocked.
async function mock(page: Page) {
  const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '10000.00', unpriced_positions: 0 }
  const plan = (amount: string, extra = {}) => ({ id: 'a', instrument_id: 'SYN1', amount, day: 1, start: '2021-01', end: null, pause_start: null, pause_end: null, ...extra })
  const responses: Record<string, unknown> = {
    '/api/settings/disclaimer': { accepted: true }, '/api/settings/onboarding': { status: 'done', step: 'welcome' },
    '/api/portfolios': [portfolio], '/api/data/status': { instruments: [] },
    '/api/research/models': [],
    '/api/research/benchmarks': [], '/api/research/reports': { reports: [], unreadable: [] }, '/api/research/forecasts': { reports: [], unreadable: [] },
    '/api/knowledge/documents': [],
    '/api/portfolios/p/summary': { portfolio_id: 'p', name: 'Synthetisches Depot', day: '2021-06-04', value: '10000.00' },
    '/api/portfolios/p/savings-plans': { savings_amount: '0', savings_day: 1, versions: [{ version: 1, effective_from: '2021-01', reason: 'x', plans: [plan('150.00'), plan('25.50'), plan('99.00', { end: '2021-03' }), plan('77.00', { pause_start: '2021-05' })] }] },
    '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] }, '/api/portfolios/p/holdings': [],
    '/api/portfolios/p/journal': [], '/api/portfolios/p/decisions': [], '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
  }
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname
    return route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
}

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test.describe(`lab area at ${width}px`, () => {
    test.beforeEach(async ({ page }) => { await page.setViewportSize({ width, height }) })

    test('hidden by default, enabled in Settings, shows tabs', async ({ page }) => {
      await mock(page)
      await page.goto('/')
      const nav = page.getByRole('navigation', { name: 'Hauptnavigation' })
      await expect(nav.getByRole('link', { name: 'Depots' })).toBeVisible()
      await expect(nav.getByRole('link', { name: 'Labor' })).toHaveCount(0)
      await expect(nav.getByRole('link', { name: 'Forschung' })).toHaveCount(0)
      await page.goto('/einstellungen')
      await page.getByTestId('lab-toggle').check()
      await page.goto('/')
      await nav.getByRole('link', { name: 'Labor' }).click()
      await expect(page).toHaveURL(/\/forschung$/)
      const tabs = page.getByTestId('lab-tabs')
      await tabs.getByRole('link', { name: 'Wissen' }).click()
      await expect(page).toHaveURL(/\/wissen$/)
      await expect(nav.getByRole('link', { name: 'Labor' })).toHaveAttribute('aria-current', 'page')
      await page.goto('/forschung')
      await expect(page.getByTestId('forecast-empty')).toBeVisible()
      await expect(page.locator('main code')).toHaveCount(0)
      await expect(page.getByTestId('forecast-empty')).not.toContainText('foliosimlab')
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      const axe = await new AxeBuilder({ page }).analyze()
      expect(axe.violations).toEqual([])
      await page.screenshot({ path: shotPath(`lab-${width}.png`), fullPage: true })
    })

    test('stays in the navigation once a lab page was opened', async ({ page }) => {
      await mock(page)
      await page.goto('/wissen')
      await page.goto('/')
      await expect(page.getByRole('navigation', { name: 'Hauptnavigation' }).getByRole('link', { name: 'Labor' })).toBeVisible()
    })

    test('projection form is pre-filled from the depot', async ({ page }) => {
      await mock(page)
      await page.goto('/depots/p')
      await page.getByRole('tab', { name: 'Analyse' }).click()
      const panel = page.getByTestId('projection')
      await expect(panel.getByTestId('projection-start')).toContainText('10.000,00')
      await expect(panel.getByLabel('Monatliche Sparrate (€)')).toHaveValue('175.5')
      await expect(panel.getByTestId('projection-prefilled')).toBeVisible()
      await panel.screenshot({ path: shotPath(`projection-prefilled-${width}.png`) })
    })
  })
}
