import { expect, test, type Page } from '@playwright/test'
import de from '../src/locales/de.json' with { type: 'json' }
import en from '../src/locales/en.json' with { type: 'json' }

// The API is mocked with synthetic data (no network); the backend contract is covered by backend/tests/test_onboarding.py.
const SHOTS = '../docs/pr-artifacts/agent-8987-138-first-run-onboarding-to-a-first-simu'
const CATALOGUES = { de, en } as const
type Lang = keyof typeof CATALOGUES

interface Mock { onboarding: { status: string; step: string }; language: Lang; theme: string; portfolios: { portfolio_id: string; name: string }[]; created: unknown[]; tax: object[] }

/** Stateful mock of a fresh data directory: nothing stored, no prices, no portfolios. */
async function mockApi(page: Page, init: Partial<Mock> & { language?: Lang } = {}): Promise<Mock> {
  const s: Mock = { onboarding: { status: 'pending', step: 'welcome' }, language: 'de', theme: 'light', portfolios: [], created: [], tax: [], ...init }
  let bars = 0
  let updateState = 'idle'
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const key = `${req.method()} ${new URL(req.url()).pathname}`
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    switch (key) {
      case 'GET /api/settings/disclaimer': return json({ accepted: true })
      case 'GET /api/settings/language': return json({ language: s.language })
      case 'PUT /api/settings/language': s.language = req.postDataJSON().language; return json({ language: s.language })
      case 'GET /api/settings/theme': return json({ theme: s.theme })
      case 'PUT /api/settings/theme': s.theme = req.postDataJSON().theme; return json({ theme: s.theme })
      case 'GET /api/settings/onboarding': return json(s.onboarding)
      case 'PUT /api/settings/onboarding': s.onboarding = req.postDataJSON(); return json(s.onboarding)
      case 'GET /api/settings/tax-profile': return json(s.tax.at(-1) ?? { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' })
      case 'PUT /api/settings/tax-profile': s.tax.push(req.postDataJSON()); return json(req.postDataJSON())
      case 'GET /api/data/status': return json({ as_of: '2026-12-11', fx_attribution: 'ECB', fx: [], instruments: bars ? [{ instrument_id: 'SYN1', name: 'Synthetic ETF', state: 'ok', first_bar: '2015-01-02', last_bar: '2026-12-10', bar_count: bars, staleness_days: 1, gaps: [], errors: [] }] : [] })
      case 'POST /api/data/update': updateState = 'running'; return json({ state: 'running', total: 1, done: 0, current: 'SYN1', errors: [] }, 202)
      case 'GET /api/data/update': {
        const running = updateState === 'running'
        if (running) { updateState = 'done'; bars = 2900 }
        return json({ state: updateState, total: 1, done: running ? 0 : 1, current: running ? 'SYN1' : null, errors: [] })
      }
      case 'GET /api/portfolios': return json(s.portfolios.map((p) => ({ ...p, config: { strategy: { kind: 'passive' } }, last_day: null, total_value: null, unpriced_positions: 0 })))
      case 'POST /api/portfolios': {
        const body = req.postDataJSON()
        if (!body.config.start_date.startsWith('20')) return json({ detail: 'sim.invalid_config:x' }, 422)
        s.created.push(body)
        s.portfolios.push({ portfolio_id: 'p1', name: body.name })
        return json({ portfolio_id: 'p1' }, 201)
      }
      default: return json({}, 404)
    }
  })
  return s
}

const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)

/** Dialog and its action buttons fit the viewport and do not overlap each other. */
async function expectLayout(page: Page, step: string) {
  const vp = page.viewportSize()!
  const box = await page.getByTestId('onboarding').boundingBox()
  expect(box, step).not.toBeNull()
  expect(box!.x, step).toBeGreaterThanOrEqual(0)
  expect(box!.x + box!.width, step).toBeLessThanOrEqual(vp.width)
  expect(box!.y + box!.height, step).toBeLessThanOrEqual(vp.height + 1)
  const boxes = await Promise.all(['skip', 'back', 'next'].map(async (n) => {
    const l = page.getByTestId(`onboarding-${n}`)
    return (await l.count()) ? l.boundingBox() : null
  }))
  const shown = boxes.filter((b) => b !== null)
  for (let i = 0; i < shown.length; i++) {
    for (let j = i + 1; j < shown.length; j++) {
      const [a, b] = [shown[i]!, shown[j]!]
      const apart = a.x + a.width <= b.x + 1 || b.x + b.width <= a.x + 1 || a.y + a.height <= b.y + 1 || b.y + b.height <= a.y + 1
      expect(apart, `${step}: action buttons overlap`).toBe(true)
    }
  }
  expect(await overflow(page), `${step}: horizontal overflow`).toBe(true)
}

