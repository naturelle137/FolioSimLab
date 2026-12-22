import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Existing depot (#256): form, CSV import, field errors and the detail view. Mocked, synthetic data.
const instrument = { instrument_id: 'SYN1', name: 'Synthetik ETF', isin: 'DE000SYNTH03', currency: 'EUR', simulatable: true, bar_count: 10, state: 'ok', gaps: [], errors: [], first_bar: '2024-01-02', last_bar: '2024-06-28', staleness_days: 0 }
// No prices at all: only usable as a position that is not tradable.
const delisted = { ...instrument, instrument_id: 'OLD', name: 'Synthetik Altwert', isin: 'DE000SYNTH09', bar_count: 0, state: 'no_data', first_bar: null, last_bar: null }
const lot = { id: 1, acquired_at: '2023-12-31T00:00:00Z', quantity: '15', cost: '187.50', currency: 'EUR' }

const opening = (id: string, payload: Record<string, unknown>) => ({ id: `p:2024-01-02:${id}`, day: '2024-01-02', kind: 'opening', outcome: 'executed', reason_key: null, config_version: 1, strategy_version: 'passive@1', payload: { instrument_id: id, value: '450', ...payload } })
// SYN1's exchange was closed on the start day; OLD has a manual price.
const openingDecisions = [opening('SYN1', { price_date: '2023-12-29', data_ref: 'bar:t:SYN1:2023-12-29' }), opening('OLD', {})]

async function setup(page: Page, scheme: 'light' | 'dark', created: Record<string, unknown>[], job: Record<string, unknown> = {}) {
  await page.emulateMedia({ colorScheme: scheme })
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    if (path === '/api/opening-positions/csv') {
      const { csv } = req.postDataJSON() as { csv: string }
      if (!csv.startsWith('isin,')) return json({ detail: 'opening.csv_invalid:1:header' }, 422)
      return json([{ isin: 'DE000SYNTH03', quantity: '123.456789', avg_cost: '71.20', acquired: '2019-04-01' }])
    }
    if (req.method() === 'POST' && path === '/api/portfolios') { created.push(req.postDataJSON()); return json({ portfolio_id: 'p' }, 201) }
    if (path === '/api/portfolios/p/advance') return json({ job_id: 'j', state: 'failed', done_days: 0, total_days: 1, error: null, ...job }, 202)
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: scheme },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/data/status': { instruments: [instrument, delisted], fx: [], fx_attribution: '', as_of: '2024-06-28' },
      '/api/portfolios': created.length ? [{ portfolio_id: 'p', name: 'Bestand', config: { strategy: { kind: 'passive' } }, last_day: null, total_value: null, unpriced_positions: 0 }] : [],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [{ day: '2024-06-28', value: '100', flags: ['opening_cost_basis_averaged', 'opening_position_not_tradable'] }], series: [] },
      '/api/compare': { portfolios: [] },
      '/api/portfolios/p/holdings': [{ instrument_id: 'OLD', quantity: '15', cost: '187.50', value: '0', pnl: '-187.50', weight: '0', price_status: 'ok', tradable: false, cost_basis_averaged: true, lots: [{ ...lot, acquired_unknown: true }] }],
      '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/p/journal': [{ sequence: 1, event_time: '2024-01-02T00:00:00Z', type: 'TransferIn', payload: { instrument_id: 'OLD', quantity: '15', cost: { amount: '187.50', currency: 'EUR' }, value: { amount: '0', currency: 'EUR' }, price: '0', acquired_on: null, tradable: false } }],
      '/api/portfolios/p/decisions': openingDecisions,
    }
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
}

const csv = (content: string) => ({ name: 'depot.csv', mimeType: 'text/csv', buffer: Buffer.from(content) })

