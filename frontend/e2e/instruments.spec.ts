import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Synthetic data; the backend contract is covered by backend/tests/test_instruments.py.

const row = (instrument_id: string, name: string, extra: object = {}) => ({
  instrument_id, name, currency: 'EUR', simulatable: true, state: 'ok', first_bar: '2015-01-02', last_bar: '2026-12-18',
  bar_count: 2900, staleness_days: 1, gaps: [], errors: [], user_added: false, manual: false, ...extra,
})

async function mockApi(page: Page) {
  const own: Record<string, unknown>[] = []
  const prices: { day: string; price: string }[] = []
  const posted: unknown[] = []
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    if (path === '/api/settings/disclaimer') return json({ accepted: true })
    if (path === '/api/settings/onboarding') return json({ status: 'done', step: 'portfolio' })
    if (path === '/api/data/update') return json({ state: 'idle', total: 0, done: 0, current: null, errors: [] })
    if (path === '/api/data/status')
      return json({ as_of: '2026-12-19', fx: [], fx_attribution: 'Europäische Zentralbank', instruments: [
        row('DE0007164600', 'SAP'),
        ...own.map((i) => row(i.instrument_id as string, i.name as string, { user_added: true, manual: prices.length > 0 && i.ticker === null && i.home_ticker === null,
          derived: i.ticker === null && i.home_ticker !== null, derived_days: 1886 })),
      ] })
    if (path === '/api/instruments/suggest')
      return json({ name: 'Synthetic Motors Incorporated', type: 'equity',
        listings: [
          { ticker: 'SYN0.DE', name: 'Synthetic Motors Incorporated', exchange: 'XETRA' },
          { ticker: 'SYN0.F', name: 'Synthetic Motors Incorporated', exchange: 'Frankfurt' },
        ],
        home: [{ ticker: 'SYNM', name: 'Synthetic Motors Incorporated', exchange: 'NASDAQ' }] })
    if (path === '/api/instruments' && req.method() === 'GET') return json(own)
    if (path === '/api/instruments') {
      const body = req.postDataJSON()
      posted.push(body)
      if (body.ticker === 'BAD.DE') return json({ detail: 'instrument.ticker_no_data' }, 422)
      const instrument = { instrument_id: body.isin, name: body.name, ticker: body.ticker, home_ticker: body.home_ticker,
        data_from: body.ticker ? '2019-07-01' : null, manual_prices: !body.ticker && !body.home_ticker }
      own.push(instrument)
      const warnings = body.ticker ? ['instrument.warning.history_cut'] : body.home_ticker ? ['instrument.warning.derived_prices'] : []
      return json({ instrument, bars: body.ticker || body.home_ticker ? 1886 : 0, warnings }, 201)
    }
    const price = path.match(/^\/api\/instruments\/[^/]+\/prices(?:\/(.+))?$/)
    if (price && req.method() === 'DELETE') {
      prices.splice(prices.findIndex((p) => p.day === price[1]), 1)
      return route.fulfill({ status: 204 })
    }
    if (price && req.method() === 'POST') {
      posted.push(req.postDataJSON())
      prices.unshift(req.postDataJSON())
      return route.fulfill({ status: 204 })
    }
    if (price) return json(prices)
    return json({}, 404)
  })
  return posted
}

/** Nothing scrolls sideways and no form control leaves its card or covers another one. */
async function layoutFits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  const broken = await page.evaluate(() => {
    const out: string[] = []
    for (const form of document.querySelectorAll('[data-testid="instrument-form"], [data-testid="price-form"]')) {
      const card = form.closest('section')!.getBoundingClientRect()
      const controls = [...form.querySelectorAll('input, select, button')].map((el) => ({ el, r: el.getBoundingClientRect() }))
      for (const [n, a] of controls.entries()) {
        if (a.r.left < card.left || a.r.right > card.right + 0.5) out.push(`outside: ${a.el.outerHTML}`)
        if (a.el.tagName !== 'BUTTON' && a.r.width < 120) out.push(`squeezed: ${a.el.outerHTML}`)
        for (const b of controls.slice(n + 1))
          if (a.r.left < b.r.right - 0.5 && b.r.left < a.r.right - 0.5 && a.r.top < b.r.bottom - 0.5 && b.r.top < a.r.bottom - 0.5)
            out.push(`overlap: ${a.el.outerHTML} / ${b.el.outerHTML}`)
      }
    }
    return out
  })
  expect(broken).toEqual([])
}