for (const [size, width, height] of [['1440', 1440, 900], ['390', 390, 844]] as const) {
  for (const lang of ['de', 'en'] as const) {
    test(`fresh data dir: flow runs to a first portfolio (${lang}, ${size}px)`, async ({ page }) => {
      const c = CATALOGUES[lang].onboarding
      await page.setViewportSize({ width, height })
      const state = await mockApi(page, { language: lang })
      await page.goto('/')
      const shot = (n: string) => page.screenshot({ path: `${SHOTS}/${n}-${lang}-${size}.png` })

      // 1 welcome: language and theme
      await expect(page.getByRole('dialog')).toBeVisible()
      await expect(page.getByRole('heading', { name: c.welcome.title })).toBeFocused()
      await expectLayout(page, 'welcome')
      await shot('1-welcome')
      await page.getByTestId('onboarding-theme').selectOption('dark')
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
      await page.getByTestId('onboarding-theme').selectOption('light')
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
      expect(state.theme).toBe('light')
      await page.getByTestId('onboarding-next').click()

      // 2 tax
      await expect(page.getByRole('heading', { name: c.tax.title })).toBeVisible()
      await page.getByLabel(CATALOGUES[lang].settings.tax.churchTax).selectOption('0.09')
      await expectLayout(page, 'tax')
      await shot('2-tax')
      await page.getByTestId('onboarding-next').click()
      await expect(page.getByRole('heading', { name: c.data.title })).toBeVisible()
      expect(state.tax).toEqual([{ church_tax_rate: '0.09', joint: false, freistellungsauftrag_share: '1' }])

      // 3 market data: nothing invented, prices only after the fetch
      await expect(page.getByTestId('onboarding-data-count')).toHaveText(c.data.none)
      await expectLayout(page, 'data')
      await shot('3-data-empty')
      await page.getByTestId('onboarding-fetch').click()
      await expect(page.getByTestId('onboarding-data-count')).toHaveText(c.data.available.replace('{n}', '1'))
      await shot('3-data-loaded')
      await page.getByTestId('onboarding-next').click()

      // 4 first portfolio = first deposit
      await expect(page.getByRole('heading', { name: c.portfolio.title })).toBeVisible()
      await page.getByLabel(CATALOGUES[lang].wizard.name).fill('Mein erstes Depot')
      await page.getByLabel(CATALOGUES[lang].wizard.instrument).selectOption('SYN1')
      await page.getByLabel(CATALOGUES[lang].wizard.startDate).fill('2020-01-02')
      await page.getByLabel(c.portfolio.deposit).fill('1000')
      await expectLayout(page, 'portfolio')
      await shot('4-portfolio')
      await page.getByTestId('onboarding-next').click()

      await expect(page).toHaveURL(/\/depots\/p1$/)
      await expect(page.getByRole('dialog')).toHaveCount(0)
      expect(state.onboarding.status).toBe('done')
      expect(state.created).toHaveLength(1)
      expect(state.created[0]).toMatchObject({ name: 'Mein erstes Depot', config: { instruments: ['SYN1'], start_capital: '1000', start_date: '2020-01-02', church_tax_rate: '0.09' } })
      await page.reload() // finished flows never show again
      await expect(page.getByRole('dialog')).toHaveCount(0)
    })

    test(`skip, empty-state hint and resume (${lang}, ${size}px)`, async ({ page }) => {
      const c = CATALOGUES[lang].onboarding
      await page.setViewportSize({ width, height })
      const state = await mockApi(page, { language: lang })
      await page.goto('/depots')
      await page.getByTestId('onboarding-next').click() // welcome -> tax
      await page.getByTestId('onboarding-next').click() // tax -> data
      await page.getByTestId('onboarding-skip').click()
      await expect(page.getByRole('dialog')).toHaveCount(0)
      expect(state.onboarding).toEqual({ status: 'skipped', step: 'data' })

      // empty views point to the next step instead of blank panels
      await page.reload()
      await expect(page.getByRole('dialog')).toHaveCount(0)
      const hint = page.getByTestId('onboarding-hint')
      await expect(hint).toContainText(c.hint.data)
      expect(await overflow(page)).toBe(true)
      await page.screenshot({ path: `${SHOTS}/5-empty-state-hint-${lang}-${size}.png`, fullPage: true })
      await hint.getByRole('button', { name: c.hint.action }).click()
      await expect(page.getByRole('heading', { name: c.data.title })).toBeVisible() // resumed at the stored step
      await expectLayout(page, 'resumed')
      expect(state.onboarding).toEqual({ status: 'in_progress', step: 'data' })
    })
  }
}

test('settings: restart onboarding after it was finished', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  const state = await mockApi(page, { onboarding: { status: 'done', step: 'portfolio' } })
  await page.goto('/einstellungen')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByText(de.onboarding.settings.status.done)).toBeVisible()
  await page.getByTestId('onboarding-restart').click()
  await expect(page.getByRole('heading', { name: de.onboarding.welcome.title })).toBeVisible()
  expect(state.onboarding).toEqual({ status: 'in_progress', step: 'welcome' })
  await page.screenshot({ path: `${SHOTS}/6-settings-restart-de-1440.png` })
})

test('the app stays usable when onboarding state cannot be read', async ({ page }) => {
  await mockApi(page)
  await page.route('**/api/settings/onboarding', (r) => r.fulfill({ status: 500, json: {} }))
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 }).first()).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
})
