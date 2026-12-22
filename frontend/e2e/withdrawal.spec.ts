import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Withdrawal plan UI (#169): setup form with field errors, plan summary/status and withdrawal journal rows.
// The API is mocked with synthetic data (no network, no market data).
const instrument = { instrument_id: 'SYN1', name: 'Synthetik ETF', bar_count: 10, state: 'ok', gaps: [], errors: [], first_bar: '2020-01-01', last_bar: '2022-12-30', staleness_days: 0 }
const plan = { mode: 'fixed', amount: '500.00', rate: null, indexation: null, day: 15, start: '2021-03', end: null }

async function setup(page: Page, opts: { scheme?: 'light' | 'dark'; lastDay?: string; status?: string; decisions?: unknown[]; created?: Record<string, unknown>[] } = {}) {
  await page.emulateMedia({ colorScheme: opts.scheme ?? 'light' })
  const created = opts.created ?? []
  const withdrawal = { sequence: 3, event_time: '2021-03-15T00:00:00Z', type: 'Withdrawal', payload: { amount: '500.00', currency: 'EUR' } }
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    if (req.method() === 'POST' && path === '/api/portfolios') { created.push(req.postDataJSON()); return json({ portfolio_id: 'p' }, 201) }
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: opts.scheme ?? 'light' },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/data/status': { instruments: [instrument], fx: [], fx_attribution: '', as_of: '2022-12-30' },
      '/api/portfolios': created.length ? [{ portfolio_id: 'p', name: 'Entnahme-Depot', config: { strategy: { kind: 'passive' }, withdrawal: plan }, withdrawal_status: opts.status ?? 'active', last_day: opts.lastDay ?? '2021-06-30', total_value: '9000.00', unpriced_positions: 0 }] : [],
      '/api/portfolios/p/performance': { metrics: { twr: '0.01', xirr: '0.01', max_drawdown: '-0.03' }, valuations: [{ day: '2021-06-30', value: '9000', flags: [] }], series: [] },
      '/api/compare': { portfolios: [] },
      '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/p/journal': [
        { sequence: 1, event_time: '2021-01-01T00:00:00Z', type: 'Deposit', payload: { amount: '10000' } },
        { sequence: 2, event_time: '2021-03-15T00:00:00Z', type: 'Sell', payload: { instrument: 'SYN1', quantity: '5', price: '100', currency: 'EUR' } },
        { sequence: 4, event_time: '2021-03-15T00:00:00Z', type: 'Fee', payload: { amount: '1.50' } },
        { sequence: 5, event_time: '2021-03-15T00:00:00Z', type: 'TaxPaid', payload: { amount: '3.20' } },
        withdrawal,
      ],
      '/api/portfolios/p/decisions': opts.decisions ?? [],
    }
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
  return created
}

for (const [width, scheme] of [[1440, 'light'], [390, 'light'], [1440, 'dark']] as const) {
  test(`create a portfolio with a withdrawal plan at ${width}px (${scheme})`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const created: Record<string, unknown>[] = []
    await setup(page, { scheme, created })
    await page.goto('/depots')
    await page.getByLabel('Depotname').fill('Entnahme-Depot')
    await page.getByLabel('Instrument').selectOption('SYN1')
    await page.getByLabel('Startdatum').fill('2021-01-01')
    await page.getByTestId('wd-enabled').check()
    await expect(page.getByText('keine Anlageberatung', { exact: false }).first()).toBeVisible()
    // invalid input: field errors, nothing is sent
    await page.getByLabel('Monatliche Entnahme (€)').fill('0')
    await page.getByLabel('Entnahme: Tag im Monat').fill('32')
    await page.getByRole('button', { name: 'Depot erstellen' }).click()
    await expect(page.locator('#wd-amount-error')).toContainText('größer 0')
    await expect(page.locator('#wd-day-error')).toContainText('1 bis 31')
    await expect(page.locator('#wd-start-error')).toContainText('ersten Monat')
    expect(created).toHaveLength(0)
    // modes switch the fields
    await page.getByLabel('Entnahmeart').selectOption('percent')
    await expect(page.getByLabel('Entnahmerate (% p. a.)')).toBeVisible()
    await expect(page.getByLabel('Monatliche Entnahme (€)')).toHaveCount(0)
    await page.getByLabel('Entnahmeart').selectOption('indexed')
    await expect(page.getByLabel('Jährliche Steigerung im Januar (%)')).toBeVisible()
    await page.getByLabel('Entnahmeart').selectOption('fixed')
    await page.getByLabel('Monatliche Entnahme (€)').fill('500')
    await page.getByLabel('Entnahme: Tag im Monat').fill('15')
    await page.getByLabel('Erster Entnahmemonat').fill('2021-03')
    await page.getByLabel('Letzter Entnahmemonat (optional)').fill('2021-02')
    await page.getByRole('button', { name: 'Depot erstellen' }).click()
    await expect(page.locator('#wd-end-error')).toBeVisible()
    expect(created).toHaveLength(0)
    await page.getByLabel('Letzter Entnahmemonat (optional)').fill('')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const boxes = await page.locator('form .field').evaluateAll(n => n.map((e) => { const r = e.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right } }))
    for (const [i, b] of boxes.entries()) { expect(b.left).toBeGreaterThanOrEqual(0); expect(b.right).toBeLessThanOrEqual(width); if (i) expect(b.top).toBeGreaterThanOrEqual(boxes[i - 1]!.bottom - 1) }
    expect((await new AxeBuilder({ page }).include('form').analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`form-${width}-${scheme}.png`), fullPage: true })
    await page.getByRole('button', { name: 'Depot erstellen' }).click()
    await expect(page.getByRole('link', { name: 'Entnahme-Depot' })).toBeVisible()
    const config = (created[0] as { config: Record<string, unknown> }).config
    expect(config.withdrawal).toEqual({ mode: 'fixed', amount: '500', rate: null, indexation: null, day: 15, start: '2021-03', end: null })
  })
}

