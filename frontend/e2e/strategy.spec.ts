import { expect, test } from '@playwright/test'

const shots = '../docs/pr-artifacts/agent-8660-43-strategy-config-versioning-with-ui'
const guard = { max_position_weight: '0.5', max_single_stock_weight: null, max_direct_stock_allocation: null, min_cash_weight: null, max_monthly_turnover: null }

for (const width of [1440, 390]) {
  test(`strategy tab: edit creates version 2 and history shows the diff at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '1600.00', unpriced_positions: 0 }
    const versions = [{ version: 1, effective_from: '2021-01-01', created_at: '2021-01-01T00:00:00+00:00', reason: 'initial', strategy: { version: 1, kind: 'passive', instrument: 'SYN' }, guardrails: guard }]
    let posted: Record<string, unknown> | undefined
    await page.route('**/api/**', async (route) => {
      const req = route.request()
      const url = new URL(req.url())
      const key = `${req.method()} ${url.pathname}`
      const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
      switch (key) {
        case 'GET /api/settings/disclaimer': return json({ accepted: true })
        case 'GET /api/portfolios': return json([portfolio])
        case 'GET /api/data/status': return json({ instruments: [] })
        case 'GET /api/portfolios/p/performance': return json({ metrics: {}, valuations: [], series: [] })
        case 'GET /api/portfolios/p/holdings':
        case 'GET /api/portfolios/p/journal': return json([])
        case 'GET /api/portfolios/p/decisions': return json([{ id: '1', day: '2021-06-04', kind: 'strategy', outcome: 'hold', reason_key: null, config_version: versions.length, payload: {} }])
        case 'GET /api/portfolios/p/strategy-versions': return json(versions)
        case 'GET /api/portfolios/p/strategy-versions/diff': return json([
          { section: 'strategy', key: 'instrument', old: 'SYN', new: 'SYN2' },
          { section: 'guardrails', key: 'max_position_weight', old: '0.5', new: '0.4' },
        ])
        case 'POST /api/portfolios/p/strategy-versions': {
          posted = req.postDataJSON()
          if (posted?.reason === 'ablehnen') return json({ detail: 'sim.config_unchanged' }, 422)
          versions.push({ version: 2, effective_from: '2021-06-05', created_at: '2021-06-05T08:00:00+00:00', reason: posted!.reason as string, strategy: { version: 1, kind: 'passive', instrument: 'SYN2' }, guardrails: { ...guard, max_position_weight: '0.4' } })
          return json(versions[1], 201)
        }
        default: return json({}, 404)
      }
    })
    await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Strategie' }).click()
    await expect(page.getByText('Version 1, gültig ab 01.01.2021')).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Versionsverlauf' })).toBeVisible()
    await page.screenshot({ path: `${shots}/strategy-before-${width}.png`, fullPage: true })

    await page.getByLabel('Grund der Änderung').fill('ablehnen')
    await page.getByRole('button', { name: 'Neue Version speichern' }).click()
    await expect(page.getByRole('alert')).toHaveText('Die Konfiguration ist unverändert.')

    await page.getByLabel('Strategiekonfiguration (YAML oder JSON)').fill('version: 1\nkind: passive\ninstrument: SYN2\n')
    await page.getByLabel('Maximalgewicht je Position').fill('0.4')
    await page.getByLabel('Grund der Änderung').fill('Wechsel auf SYN2')
    await page.getByRole('button', { name: 'Neue Version speichern' }).click()
    await expect(page.getByRole('status')).toHaveText('Neue Version gespeichert.')
    expect(posted).toMatchObject({ reason: 'Wechsel auf SYN2', strategy_yaml: 'version: 1\nkind: passive\ninstrument: SYN2\n', guardrails: { max_position_weight: '0.4', min_cash_weight: null } })

    await expect(page.getByText('Version 2, gültig ab 05.06.2021')).toBeVisible()
    const history = page.locator('.history li').first()
    await expect(history.getByRole('heading', { name: 'Version 2' })).toBeVisible()
    await expect(history).toContainText('Wechsel auf SYN2')
    const row = history.locator('tbody tr').first()
    await expect(row).toContainText('Instrument')
    await expect(row.locator('.old')).toHaveText('SYN')
    await expect(row.locator('.new')).toHaveText('SYN2')
    await expect(history.locator('tbody tr').nth(1)).toContainText('Maximalgewicht je Position')

    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    const sections = await page.locator('main section').evaluateAll(nodes => nodes.map((n) => { const r = n.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right } }))
    expect(sections.length).toBeGreaterThanOrEqual(4)
    for (let i = 0; i < sections.length; i++) {
      expect(sections[i]!.left).toBeGreaterThanOrEqual(0)
      expect(sections[i]!.right).toBeLessThanOrEqual(width)
      if (i) expect(sections[i]!.top).toBeGreaterThanOrEqual(sections[i - 1]!.bottom)
    }
    await page.screenshot({ path: `${shots}/strategy-version-2-${width}.png`, fullPage: true })

    await page.getByRole('tab', { name: 'Überblick' }).click()
    await expect(page.getByText('Konfiguration v2')).toBeVisible()
  })
}
