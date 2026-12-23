import { expect, test } from './test'
import type { Page } from '@playwright/test'

// Which performance and comparison requests the two pages send (#284). Mocked, synthetic data.
const portfolio = (id: string, name: string) => ({ portfolio_id: id, name, config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '1600.00', unpriced_positions: 0 })
const own = { metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' }, valuations: [{ day: '2021-06-04', value: '1600', flags: ['price_stale', 'performance.price_stale'] }], series: [{ day: '2021-06-04', value: '1' }] }
const compared = (id: string, twr: string) => ({ portfolio_id: id, series: [{ day: '2021-06-04', value: '1' }], metrics: { twr, xirr: '0.08', max_drawdown: '-0.03' }, split_closed_day_valuations: [] })

async function mockApi(page: Page, compareGate: Promise<void> = Promise.resolve()) {
  const sent: string[] = []
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    if (/\/(performance|compare)$/.test(url.pathname)) sent.push(`${url.pathname}${url.search}`)
    if (url.pathname === '/api/compare') await compareGate
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/portfolios': [portfolio('p', 'Depot Eins'), portfolio('q', 'Depot Zwei')],
      '/api/data/status': { instruments: [] },
      '/api/compare': { portfolios: [compared('p', '0.1'), compared('q', '0.25')] },
      '/api/portfolios/p/performance': own,
      '/api/portfolios/p/decisions': [], '/api/portfolios/q/decisions': [],
      '/api/portfolios/p/holdings': [], '/api/portfolios/p/journal': [],
    }
    await route.fulfill({ json: responses[url.pathname] ?? {}, status: url.pathname in responses ? 200 : 404 })
  })
  return sent
}

test('the overview computes each portfolio once, the portfolio page only its own', async ({ page }) => {
  const sent = await mockApi(page)
  await page.goto('/')
  await expect(page.getByText(/TWR:?\s*25\s*%/)).toBeVisible()
  await expect(page.getByText(/TWR:?\s*10\s*%/)).toBeVisible()
  expect(sent).toEqual(['/api/compare?ids=p,q&details=true'])

  sent.length = 0
  await page.getByRole('link', { name: 'Depot Eins' }).click()
  await page.getByRole('tab', { name: 'Positionen' }).click()
  await expect(page.getByRole('heading', { name: 'Positionen' })).toBeVisible()
  await expect(page.getByText(/TWR:?\s*10\s*%/)).toBeVisible()
  expect(sent).toEqual(['/api/portfolios/p/performance?net_values=false'])
})

test('a late overview answer does not overwrite the portfolio page', async ({ page }) => {
  let release = () => {}
  const sent = await mockApi(page, new Promise<void>(resolve => { release = resolve }))
  await page.goto('/')
  await expect(page.getByRole('link', { name: 'Depot Eins' })).toBeVisible()
  await expect.poll(() => sent.length).toBe(1)
  await page.getByRole('link', { name: 'Depot Eins' }).click()
  await page.getByRole('tab', { name: 'Positionen' }).click()
  await expect(page.getByRole('heading', { name: 'Positionen' })).toBeVisible()
  const late = page.waitForResponse('**/api/compare?*')
  release()
  await (await late).finished()
  await page.getByRole('tab', { name: 'Überblick' }).click()
  await expect(page.getByTestId('chart-data').locator('tbody td')).toHaveText(/1\.600/)
  await expect(page.getByTestId('chart-data').locator('thead th')).toHaveCount(2)
})
