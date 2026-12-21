import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Dividend reinvestment only at or above a minimum net amount (#342). Mocked, synthetic data.
const instrument = { instrument_id: 'SYNETF', name: 'Synthetik ETF', isin: 'DE000SYNTH03', currency: 'EUR', simulatable: true, bar_count: 10, state: 'ok', gaps: [], errors: [] }
const guard = { max_position_weight: null, max_single_stock_weight: null, max_direct_stock_allocation: null, min_cash_weight: null, max_monthly_turnover: null }
type Body = Record<string, unknown>

async function mock(page: Page, mode: string) {
  const sent: { key: string; body: Body }[] = []
  const versions: { version: number; effective_from: string; created_at: string; reason: string; strategy: Body; guardrails: Record<string, string | null> }[] = [{ version: 1, effective_from: '2024-01-02', created_at: '2024-01-02T00:00:00Z', reason: 'initial', strategy: { kind: 'hold' }, guardrails: { ...guard, reinvest_min_amount: mode === 'reinvest' ? '75' : null } }]
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const key = `${req.method()} ${path}`
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    if (req.method() !== 'GET') {
      const body = (req.postDataJSON() ?? {}) as Body
      sent.push({ key, body })
      if (key === 'POST /api/portfolios') return json({ portfolio_id: 'p' }, 201)
      if (key === 'POST /api/portfolios/p/strategy-versions') {
        const g = body.guardrails as Record<string, string | null>
        versions.push({ version: 2, effective_from: '2024-07-01', created_at: '2024-07-01T00:00:00Z', reason: body.reason as string, strategy: { kind: 'hold' }, guardrails: { ...guard, ...g } })
        return json(versions[1], 201)
      }
      return json(body)
    }
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/language': { language: 'de' },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/settings/fee-profiles': [],
      '/api/data/status': { instruments: [instrument], fx: [], fx_attribution: '', as_of: '2024-06-28' },
      '/api/portfolios': [{ portfolio_id: 'p', name: 'Synthetisches Depot', config: { start_date: '2024-01-02', strategy: { kind: 'hold' }, dividend_mode: mode }, last_day: '2024-06-28', total_value: '100', unpriced_positions: 0 }],
      '/api/portfolios/p/strategy-versions': versions,
      '/api/portfolios/p/strategy-versions/diff': [{ section: 'guardrails', key: 'reinvest_min_amount', old: '75', new: '100' }],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
      '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/journal': [],
      '/api/portfolios/p/decisions': [],
    }
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
  return { bodies: (key: string) => sent.filter((s) => s.key === key).map((s) => s.body) }
}

for (const width of [1440, 390]) {
  test.describe(`reinvestment minimum at ${width}px`, () => {
    test.use({ viewport: { width, height: 900 } })

    test('wizard: optional minimum only with reinvest, decimal comma, refuses 0', async ({ page }) => {
      const { bodies } = await mock(page, 'reinvest')
      await page.goto('/depots')
      await page.getByLabel('Depotname').fill('Mindestbetrag')
      await page.getByTestId('instrument-select').selectOption('SYNETF')
      await page.getByLabel('Startdatum').fill('2024-01-02')
      const min = page.getByLabel(/^Mindestbetrag für die Wiederanlage/)
      await expect(min).toBeVisible()
      await expect(min).toHaveValue('')
      await page.getByLabel('Dividenden').selectOption('payout')
      await expect(min).toHaveCount(0)
      await page.getByLabel('Dividenden').selectOption('reinvest')
      await min.fill('0')
      await page.getByRole('button', { name: 'Depot erstellen' }).click()
      await expect(min).toHaveAttribute('aria-invalid', 'true')
      expect(bodies('POST /api/portfolios')).toHaveLength(0)
      await page.screenshot({ path: shotPath(`reinvest-min-wizard-error-${width}.png`), fullPage: true })
      await min.fill('75,50')
      await page.screenshot({ path: shotPath(`reinvest-min-wizard-${width}.png`), fullPage: true })
      await page.getByRole('button', { name: 'Depot erstellen' }).click()
      await expect.poll(() => bodies('POST /api/portfolios').length).toBe(1)
      expect((bodies('POST /api/portfolios')[0]!.config as Body)).toMatchObject({ dividend_mode: 'reinvest', reinvest_min_amount: '75.50' })
    })

    test('wizard: empty minimum sends none', async ({ page }) => {
      const { bodies } = await mock(page, 'reinvest')
      await page.goto('/depots')
      await page.getByLabel('Depotname').fill('Ohne')
      await page.getByTestId('instrument-select').selectOption('SYNETF')
      await page.getByLabel('Startdatum').fill('2024-01-02')
      await page.getByRole('button', { name: 'Depot erstellen' }).click()
      await expect.poll(() => bodies('POST /api/portfolios').length).toBe(1)
      expect(Object.keys(bodies('POST /api/portfolios')[0]!.config as Body)).not.toContain('reinvest_min_amount')
    })

    test('strategy tab: new version with a changed minimum', async ({ page }) => {
      const { bodies } = await mock(page, 'reinvest')
      await page.goto('/depots/p')
      await page.getByRole('tab', { name: 'Strategie' }).click()
      const min = page.getByLabel('Mindestbetrag für die Wiederanlage (netto nach Steuern, €)')
      await expect(min).toHaveValue('75')
      await min.fill('100')
      await page.getByLabel('Grund der Änderung').fill('Broker-Schwelle')
      await page.getByRole('button', { name: 'Neue Version speichern' }).click()
      await expect(page.getByRole('status')).toHaveText('Neue Version gespeichert.')
      expect(bodies('POST /api/portfolios/p/strategy-versions')[0]).toMatchObject({ guardrails: { reinvest_min_amount: '100' } })
      const row = page.locator('.history li').first().locator('tbody tr').first()
      await expect(row).toContainText('Mindestbetrag für die Wiederanlage')
      await expect(row.locator('.new')).toHaveText('100')
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      await page.screenshot({ path: shotPath(`reinvest-min-strategy-${width}.png`), fullPage: true })
    })

    test('strategy tab: no field for a portfolio that pays dividends out', async ({ page }) => {
      const { bodies } = await mock(page, 'payout')
      await page.goto('/depots/p')
      await page.getByRole('tab', { name: 'Strategie' }).click()
      await expect(page.getByLabel('Grund der Änderung')).toBeVisible()
      await expect(page.getByLabel(/^Mindestbetrag für die Wiederanlage/)).toHaveCount(0)
      await page.getByLabel('Maximalgewicht je Position').fill('0.5')
      await page.getByLabel('Grund der Änderung').fill('x')
      await page.getByRole('button', { name: 'Neue Version speichern' }).click()
      await expect.poll(() => bodies('POST /api/portfolios/p/strategy-versions').length).toBe(1)
      expect(Object.keys((bodies('POST /api/portfolios/p/strategy-versions')[0]!.guardrails as Body))).not.toContain('reinvest_min_amount')
    })
  })
}
