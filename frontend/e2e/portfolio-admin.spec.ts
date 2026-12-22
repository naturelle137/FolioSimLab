import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Type badge, rename, archive and delete (#359). Mocked API with synthetic data; the backend
// contract is covered by backend/tests/test_portfolio_admin.py.
interface P { portfolio_id: string; name: string; kind: 'real' | 'simulation'; archived: boolean }
const instrument = { instrument_id: 'SYN1', name: 'Synthetik ETF', isin: 'DE000SYNTH03', currency: 'EUR', simulatable: true, bar_count: 10, state: 'ok', gaps: [], errors: [], first_bar: '2024-01-02', last_bar: '2024-06-28', staleness_days: 0 }

async function setup(page: Page, ports: P[], calls: string[]) {
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    const full = (p: P) => ({ ...p, config: { strategy: { kind: 'passive' } }, last_day: null, total_value: null, unpriced_positions: 0 })
    const one = /^\/api\/portfolios\/([^/]+)$/.exec(path)
    if (one) {
      const p = ports.find((x) => x.portfolio_id === one[1])
      if (!p) return json({ detail: 'sim.portfolio_unknown' }, 404)
      if (req.method() === 'PATCH') { calls.push(`PATCH ${JSON.stringify(req.postDataJSON())}`); Object.assign(p, req.postDataJSON()); return json(full(p)) }
      if (req.method() === 'DELETE') { calls.push('DELETE'); ports.splice(ports.indexOf(p), 1); return json({ portfolio_id: p.portfolio_id, backup: 'b.zip' }) }
      return json(full(p))
    }
    if (path === '/api/portfolios') return json(ports.filter((p) => p.archived === (url.searchParams.get('archived') === 'true')).map(full))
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
const seed = (): P[] => [
  { portfolio_id: 'r', name: 'Mein Depot', kind: 'real', archived: false },
  { portfolio_id: 's', name: 'Experiment Sparplan', kind: 'simulation', archived: false },
]
const noOverflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)

for (const [width, height] of [[1440, 900], [390, 844]] as const) {
  test(`rename, archive, restore and delete at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height })
    const ports = seed()
    const calls: string[] = []
    await setup(page, ports, calls)
    await page.goto('/depots')
    const entries = page.getByTestId('portfolio-entry')
    await expect(entries).toHaveCount(2)
    await expect(entries.nth(0).getByTestId('kind-badge')).toHaveText('Echtdepot')
    await expect(entries.nth(1).getByTestId('kind-badge')).toHaveText('Simulation')
    expect(await noOverflow(page)).toBe(true)
    await page.screenshot({ path: shotPath(`${width}-1-list.png`), fullPage: true })

    // rename
    await entries.nth(1).getByTestId('actions-toggle').click()
    await entries.nth(1).getByTestId('action-rename').click()
    await entries.nth(1).getByRole('textbox').fill('Szenario ETF')
    await page.screenshot({ path: shotPath(`${width}-2-rename.png`), fullPage: true })
    await entries.nth(1).getByRole('button', { name: 'Speichern' }).click()
    await expect(page.getByRole('link', { name: 'Szenario ETF' })).toBeVisible()
    expect(calls).toContain('PATCH {"name":"Szenario ETF"}')

    // change type
    await entries.nth(1).getByTestId('actions-toggle').click()
    await entries.nth(1).getByTestId('action-kind').click()
    await expect(entries.nth(1).getByTestId('kind-badge')).toHaveText('Echtdepot')

    // archive: gone from the list, listed under "Archiv"
    await entries.nth(1).getByTestId('actions-toggle').click()
    await entries.nth(1).getByTestId('action-archive').click()
    await expect(entries).toHaveCount(1)
    await page.getByTestId('archive').getByText('Archiv (1)').click()
    await expect(page.getByTestId('archive-entry')).toHaveCount(1)
    await page.screenshot({ path: shotPath(`${width}-3-archive.png`), fullPage: true })
    expect(await noOverflow(page)).toBe(true)

    // restore
    const archived = page.getByTestId('archive-entry').first()
    await archived.getByTestId('actions-toggle').click()
    await archived.getByTestId('action-archive').click()
    await expect(entries).toHaveCount(2)
    await expect(page.getByTestId('archive')).toHaveCount(0)

    // delete needs the typed name
    await entries.nth(1).getByTestId('actions-toggle').click()
    await entries.nth(1).getByTestId('action-delete').click()
    const confirm = page.getByTestId('delete-confirm')
    await expect(confirm).toBeDisabled()
    await page.getByTestId('delete-confirm-name').fill('Szenario')
    await expect(confirm).toBeDisabled()
    await page.getByTestId('delete-confirm-name').fill('Szenario ETF')
    await expect(confirm).toBeEnabled()
    await page.screenshot({ path: shotPath(`${width}-4-delete.png`), fullPage: true })
    expect(await noOverflow(page)).toBe(true)
    await confirm.click()
    await expect(entries).toHaveCount(1)
    expect(calls.at(-1)).toBe('DELETE')
    expect(ports.map((p) => p.portfolio_id)).toEqual(['r'])
  })
}

test('the depot page shows the badge and offers the actions; an archived depot still opens', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const ports = seed()
  await setup(page, ports, [])
  await page.goto('/depots/r')
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Mein Depot')
  await expect(page.getByRole('heading', { level: 1 }).getByTestId('kind-badge')).toHaveText('Echtdepot')
  await page.getByTestId('actions-toggle').click()
  await page.getByTestId('action-archive').click()
  await expect(page.getByTestId('archived-note')).toBeVisible() // still reachable after archiving
  await page.screenshot({ path: shotPath('1440-5-depot-archived.png'), fullPage: true })
  const results = await new AxeBuilder({ page }).analyze()
  expect(results.violations).toEqual([])
  await page.getByTestId('actions-toggle').click()
  await page.getByTestId('action-delete').click()
  await page.getByTestId('delete-confirm-name').fill('Mein Depot')
  await page.getByTestId('delete-confirm').click()
  await expect(page).toHaveURL(/\/depots$/)
})

test('the creation form defaults the type to the take-over choice and sends it', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const sent: Record<string, unknown>[] = []
  await setup(page, [], [])
  await page.route('**/api/portfolios', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    sent.push(route.request().postDataJSON())
    return route.fulfill({ json: { portfolio_id: 'n' }, status: 201 })
  })
  await page.goto('/depots')
  await expect(page.getByTestId('kind-simulation')).toBeChecked()
  await page.getByTestId('opening-enabled').check()
  await expect(page.getByTestId('kind-real')).toBeChecked()
  await page.getByTestId('kind-simulation').check()
  await page.getByLabel('Depotname').fill('Neu')
  await page.getByTestId('instrument-select').selectOption('SYN1')
  await page.getByLabel('Startdatum').fill('2024-01-02')
  await page.getByTestId('opening-enabled').uncheck()
  await page.getByRole('button', { name: 'Depot erstellen' }).click()
  await expect.poll(() => sent.length).toBe(1)
  expect(sent[0]!.kind).toBe('simulation')
})
