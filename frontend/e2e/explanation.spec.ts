import { expect, test } from './test'
import { shotPath } from './screenshot'

const facts = [
  { id: 'decision.day', kind: 'date', value: '2021-06-04', label: 'Tag', display: '04.06.2021' },
  { id: 'payload.quantity', kind: 'number', value: '160', label: 'Menge', display: '160' },
  { id: 'payload.instrument_id', kind: 'instrument', value: 'SYN', label: 'Instrument', display: 'SYN' },
]
const explanations = {
  template: { source: 'template', fallback_reason: null, violations: [], sentences: [{ text: 'Am 04.06.2021 wurde ein Eintrag vom Typ „Strategieentscheidung“ mit dem Ergebnis „Halten“ erfasst (Konfigurationsversion 1).', facts: ['decision.day'], key: 'explain.tpl.header' }] },
  llm: { source: 'llm:qwen3:4b', fallback_reason: null, violations: [], sentences: [{ text: 'Am 04.06.2021 blieb die Position von 160 Anteilen SYN unverändert.', facts: ['decision.day', 'payload.quantity', 'payload.instrument_id'] }] },
  rejected: { source: 'template', fallback_reason: 'explain.llm_rejected', violations: [{ code: 'number_not_in_facts', text: '999' }], sentences: [{ text: 'Am 04.06.2021 wurde ein Eintrag erfasst.', facts: ['decision.day'] }] },
}

for (const width of [1440, 390]) {
  for (const [name, badge] of [['template', 'Vorlage'], ['llm', 'Lokales Sprachmodell'], ['rejected', 'Vorlage']] as const) {
    test(`decision explanation ${name} at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '1600.00', unpriced_positions: 0 }
      await page.route('**/api/**', async route => {
        const path = new URL(route.request().url()).pathname
        const responses: Record<string, unknown> = {
          '/api/settings/disclaimer': { accepted: true },
          '/api/portfolios': [portfolio],
          '/api/data/status': { instruments: [] },
          '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
          '/api/compare': { portfolios: [] },
          '/api/portfolios/p/holdings': [],
          '/api/portfolios/p/journal': [],
          '/api/portfolios/p/decisions': [{ id: '1', day: '2021-06-04', kind: 'strategy', outcome: 'hold', reason_key: null, config_version: 1, payload: { rationale: { key: 'strategy.hybrid.hold', params: {} }, alternatives: [] } }],
          '/api/portfolios/p/decisions/1/explanation': { decision_id: '1', seq: 1, prompt_version: 1, facts, cached: false, disclaimer: 'x', ...explanations[name] },
        }
        await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
      })
      await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Entscheidungen' }).click()
      await page.getByRole('button', { name: 'Erklärung anzeigen' }).click()
      const box = page.getByTestId('explanation')
      await expect(page.getByTestId('explanation-source')).toHaveText(badge)
      await expect(box).toContainText('Am 04.06.2021')
      await expect(box).toContainText('keine Anlageberatung')
      if (name === 'rejected') await expect(box).toContainText('verworfen')
      if (name === 'llm') {
        await box.locator('summary').click()
        await expect(box.locator('dd').first()).toHaveText('04.06.2021')
        await expect(box.locator('dd')).toHaveCount(3)
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
      const r = await box.evaluate(n => { const b = n.getBoundingClientRect(); return { left: b.left, right: b.right } })
      expect(r.left).toBeGreaterThanOrEqual(0)
      expect(r.right).toBeLessThanOrEqual(width)
      await box.scrollIntoViewIfNeeded()
      await page.screenshot({ path: shotPath(`explanation-${name}-${width}.png`), fullPage: true })
    })
  }
}

test('failed explanation shows an alert', async ({ page }) => {
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname
    const ok: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true }, '/api/portfolios': [{ portfolio_id: 'p', name: 'X', config: { strategy: { kind: 'passive' } }, last_day: null, total_value: null, unpriced_positions: 0 }], '/api/data/status': { instruments: [] },
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] }, '/api/compare': { portfolios: [] }, '/api/portfolios/p/holdings': [], '/api/portfolios/p/journal': [],
      '/api/portfolios/p/decisions': [{ id: '1', day: '2021-06-04', kind: 'strategy', outcome: 'hold', reason_key: null, config_version: 1, payload: {} }],
    }
    await route.fulfill({ json: ok[path] ?? {}, status: path in ok ? 200 : 404 })
  })
  await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Entscheidungen' }).click()
  await page.getByRole('button', { name: 'Erklärung anzeigen' }).click()
  await expect(page.getByRole('alert')).toContainText('konnte nicht geladen werden')
})

// Translated fact values are longer than stored keys; they must not break inside a word.
for (const width of [390, 320]) {
  test(`long cited fact values stay whole words at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const long = [
      { id: 'decision.kind', kind: 'text', value: 'strategy', label: 'Typ', display: 'Strategieentscheidung' },
      { id: 'decision.config_version', kind: 'number', value: '1', label: 'Konfigurationsversion', display: '1' },
    ]
    await page.route('**/api/**', async route => {
      const path = new URL(route.request().url()).pathname
      const responses: Record<string, unknown> = {
        '/api/settings/disclaimer': { accepted: true },
        '/api/portfolios': [{ portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '1600.00', unpriced_positions: 0 }],
        '/api/data/status': { instruments: [] },
        '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
        '/api/compare': { portfolios: [] },
        '/api/portfolios/p/holdings': [],
        '/api/portfolios/p/journal': [],
        '/api/portfolios/p/decisions': [{ id: '1', day: '2021-06-04', kind: 'strategy', outcome: 'hold', reason_key: null, config_version: 1, payload: {} }],
        '/api/portfolios/p/decisions/1/explanation': { decision_id: '1', seq: 1, prompt_version: 2, source: 'template', fallback_reason: null, violations: [], cached: false, facts: long, sentences: [{ text: 'Am 04.06.2021 wurde ein Eintrag erfasst.', facts: long.map(f => f.id) }] },
      }
      await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
    })
    await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Entscheidungen' }).click()
    await page.getByRole('button', { name: 'Erklärung anzeigen' }).click()
    const box = page.getByTestId('explanation')
    await box.locator('summary').click()
    const lines = await box.locator('dt, dd').evaluateAll(nodes => nodes.map(n => {
      const range = document.createRange()
      range.selectNodeContents(n)
      return range.getClientRects().length
    }))
    expect(lines).toEqual([1, 1, 1, 1])
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  })
}