const axe = async (page: Page) => expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test(`add a share with a suggested ticker (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const posted = await mockApi(page)
    await page.goto('/daten')
    const form = page.getByTestId('instrument-form')
    await form.getByLabel('ISIN').fill('US0000000002')
    await form.getByRole('button', { name: 'Ticker vorschlagen' }).click()
    await form.getByRole('button', { name: /^SYN0\.DE/ }).click()
    await form.getByRole('button', { name: /^SYNM/ }).click()
    await expect(form.getByLabel('Name')).toHaveValue('Synthetic Motors Incorporated')
    await expect(form.getByLabel('Yahoo-Ticker in EUR (z. B. .DE)')).toHaveValue('SYN0.DE')
    await expect(form.getByLabel('Yahoo-Ticker der Heimatbörse')).toHaveValue('SYNM')
    await form.getByLabel('Quellenland der Dividenden (z. B. US)').fill('US')
    await layoutFits(page)
    await axe(page)
    await page.screenshot({ path: shotPath(`suggestions-${width}.png`), fullPage: true })
    await form.getByRole('button', { name: 'Prüfen und speichern' }).click()
    await expect(page.getByText('„Synthetic Motors Incorporated“ gespeichert, 1886 Tageskurse geladen.')).toBeVisible()
    await expect(page.getByText('Kurse erst ab 2019-07-01 nutzbar')).toBeVisible()
    await expect(page.locator('tbody tr').filter({ hasText: 'US0000000002' })).toContainText('Eigenes')
    expect(posted[0]).toEqual({ isin: 'US0000000002', name: 'Synthetic Motors Incorporated', type: 'equity',
      fund_tax_type: null, dividend_country: 'US', ticker: 'SYN0.DE', home_ticker: 'SYNM' })
    await layoutFits(page)
  })

  test(`a share without a EUR listing is derived from its home listing (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const posted = await mockApi(page)
    await page.goto('/daten')
    const form = page.getByTestId('instrument-form')
    await form.getByLabel('ISIN').fill('US0000000002')
    await form.getByRole('button', { name: 'Ticker vorschlagen' }).click()
    await form.getByRole('button', { name: /^SYNM/ }).click()
    await form.getByLabel('Quellenland der Dividenden (z. B. US)').fill('US')
    await expect(form.getByLabel('Yahoo-Ticker in EUR (z. B. .DE)')).toHaveValue('')
    await form.getByRole('button', { name: 'Prüfen und speichern' }).click()
    await expect(page.getByText('„Synthetic Motors Incorporated“ gespeichert, 1886 Tageskurse geladen.')).toBeVisible()
    await expect(page.getByText('Die Kurse in EUR werden aus der Heimatbörse und dem EZB-Referenzkurs desselben Tages abgeleitet')).toBeVisible()
    expect(posted[0]).toMatchObject({ ticker: null, home_ticker: 'SYNM' })
    await expect(page.getByTestId('price-form')).toHaveCount(0) // no manual prices for a derived share
    const status = page.locator('tbody tr').filter({ hasText: 'US0000000002' })
    await expect(status.getByTestId('derived-tag')).toHaveText('Kurse abgeleitet')
    await expect(status).not.toContainText('Manuelle Kurse')
    await layoutFits(page)
    await axe(page)
    await page.screenshot({ path: shotPath(`derived-${width}.png`), fullPage: true })
  })

  test(`an instrument without market data takes manual prices (${width}px)`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const posted = await mockApi(page)
    await page.goto('/daten')
    const form = page.getByTestId('instrument-form')
    await form.getByLabel('ISIN').fill('DE000A000002')
    await form.getByLabel('Name').fill('Synthetik Beteiligung AG')
    await form.getByLabel('Art').selectOption('etf')
    await form.getByLabel('Fondsart für die Steuer (Teilfreistellung)').selectOption('mixed_fund')
    await form.getByLabel('Yahoo-Ticker in EUR (z. B. .DE)').fill('BAD.DE')
    await form.getByRole('button', { name: 'Prüfen und speichern' }).click()
    await expect(page.getByRole('alert')).toHaveText('Der Ticker liefert keine Tageskurse.')
    await form.getByLabel('Yahoo-Ticker in EUR (z. B. .DE)').fill('')
    await form.getByRole('button', { name: 'Prüfen und speichern' }).click()
    await expect(page.getByText('„Synthetik Beteiligung AG“ gespeichert. Bitte unten Kurse erfassen.')).toBeVisible()

    const prices = page.getByTestId('price-form')
    await expect(prices.getByLabel('Instrument')).toHaveValue('DE000A000002')
    await prices.getByLabel('Datum').fill('2024-03-01')
    await prices.getByLabel('Kurs in EUR').fill('1.234')
    await prices.getByRole('button', { name: 'Kurs speichern' }).click()
    await expect(page.getByRole('alert')).toContainText('ohne Tausendertrennzeichen') // ambiguous in German
    await prices.getByLabel('Kurs in EUR').fill('1234,56')
    await prices.getByRole('button', { name: 'Kurs speichern' }).click()
    const table = page.getByTestId('manual-prices')
    await expect(table.getByRole('row').nth(1)).toContainText('1234,56')
    expect(posted.at(-1)).toEqual({ day: '2024-03-01', price: '1234.56' })
    await expect(page.locator('tbody tr').filter({ hasText: 'DE000A000002' }).first()).toContainText('Manuelle Kurse')
    await layoutFits(page)
    await axe(page)
    await page.screenshot({ path: shotPath(`manual-${width}.png`), fullPage: true })
    await table.getByRole('button', { name: 'Kurs vom 2024-03-01 löschen' }).click()
    await expect(table).toHaveCount(0)
  })
}