test('comparison group passes the plan to both portfolios', async ({ page }) => {
  const created: Record<string, unknown>[] = []
  await setup(page, { created })
  await page.route('**/api/data/status', r => r.fulfill({ json: { instruments: [instrument, { ...instrument, instrument_id: 'SYN2', name: 'Synthetik Aktie' }], fx: [], fx_attribution: '', as_of: '2022-12-30' } }))
  await page.goto('/depots')
  await page.getByLabel('Depotname').fill('V')
  await page.getByLabel('Instrument').selectOption('SYN1')
  await page.getByLabel('Startdatum').fill('2021-01-01')
  await page.getByTestId('wd-enabled').check()
  await page.getByLabel('Entnahmeart').selectOption('percent')
  await page.getByLabel('Entnahmerate (% p. a.)').fill('4')
  await page.getByLabel('Erster Entnahmemonat').fill('2021-03')
  await page.getByLabel('Vergleichsgruppe', { exact: false }).check()
  await page.getByLabel('Weitere Instrumente', { exact: false }).selectOption('SYN2')
  await page.getByRole('button', { name: 'Depot erstellen' }).click()
  await expect.poll(() => created.length).toBe(2)
  for (const c of created as { config: { withdrawal: unknown } }[]) expect(c.config.withdrawal).toEqual({ mode: 'percent', amount: '0', rate: '4', indexation: null, day: 1, start: '2021-03', end: null })
})

const cases = [
  { name: 'active', lastDay: '2021-06-30', status: 'active', text: 'Läuft' },
  { name: 'not-started', lastDay: '2021-01-31', status: 'active', text: 'Noch nicht begonnen' },
  { name: 'shortfall', lastDay: '2021-08-31', status: 'shortfall', text: 'seit 05.2021', decisions: [{ id: 'd', config_version: 1, day: '2021-05-15', kind: 'withdrawal', outcome: 'shortfall', reason_key: 'withdrawal_shortfall', payload: {} }] },
]
for (const [width, scheme] of [[1440, 'light'], [390, 'light'], [1440, 'dark']] as const) {
  for (const c of cases) {
    test(`plan status ${c.name} at ${width}px (${scheme})`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await setup(page, { scheme, created: [{}], lastDay: c.lastDay, status: c.status, decisions: c.decisions })
      await page.goto('/depots/p')
      const box = page.getByTestId('withdrawal-plan')
      await expect(box).toContainText('500,00')
      await expect(box).toContainText('ab 03.2021')
      await expect(page.getByTestId('withdrawal-status')).toContainText(c.text)
      if (c.name !== 'active') return
      await page.getByRole('tab', { name: 'Journal' }).click()
      await expect(page.getByRole('cell', { name: 'Auszahlung' })).toBeVisible()
      await expect(page.getByRole('cell', { name: 'Verkauf', exact: true })).toBeVisible()
      await expect(page.getByRole('cell', { name: 'Gebühr', exact: true })).toBeVisible()
      await expect(page.getByRole('cell', { name: 'Steuerzahlung' })).toBeVisible()
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
      await page.screenshot({ path: shotPath(`detail-${width}-${scheme}.png`), fullPage: true })
    })
  }
}
for (const [width, lang, text] of [[1440, 'de', 'Nicht verkauft'], [390, 'de', 'Nicht verkauft'], [390, 'en', 'Not sold']] as const) {
  test(`positions left out of a withdrawal at ${width}px (${lang})`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const sales = { key: 'withdrawal:2021-05', amount: '500.00', paid: '500.00', left_out: ['SYN-KLEINSTPOSITION-1', 'SYN2'] }
    await setup(page, { created: [{}], decisions: [{ id: 'd', config_version: 1, day: '2021-05-15', kind: 'withdrawal', outcome: 'executed', reason_key: 'withdrawal_sold_to_fund', payload: sales }] })
    await page.route('**/api/settings/language', r => r.fulfill({ json: { language: lang } }))
    await page.addInitScript(l => localStorage.setItem('foliosimlab.language', l), lang)
    await page.goto('/depots/p')
    await page.getByRole('tab', { name: lang === 'de' ? 'Entscheidungen' : 'Decisions' }).click()
    const note = page.getByTestId('left-out')
    await expect(note).toContainText(text)
    await expect(note).toContainText('SYN-KLEINSTPOSITION-1, SYN2')
    const card = note.locator('xpath=ancestor::section[1]')
    const [n, c] = [await note.boundingBox(), await card.boundingBox()]
    expect(n!.x + n!.width).toBeLessThanOrEqual(c!.x + c!.width + 1)
    expect(await note.evaluate(e => e.scrollWidth <= e.clientWidth)).toBe(true)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await card.screenshot({ path: shotPath(`left-out-${width}-${lang}.png`) })
  })
}
test('plan ended after its last month', async ({ page }) => {
  await setup(page, { created: [{}], lastDay: '2022-12-30' })
  await page.route('**/api/portfolios', r => r.fulfill({ json: [{ portfolio_id: 'p', name: 'E', config: { strategy: { kind: 'passive' }, withdrawal: { ...plan, end: '2021-12' } }, withdrawal_status: 'active', last_day: '2022-12-30', total_value: '1', unpriced_positions: 0 }] }))
  await page.goto('/depots/p')
  await expect(page.getByTestId('withdrawal-status')).toContainText('Beendet')
  await expect(page.getByTestId('withdrawal-plan')).toContainText('bis 12.2021')
})