async function noOverlap(page: Page, width: number) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  const boxes = await page.locator('form .field, form button').evaluateAll((n) => n.map((e) => e.getBoundingClientRect().toJSON() as DOMRect))
  for (const [i, a] of boxes.entries()) {
    expect(a.left).toBeGreaterThanOrEqual(0)
    expect(a.right).toBeLessThanOrEqual(width)
    for (const b of boxes.slice(i + 1)) expect(a.right <= b.left + 1 || b.right <= a.left + 1 || a.bottom <= b.top + 1 || b.bottom <= a.top + 1).toBe(true)
  }
}

for (const [width, scheme] of [[1440, 'light'], [390, 'light'], [320, 'light'], [1440, 'dark']] as const) {
  test(`take over an existing depot at ${width}px (${scheme})`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const created: Record<string, unknown>[] = []
    await setup(page, scheme, created)
    await page.goto('/depots')
    await page.getByLabel('Depotname').fill('Bestand')
    await page.getByTestId('instrument-select').selectOption('SYN1')
    await page.getByLabel('Startdatum').fill('2024-01-02')
    await page.getByTestId('opening-enabled').check()
    await expect(page.getByLabel('Zusätzliches Startkapital (€)')).toHaveValue('0')
    await page.getByTestId('opening-csv').setInputFiles(csv('nonsense'))
    await expect(page.getByRole('alert')).toContainText('Zeile 1: Kopfzeile')
    await page.getByTestId('opening-csv').setInputFiles(csv('isin,quantity,avg_cost,acquired\n'))
    await expect(page.locator('fieldset.position')).toHaveCount(1)
    await page.getByRole('button', { name: 'Weitere Position' }).click()
    const second = page.locator('fieldset.position').nth(1)
    await second.getByLabel('ISIN').fill('de000synth09')
    await second.getByLabel('Anzahl').fill('15.1234567')
    await second.getByLabel('Nicht handelbar').check()
    await second.getByLabel('Manueller Kurs').fill('0')
    await second.getByLabel('Kaufdatum').fill('2024-01-02')
    await page.getByRole('button', { name: 'Depot erstellen' }).click()
    await expect(second.getByRole('alert')).toHaveCount(3) // quantity, cost, date
    expect(created).toHaveLength(0)
    await noOverlap(page, width)
    await second.getByLabel('Anzahl').fill('15')
    await second.getByLabel('Durchschnittskosten').fill('12.50')
    await second.getByLabel('Kaufdatum').fill('')
    await noOverlap(page, width)
    expect((await new AxeBuilder({ page }).include('form').analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`form-${width}-${scheme}.png`), fullPage: true })
    await page.getByRole('button', { name: 'Depot erstellen' }).click()
    await expect(page.getByRole('link', { name: 'Bestand' })).toBeVisible()
    expect((created[0] as { config: Record<string, unknown> }).config.opening_positions).toEqual([
      { isin: 'DE000SYNTH03', quantity: '123.456789', avg_cost: '71.20', acquired: '2019-04-01', tradable: true, manual_price: null },
      { isin: 'DE000SYNTH09', quantity: '15', avg_cost: '12.50', acquired: null, tradable: false, manual_price: '0' },
    ])
  })
}

for (const width of [1440, 390]) {
  test(`existing depot detail at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await setup(page, 'light', [{}], { error: 'sim.opening_price_missing:OLD:2024-01-02' })
    await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Positionen' }).click()
    await expect(page.getByTestId('not-tradable')).toHaveText('Nicht handelbar')
    await expect(page.getByTestId('cost-averaged')).toHaveText('Durchschnittskosten')
    await page.getByRole('row', { name: /OLD/ }).locator('summary').click()
    await expect(page.locator('td details li')).toContainText('Kaufdatum unbekannt')
    await page.getByTestId('data-notices').locator('summary').click()
    await expect(page.getByText('keine Einzelkäufe', { exact: false })).toBeVisible()
    await page.getByRole('tab', { name: 'Journal' }).click()
    await expect(page.getByRole('cell', { name: 'Depotübernahme' })).toBeVisible()
    await page.getByRole('tab', { name: 'Entscheidungen' }).click()
    await page.locator('details', { hasText: 'Übernahme aus Bestandsdepot' }).locator('summary').click()
    await expect(page.getByTestId('opening-price')).toHaveText(['SYN1: übernommen mit 450,00 €, Kurs vom 29.12.2023.', 'OLD: übernommen mit 450,00 €, manueller Kurs.'])
    await page.getByRole('button', { name: 'Bis zu den neuesten Daten fortsetzen' }).click()
    await expect(page.getByRole('status')).toContainText('Für OLD gibt es weder am 02.01.2024 noch kurz davor')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: shotPath(`detail-${width}.png`), fullPage: true })
  })

  test(`take-over without a trading day is explained at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await setup(page, 'light', [{}], { error: 'sim.opening_no_trading_day:2024-01-02' })
    await page.goto('/depots/p')
    await page.getByRole('button', { name: 'Bis zu den neuesten Daten fortsetzen' }).click()
    await expect(page.getByRole('status')).toContainText('Es wurde nichts gebucht: Ab dem 02.01.2024')
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  })
}

