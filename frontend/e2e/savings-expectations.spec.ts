import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Savings-plan instalments of a real depot are "erwartet" until the broker's execution is entered
// (#381). Mocked API with synthetic data; the contract (nothing booked before, golden figures) is
// covered by backend/tests/test_savings_expectations.py.
const instrument = { instrument_id: 'SYN1', name: 'Synthetik ETF', isin: 'DE000SYNTH03', currency: 'EUR', simulatable: true, bar_count: 10, state: 'ok', gaps: [], errors: [], first_bar: '2024-01-02', last_bar: '2024-06-28', staleness_days: 0 }
const expected = [{ key: 'savings:1:2024-06', instrument_id: 'SYN1', name: 'Synthetik ETF', due: '2024-06-03', amount: '100.00' }]

const dividend = (n: number) => ({ key: `action:t:SYN1:2024-0${n}-10:dividend`, instrument_id: 'SYN1', name: 'Synthetik ETF', due: `2024-0${n}-10`, gross: '6.00', withholding: '0.90', kapest: '0.60', soli: '0.03', kist: '0.00', net: '4.47' })

interface Calls { confirm: { key: string | null; body: unknown }[]; fail: (string | null)[]; patch: unknown[]; bulk: unknown[]; bookings: unknown[] }

async function setup(page: Page, calls: Calls, refusal?: string, start = { savings: expected, dividends: [] as ReturnType<typeof dividend>[] }) {
  let items = start.savings
  let dividends = start.dividends
  let auto = false
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    const depot = () => ({ portfolio_id: 'r', name: 'Mein Depot', kind: 'real', archived: false, auto_confirm_savings: auto, expected_savings: items, expected_dividends: dividends, config: { strategy: { kind: 'passive' }, start_date: '2024-01-02', instruments: ['SYN1'] }, last_day: '2024-06-28', total_value: '1000.00', unpriced_positions: 0, cash: {}, positions: [] })
    if (path === '/api/portfolios/r/savings-expectations/confirm' && req.method() === 'POST') {
      calls.confirm.push({ key: url.searchParams.get('key'), body: req.postDataJSON() })
      if (refusal) return json({ detail: refusal }, 422)
      items = []
      return json({ sequences: [7, 8], reversed: [], estimated_taxes: 0 }, 201)
    }
    if (path === '/api/portfolios/r/savings-expectations/fail' && req.method() === 'POST') {
      calls.fail.push(url.searchParams.get('key'))
      items = []
      return json({ key: 'x', status: 'failed' }, 201)
    }
    if (path === '/api/portfolios/r/open-items' && req.method() === 'POST') {
      calls.bulk.push(req.postDataJSON())
      const body = req.postDataJSON() as { savings: string[]; dividends: string[] }
      items = items.filter(i => !body.savings.includes(i.key))
      dividends = dividends.filter(i => !body.dividends.includes(i.key))
      return json({ done: body.savings.length + body.dividends.length, failed: [] }, 201)
    }
    if (path === '/api/portfolios/r/real-bookings' && req.method() === 'POST') {
      calls.bookings.push(req.postDataJSON())
      dividends = []
      return json({ sequences: [9], reversed: [], estimated_taxes: 0 }, 201)
    }
    if (path === '/api/portfolios/r' && req.method() === 'PATCH') {
      calls.patch.push(req.postDataJSON())
      auto = (req.postDataJSON() as { auto_confirm_savings: boolean }).auto_confirm_savings
      return json(depot())
    }
    if (path === '/api/portfolios/r') return json(depot())
    if (path === '/api/portfolios') return json([depot()])
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/settings/fee-profiles': [],
      '/api/data/status': { instruments: [instrument], fx: [], fx_attribution: '', as_of: '2024-06-28' },
      '/api/portfolios/r/performance': { metrics: {}, valuations: [], series: [] },
      '/api/portfolios/r/holdings': [], '/api/portfolios/r/journal': [], '/api/portfolios/r/decisions': [],
      '/api/portfolios/r/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/r/savings-plans': { versions: [], current: null },
    }
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
}
const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)
const fresh = (): Calls => ({ confirm: [], fail: [], patch: [], bulk: [], bookings: [] })

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test(`an expected instalment is confirmed with the broker's figures at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const calls = fresh()
    await setup(page, calls)
    await page.goto('/depots/r')
    const row = page.getByTestId('savings-expected-row')
    await expect(row).toHaveCount(0) // one line until it is opened
    await expect(page.getByTestId('open-items-summary')).toContainText('1 Ausführung offen')
    await page.getByTestId('open-items-summary').click()
    await expect(row).toHaveCount(1)
    await expect(row).toContainText('erwartet')
    await expect(row).toContainText('Synthetik ETF')
    await expect(row).toContainText('100,00')
    expect(await noOverflow(page)).toBe(true)
    await page.screenshot({ path: shotPath(`${width}-1-expected.png`), fullPage: true })
    await row.getByTestId('savings-confirm').click()
    const form = page.getByTestId('savings-form')
    await expect(form.getByTestId('savings-day')).toHaveValue('2024-06-03') // pre-filled
    await form.getByTestId('savings-submit').click()
    await expect(form.getByRole('alert').first()).toBeVisible() // price and quantity missing
    expect(calls.confirm).toEqual([])
    await form.getByTestId('savings-price').fill('10,20')
    await form.getByTestId('savings-quantity').fill('9,8')
    await form.getByTestId('savings-fee').fill('0,04')
    expect(await noOverflow(page)).toBe(true)
    await page.screenshot({ path: shotPath(`${width}-2-confirm-form.png`), fullPage: true })
    const results = await new AxeBuilder({ page }).analyze()
    expect(results.violations).toEqual([])
    await form.getByTestId('savings-submit').click()
    await expect(page.getByTestId('savings-expected-none')).toBeVisible()
    expect(calls.confirm).toEqual([{ key: 'savings:1:2024-06', body: { price: '10.20', quantity: '9.8', fee: '0.04', day: '2024-06-03' } }])
  })
}

test('"Ausgefallen" closes the instalment without a booking and the auto-confirm setting is sent', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const calls = fresh()
  await setup(page, calls)
  await page.goto('/depots/r')
  await page.getByTestId('savings-auto').check()
  await expect(page.getByTestId('savings-auto')).toBeChecked()
  expect(calls.patch).toEqual([{ auto_confirm_savings: true }])
  await page.getByTestId('open-items-summary').click()
  await page.getByTestId('savings-fail').click()
  await expect(page.getByTestId('savings-expected-none')).toBeVisible()
  expect(calls.fail).toEqual(['savings:1:2024-06'])
  expect(calls.confirm).toEqual([])
})

test('a refusal is explained and the instalment stays open', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const calls = fresh()
  await setup(page, calls, 'real.expectation_closed')
  await page.goto('/depots/r?open=items')
  await page.getByTestId('savings-confirm').click()
  await page.getByTestId('savings-price').fill('10')
  await page.getByTestId('savings-quantity').fill('10')
  await page.getByTestId('savings-submit').click()
  await expect(page.getByTestId('savings-error')).toContainText('schon bestätigt')
  await expect(page.getByTestId('savings-expected-row')).toHaveCount(1)
})

const eighteen = Array.from({ length: 18 }, (_, i) => ({ key: `savings:1:${i}`, instrument_id: 'SYN1', name: 'Synthetik ETF', due: `2024-0${(i % 6) + 1}-03`, amount: '100.00' }))

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test(`open items are one line and are confirmed in bulk at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const calls = fresh()
    await setup(page, calls, undefined, { savings: eighteen, dividends: [dividend(3), dividend(6)] })
    await page.goto('/depots/r')
    const line = page.getByTestId('open-items-summary')
    await expect(line).toContainText('18 Ausführungen offen · 2 Dividenden offen')
    expect((await line.boundingBox())!.height).toBeLessThan(80)
    await expect(page.getByTestId('savings-expected-row')).toHaveCount(0)
    await line.click()
    await expect(page.getByTestId('dividend-expected-row')).toHaveCount(2)
    await expect(page.getByTestId('dividend-expected-row').first()).toContainText('netto 4,47')
    expect(await noOverflow(page)).toBe(true)
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
    // leave one out: all others go in one step
    await page.getByTestId('savings-expected-row').first().getByRole('checkbox').uncheck()
    await page.getByTestId('open-items-confirm').click()
    await expect(page.getByTestId('open-items-summary')).toContainText('1 Ausführung offen')
    const sent = calls.bulk[0] as { action: string; savings: string[]; dividends: string[] }
    expect([sent.action, sent.savings.length, sent.dividends.length]).toEqual(['confirm', 17, 2])
    await page.getByTestId('open-items-all').uncheck()
    await expect(page.getByTestId('open-items-fail')).toBeDisabled()
    await page.getByTestId('open-items-all').check()
    await page.getByTestId('open-items-fail').click()
    await expect(page.getByTestId('savings-expected-none')).toBeVisible()
    expect((calls.bulk[1] as { action: string }).action).toBe('fail')
  })

  test(`a dividend credit is confirmed in the pre-filled booking form at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const calls = fresh()
    await setup(page, calls, undefined, { savings: [], dividends: [dividend(3)] })
    await page.goto('/depots/r?open=items')
    await page.getByTestId('dividend-confirm').click()
    const form = page.getByTestId('real-booking-form')
    await expect(form.getByTestId('real-day')).toHaveValue('2024-03-10')
    await expect(form.getByTestId('real-gross')).toHaveValue('6,00')
    await expect(form.getByTestId('real-kapest')).toHaveValue('0,60')
    await expect(form.getByTestId('real-kist')).toHaveValue('') // a zero estimate is not the broker's figure
    await expect(form.getByTestId('real-net')).toContainText('4,47')
    await form.getByTestId('real-kapest').fill('0,55')
    await expect(form.getByTestId('real-net')).toContainText('4,52')
    expect(await noOverflow(page)).toBe(true)
    await form.getByTestId('real-submit').click()
    await expect(page.getByTestId('savings-expected-none')).toBeVisible()
    expect(calls.bookings).toEqual([{ kind: 'dividend', day: '2024-03-10', expectation_key: 'action:t:SYN1:2024-03-10:dividend', instrument_id: 'SYN1', gross: '6.00', withholding: '0.90', kapest: '0.55', soli: '0.03' }])
  })
}
