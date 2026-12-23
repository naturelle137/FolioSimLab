import { expect, test } from './test'
import { shotPath } from './screenshot'

for (const width of [1440, 390]) {
  test(`portfolio journey at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '1600.00', unpriced_positions: 0 }
    await page.route('**/api/**', async route => {
      const path = new URL(route.request().url()).pathname
      if (path === '/api/portfolios/p/advance') {
        expect(route.request().postDataJSON()).toEqual({ to: '2021-12-31' })
        return route.fulfill({ json: { job_id: 'j', state: 'running', done_days: 0, total_days: 1 } })
      }
      const responses: Record<string, unknown> = {
        '/api/jobs/j': { job_id: 'j', state: 'done', done_days: 1, total_days: 1 },
        '/api/settings/disclaimer': { accepted: true },
        '/api/portfolios': [portfolio],
        '/api/data/status': { instruments: [{ state: 'stale' }] },
        '/api/portfolios/p/performance': { metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' }, valuations: [{ day: '2021-06-04', value: '1600', flags: ['vorabpauschale_not_modelled'] }], series: [{ day: '2021-06-04', value: '1' }] },
        '/api/compare': { portfolios: [{ portfolio_id: 'p', series: [{ day: '2021-06-04', value: '1' }], metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' }, split_closed_day_valuations: [] }] },
        '/api/portfolios/p/holdings': [{ instrument_id: 'SYN', quantity: '160', cost: '1500', value: '1600', pnl: '100', weight: '1', price_status: 'ok', lots: [{ id: 1, acquired_at: '2021-01-01T00:00:00Z', quantity: '160', cost: '1500', currency: 'EUR' }] }],
        '/api/portfolios/p/journal': [{ sequence: 1, event_time: '2021-01-01T00:00:00Z', type: 'Deposit', payload: { amount: '1500', instrument: 'SYN' } }, { sequence: 2, event_time: '2021-01-02T00:00:00Z', type: 'Buy', payload: { instrument: 'SYN' } }],
        '/api/portfolios/p/decisions': [{ id: '1', day: '2021-06-04', kind: 'strategy', outcome: 'hold', reason_key: 'strategy.hold', payload: { rationale: 'synthetic', alternatives: [{ action: 'sell', instrument_id: 'SYN', excess: '12.5', reason_key: 'taxable_sell_avoided' }] } }],
      }
      await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
    })
    await page.goto('/')
    await expect(page.getByText('Marktdaten sind unvollständig oder veraltet.')).toBeVisible()
    await expect(page.getByRole('link', { name: 'Synthetisches Depot' })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: shotPath(`overview-${width}.png`), fullPage: true })
    await page.getByRole('link', { name: 'Synthetisches Depot' }).click()
    await page.getByRole('tab', { name: 'Positionen' }).click()
  await expect(page.getByRole('heading', { name: 'Positionen' })).toBeVisible()
    await page.getByRole('row', { name: /SYN/ }).locator('summary').click()
    await expect(page.locator('td details li')).toContainText('01.01.2021')
    await page.getByLabel('Bis Datum').fill('2021-12-31')
    await page.getByRole('button', { name: 'Simulation fortsetzen', exact: true }).click()
    await expect(page.getByRole('status')).toContainText('1 von 1')
    await page.getByRole('tab', { name: 'Journal' }).click()
    await page.getByLabel('Ereignistyp').selectOption('Buy')
    await expect(page.locator('table.journal tbody').locator('tr')).toHaveCount(1)
    await page.getByTestId('data-notices').locator('summary').click()
    await expect(page.getByText('Vorabpauschale nicht modelliert')).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const sections = await page.locator('main section').evaluateAll(nodes => nodes.map(n => { const r = n.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right } }))
    for (let i = 0; i < sections.length; i++) {
      expect(sections[i].left).toBeGreaterThanOrEqual(0)
      expect(sections[i].right).toBeLessThanOrEqual(width)
      if (i) expect(sections[i].top).toBeGreaterThanOrEqual(sections[i - 1].bottom)
    }
    await page.getByRole('tab', { name: 'Entscheidungen' }).click()
    await expect(page.getByText('Steuerpflichtiger Verkauf vermieden')).toBeVisible()
    await expect(page.locator('pre')).toHaveCount(0)
    await expect(page.getByText('{')).toHaveCount(0)
    await page.screenshot({ path: shotPath(`detail-${width}.png`), fullPage: true })
  })
}

for (const width of [1440, 390]) {
  test(`create comparison after first run (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    let accepted = false
    let updated = false
    const portfolios: { portfolio_id: string; name: string; config: Record<string, unknown> }[] = []
    await page.route('**/api/**', async (route) => {
      const req = route.request()
      const key = `${req.method()} ${new URL(req.url()).pathname}`
      const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
      switch (key) {
        case 'GET /api/settings/disclaimer': return json({ accepted })
        case 'PUT /api/settings/disclaimer': accepted = true; return json({ accepted })
        case 'GET /api/settings/tax-profile': return json({ church_tax_rate: '0.09', joint: true, freistellungsauftrag_share: '0.5' })
        case 'GET /api/portfolios': return json(new URL(req.url()).searchParams.get('archived') === 'true' ? [] : portfolios)
        case 'POST /api/portfolios': {
          const body = req.postDataJSON()
          portfolios.push({ ...body, portfolio_id: String(portfolios.length + 1) })
          return json({ portfolio_id: String(portfolios.length) }, 201)
        }
        case 'GET /api/data/status': return json({ instruments: updated ? [{ instrument_id: 'SYN1', name: 'Synthetik ETF', bar_count: 10, state: 'ok', gaps: [], errors: [], first_bar: '2020-01-01', last_bar: '2020-01-10', staleness_days: 0 }, { instrument_id: 'SYN2', name: 'Synthetik Aktie', bar_count: 10, state: 'ok', gaps: [], errors: [], first_bar: '2020-01-01', last_bar: '2020-01-10', staleness_days: 0 }] : [], fx: [], fx_attribution: '', as_of: '2020-01-10' })
        case 'POST /api/data/update': updated = true; return json({ state: 'running', total: 1, done: 0, current: 'SYN1', errors: [] }, 202)
        case 'GET /api/data/update': return json({ state: updated ? 'done' : 'idle', total: 1, done: 1, current: null, errors: [] })
        default: return json({}, 404)
      }
    })
    await page.goto('/')
    await page.getByRole('dialog').getByRole('button').click()
    await page.getByRole('link', { name: 'Daten', exact: true }).click()
    await page.getByRole('button', { name: 'Daten aktualisieren' }).click()
    await expect(page.getByText('Aktualisierung beendet: 1 von 1')).toBeVisible()
    await page.getByRole('link', { name: 'Depots', exact: true }).click()
    await page.getByLabel('Depotname').fill('Vergleich')
    await page.getByLabel('Instrument').selectOption('SYN1')
    await page.getByLabel('Startdatum').fill('2020-01-01')
    await page.getByLabel('Startkapital (€)').fill('1234.56')
    await page.getByLabel('Monatlicher Sparbetrag (€)').fill('50.25')
    await page.getByLabel('Vergleichsgruppe', { exact: false }).check()
    await page.getByLabel('Weitere Instrumente', { exact: false }).selectOption('SYN2')
    const fields = page.locator('form .field')
    const boxes = await fields.evaluateAll((elements) => elements.map((element) => {
      const rect = element.getBoundingClientRect()
      return { top: rect.top, bottom: rect.bottom, left: rect.left, right: rect.right }
    }))
    for (let i = 0; i < boxes.length; i++) {
      expect(boxes[i]!.left).toBeGreaterThanOrEqual(0)
      expect(boxes[i]!.right).toBeLessThanOrEqual(width)
      if (i) expect(boxes[i]!.top).toBeGreaterThanOrEqual(boxes[i - 1]!.bottom - 1)
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const nav = (await page.locator('nav').boundingBox())!
    const main = (await page.locator('main').boundingBox())!
    expect(nav.y + nav.height <= main.y + 1 || nav.x + nav.width <= main.x + 1).toBe(true)
    await page.screenshot({ path: shotPath(`import/wizard-${width}.png`), fullPage: true })
    await page.getByRole('button', { name: 'Depot erstellen' }).click()
    await expect(page.getByText('Vergleich (Passiv)')).toBeVisible()
    expect(portfolios).toHaveLength(2)
    expect(portfolios[0]!.config.start_capital).toBe('1234.56')
    expect(portfolios[0]!.config.church_tax_rate).toBe('0.09')
    await page.getByRole('link', { name: 'Übersicht', exact: true }).click()
    await expect(page.getByText('Vergleich (Hybrid)')).toBeVisible()
    await page.screenshot({ path: shotPath(`import/overview-${width}.png`), fullPage: true })
  })
}

// Indices just below 1 (first-day costs, #283) must stay distinguishable.
test('overview comparison shows first-day costs below the common base', async ({ page }) => {
  const portfolios = ['a', 'b'].map(id => ({ portfolio_id: id, name: `Depot ${id}`, config: { strategy: { kind: 'passive' } }, last_day: '2021-01-04', total_value: '990', unpriced_positions: 0 }))
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/portfolios': portfolios,
      '/api/data/status': { instruments: [] },
      ...Object.fromEntries(portfolios.map(p => [`/api/portfolios/${p.portfolio_id}/decisions`, []])),
      '/api/compare': { portfolios: ['0.9926', '0.99'].map((value, i) => ({ portfolio_id: portfolios[i]!.portfolio_id, series: [{ day: '2021-01-04', value }], metrics: {}, split_closed_day_valuations: [] })) },
    }
    await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
  await page.goto('/')
  await page.getByText('Diagrammdaten als Tabelle').click()
  await expect(page.getByRole('cell', { name: '0,9926', exact: true })).toBeVisible()
  await expect(page.getByRole('cell', { name: '0,99', exact: true })).toBeVisible()
})
