import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import { shotPath } from './screenshot'

// Custom broker fee profiles (#187): create a profile in Settings, create a portfolio with it, simulate,
// see the profile's values and the resulting fees. The API is mocked with synthetic data.
const instrument = { instrument_id: 'SYN1', name: 'Synthetik ETF', bar_count: 10, state: 'ok', gaps: [], errors: [], first_bar: '2020-01-01', last_bar: '2022-12-30', staleness_days: 0 }
const example = (id: string, name: string, flat: string) => ({
  venue_fee: '0', stock_savings_plan_flat: null, stock_savings_plan_percent: null, stock_reinvest_flat: null, stock_reinvest_percent: null,
  id, name, flat, percent: '0', minimum: '0', maximum: null, savings_plan_flat: '0',
  savings_plan_percent: '0', free_savings_plans: true, is_example: true,
})
const snapshot = { name: 'Mein Broker', flat: '2.50', percent: '0.001', minimum: '3.00', maximum: '30.00', savings_plan_flat: '0', savings_plan_percent: '0.005', free_savings_plans: false, is_example: false }

for (const width of [1440, 390]) {
  test(`custom fee profile: settings -> portfolio -> ledger fees at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const profiles = [example('neobroker', 'Neobroker (example)', '1.00'), example('direktbank', 'Direktbank (example)', '4.90')]
    const created: Record<string, unknown>[] = []
    const saved: Record<string, unknown>[] = []
    await page.route('**/api/**', async (route) => {
      const req = route.request()
      const path = new URL(req.url()).pathname
      const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
      if (req.method() === 'PUT' && path === '/api/settings/fee-profiles/mein-broker') {
        const body = req.postDataJSON()
        saved.push(body)
        const out = { ...body, id: 'mein-broker', is_example: false }
        profiles.push(out)
        return json(out)
      }
      if (req.method() === 'POST' && path === '/api/portfolios') { created.push(req.postDataJSON()); return json({ portfolio_id: 'p' }, 201) }
      const responses: Record<string, unknown> = {
        '/api/settings/disclaimer': { accepted: true },
        '/api/settings/onboarding': { status: 'done', step: 'welcome' },
        '/api/settings/theme': { theme: 'light' },
        '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
        '/api/settings/storage': { data_dir: '/home/user/.local/share/FolioSimLab', portable: false, portable_flag: 'portable.flag' },
        '/api/notifications': { enabled: false, chat_id: '', events: ['daily_summary'], token_set: false, last_result: null },
        '/api/settings/fee-profiles': profiles,
        '/api/data/status': { instruments: [instrument], fx: [], fx_attribution: '', as_of: '2022-12-30' },
        '/api/portfolios': created.length ? [{ portfolio_id: 'p', name: 'Gebühren-Depot', config: { strategy: { kind: 'passive' }, broker_profile: 'mein-broker', fee_profile: snapshot }, last_day: '2021-01-04', total_value: '996.50', unpriced_positions: 0 }] : [],
        '/api/portfolios/p/performance': { metrics: { twr: '0', xirr: '0', max_drawdown: '0' }, valuations: [{ day: '2021-01-04', value: '996.50', flags: [] }], series: [] },
        '/api/compare': { portfolios: [] },
        '/api/portfolios/p/holdings': [],
        '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
        '/api/portfolios/p/journal': [
          { sequence: 1, event_time: '2021-01-04T00:00:00Z', type: 'Deposit', payload: { amount: '1000' } },
          { sequence: 2, event_time: '2021-01-04T00:00:00Z', type: 'Buy', payload: { instrument: 'SYN1', quantity: '99.65', price: '10', currency: 'EUR' } },
          { sequence: 3, event_time: '2021-01-04T00:00:00Z', type: 'Fee', payload: { amount: { amount: '3.50', currency: 'EUR' } } },
        ],
        '/api/portfolios/p/decisions': [],
      }
      return json(responses[path] ?? {}, path in responses ? 200 : 404)
    })

    // 1. Settings: add the custom profile.
    await page.goto('/einstellungen')
    await page.getByRole('button', { name: 'Profil hinzufügen' }).click()
    await page.getByLabel('Name', { exact: true }).fill('Mein Broker')
    await page.getByLabel('Fixgebühr pro Order (€)').fill('2.50')
    await page.getByLabel('Anteil am Ordervolumen (0,0025 = 0,25 %)').fill('0,001')
    await page.getByLabel('Mindestgebühr (€)').fill('3.00')
    await page.getByLabel('Höchstgebühr (€)').fill('30.00')
    await page.getByLabel('Sparplan ETF/Fonds: Anteil am Volumen').fill('0,005')
    await page.getByRole('form', { name: 'Profil hinzufügen' }).getByRole('button', { name: 'Speichern' }).click()
    await expect(page.getByRole('status').filter({ hasText: 'Gespeichert' }).first()).toBeVisible()
    expect(saved).toHaveLength(1)

    // 2. Wizard lists the stored profile (custom marked) and no longer says settings are unused.
    await page.goto('/depots')
    const select = page.getByLabel('Broker-Beispielprofil')
    await expect(select.locator('option')).toHaveText(['Neobroker', 'Direktbank', 'Mein Broker (eigenes Profil)'])
    await expect(page.getByText('noch nicht verwendet')).toHaveCount(0)
    await page.getByLabel('Depotname').fill('Gebühren-Depot')
    await page.getByLabel('Instrument').selectOption('SYN1')
    await page.getByLabel('Startdatum').fill('2021-01-01')
    await select.selectOption('mein-broker')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    expect((await new AxeBuilder({ page }).include('form').analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`wizard-${width}.png`), fullPage: true })
    await page.getByRole('button', { name: 'Depot erstellen' }).click()
    await expect(page.getByRole('link', { name: 'Gebühren-Depot' })).toBeVisible()
    expect((created[0] as { config: { broker_profile: string } }).config.broker_profile).toBe('mein-broker')

    // 3. Detail: the snapshotted values and the fee in the ledger.
    await page.getByRole('link', { name: 'Gebühren-Depot' }).click()
    await expect(page.getByTestId('fee-profile')).toContainText('Mein Broker')
    await expect(page.getByTestId('fee-profile')).toContainText('mindestens')
    await expect(page.getByTestId('fee-profile')).toContainText('höchstens')
    await page.getByRole('tab', { name: 'Journal' }).click()
    await page.getByLabel('Ereignistyp').selectOption('Fee')
    const journal = page.locator('.table-wrap').last().locator('tbody tr')
    await expect(journal).toHaveCount(1)
    await expect(journal).toContainText('3,50')
    await expect(page.getByText('{')).toHaveCount(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: shotPath(`detail-${width}.png`), fullPage: true })
  })
}