// A German Excel (#328). The parser itself is covered in backend/tests/test_opening.py; the mock
// answers as the API does for these two files.
const EXCEL = '\ufeffisin;quantity;avg_cost;acquired\r\nDE000SYNTH03;12,5;78,40;15.03.2021\r\n'
const AMBIGUOUS = 'isin;quantity;avg_cost\r\nDE000SYNTH03;1.234;78,40\r\n'

for (const width of [1440, 390]) {
  test(`import the CSV of a German Excel at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const created: Record<string, unknown>[] = []
    await setup(page, 'light', created)
    const sent: string[] = []
    await page.route('**/api/opening-positions/csv', (route) => {
      const { csv: content } = route.request().postDataJSON() as { csv: string }
      sent.push(content)
      return content === AMBIGUOUS
        ? route.fulfill({ status: 422, json: { detail: 'opening.csv_invalid:2:quantity_format' } })
        : route.fulfill({ json: [{ isin: 'DE000SYNTH03', quantity: '12.5', avg_cost: '78.40', acquired: '2021-03-15' }] })
    })
    await page.goto('/depots')
    await page.getByLabel('Depotname').fill('Bestand')
    await page.getByTestId('instrument-select').selectOption('SYN1')
    await page.getByLabel('Startdatum').fill('2024-01-02')
    await page.getByTestId('opening-enabled').check()

    await page.getByTestId('opening-csv').setInputFiles(csv(AMBIGUOUS))
    const refused = page.getByTestId('opening').getByRole('alert')
    await expect(refused).toContainText('CSV abgelehnt, Zeile 2: Anzahl nicht lesbar oder mehrdeutig')
    await expect(refused).toContainText('ohne Tausendertrennzeichen')
    await noOverlap(page, width)
    await page.screenshot({ path: shotPath(`csv-refused-${width}.png`), fullPage: true })

    await page.getByTestId('opening-csv').setInputFiles(csv(EXCEL))
    await expect(refused).toHaveCount(0)
    const row = page.locator('fieldset.position')
    await expect(row).toHaveCount(1)
    await expect(row.getByLabel('Anzahl')).toHaveValue('12,5')
    await expect(row.getByLabel('Durchschnittskosten')).toHaveValue('78,40')
    await expect(row.getByLabel('Kaufdatum')).toHaveValue('2021-03-15')
    expect(sent.map((c) => c.replace('\ufeff', ''))).toEqual([AMBIGUOUS, EXCEL.replace('\ufeff', '')])
    await noOverlap(page, width)
    await page.screenshot({ path: shotPath(`csv-imported-${width}.png`), fullPage: true })

    await page.getByRole('button', { name: 'Depot erstellen' }).click()
    await expect(page.getByRole('link', { name: 'Bestand' })).toBeVisible()
    expect((created[0] as { config: Record<string, unknown> }).config.opening_positions).toEqual([
      { isin: 'DE000SYNTH03', quantity: '12.5', avg_cost: '78.40', acquired: '2021-03-15', tradable: true, manual_price: null },
    ])
  })
}
