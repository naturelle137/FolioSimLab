import { expect, test } from '@playwright/test'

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
        case 'GET /api/portfolios': return json(portfolios)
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
    await page.screenshot({ path: `../docs/pr-artifacts/agent-8604-13/wizard-${width}.png`, fullPage: true })
    await page.getByRole('button', { name: 'Depot erstellen' }).click()
    await expect(page.getByText('Vergleich (Passiv)')).toBeVisible()
    expect(portfolios).toHaveLength(2)
    expect(portfolios[0]!.config.start_capital).toBe('1234.56')
    expect(portfolios[0]!.config.church_tax_rate).toBe('0.09')
    await page.getByRole('link', { name: 'Übersicht', exact: true }).click()
    await expect(page.getByText('Vergleich (Hybrid)')).toBeVisible()
    await page.screenshot({ path: `../docs/pr-artifacts/agent-8604-13/overview-${width}.png`, fullPage: true })
  })
}
