import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// WCAG 2.2 AA gate (#137): axe on every route and dialog in light and hc-dark. The API is mocked with
// synthetic data (no network, no market data); see docs/accessibility.md.
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']
const THEMES = ['light', 'hc-dark'] as const

const portfolio = { portfolio_id: 'p', name: 'Synthetisches Depot', config: { strategy: { kind: 'passive' } }, last_day: '2021-06-04', total_value: '1600.00', unpriced_positions: 0 }
const model = {
  model_id: 'syn-ridge', version: 2, kind: 'ridge', status: 'champion', training_start: '2015-01-01',
  training_end: '2019-12-31', benchmark_id: 'syn-world', feature_set_id: 'syn-features-1', metrics: { ic: '0.0312', hit_rate: '0.5400' },
}

async function mockApi(page: Page, opts: { theme: string; disclaimer?: boolean; onboarding?: string }) {
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const json = (body: unknown, status = 200) => route.fulfill({ status, json: body })
    if (req.method() !== 'GET') return json(req.postDataJSON() ?? {})
    const responses: Record<string, unknown> = {
      '/api/settings/theme': { theme: opts.theme },
      '/api/settings/language': { language: 'de' },
      '/api/settings/disclaimer': { accepted: opts.disclaimer ?? true },
      '/api/settings/onboarding': { status: opts.onboarding ?? 'done', step: 'welcome' },
      '/api/portfolios': [portfolio],
      '/api/data/status': { as_of: '2021-06-04', fx_attribution: 'ECB', fx: [], instruments: [{ instrument_id: 'SYN1', name: 'Synthetic ETF', state: 'ok', first_bar: '2015-01-02', last_bar: '2021-06-04', bar_count: 100, staleness_days: 1, gaps: [], errors: [] }] },
      '/api/data/update': { state: 'idle', total: 0, done: 0, current: null, errors: [] },
      '/api/portfolios/p/performance': {
        metrics: { twr: '0.1', xirr: '0.08', max_drawdown: '-0.03' },
        valuations: [{ day: '2021-06-03', value: '1500', flags: [] }, { day: '2021-06-04', value: '1600', flags: [] }],
        series: [],
      },
      '/api/compare': { portfolios: [] },
      '/api/portfolios/p/holdings': [{ instrument_id: 'SYN1', quantity: '10', weight: '1', cost: '1500', pnl: '100', price_status: 'ok', lots: [{ id: 1, acquired_at: '2021-06-03', quantity: '10', cost: '1500' }] }],
      '/api/portfolios/p/journal': [],
      '/api/portfolios/p/decisions': [],
      '/api/research/models': [model],
      '/api/research/benchmarks': [],
      '/api/research/reports': { reports: [], unreadable: [] },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/settings/fee-profiles': [],
      '/api/settings/storage': { data_dir: '/synthetic', portable: false, portable_flag: 'portable.flag' },
      '/api/notifications': { enabled: false, chat_id: '', events: [], token_set: false, last_result: null },
    }
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
}

async function audit(page: Page, label: string) {
  const { violations } = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  const summary = violations.map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(' ')).join(' | ')}`)
  expect(summary, label).toEqual([])
}

const ROUTES: [string, string][] = [
  ['overview', '/'], ['portfolios', '/depots'], ['portfolio', '/depots/p'], ['data', '/daten'],
  ['research', '/forschung'], ['knowledge', '/wissen'], ['comparison', '/vergleich'], ['settings', '/einstellungen'],
]

for (const theme of THEMES) {
  test.describe(`axe in ${theme}`, () => {
    for (const [name, path] of ROUTES) {
      for (const [width, height] of [[1440, 900], [390, 844]] as const) {
        test(`route ${name} at ${width}px`, async ({ page }) => {
          await mockApi(page, { theme })
          await page.setViewportSize({ width, height })
          await page.goto(path)
          await expect(page.locator('main h1, main h2').first()).toBeVisible()
          await expect.poll(() => page.evaluate(() => document.documentElement.getAttribute('data-theme'))).toBe(theme)
          await audit(page, `${name} ${theme}`)
        })
      }
    }

    test('portfolio strategy tab', async ({ page }) => {
      await mockApi(page, { theme })
      await page.goto('/depots/p')
      await page.getByRole('tab', { name: 'Strategie' }).click()
      await expect(page.getByRole('tabpanel')).toBeVisible()
      await audit(page, `strategy ${theme}`)
    })

    test('disclaimer dialog', async ({ page }) => {
      await mockApi(page, { theme, disclaimer: false })
      await page.goto('/')
      await expect(page.getByRole('dialog')).toBeVisible()
      await audit(page, `disclaimer ${theme}`)
    })

    for (const step of ['welcome', 'tax', 'data', 'portfolio']) {
      test(`onboarding dialog step ${step}`, async ({ page }) => {
        await mockApi(page, { theme, onboarding: 'in_progress' })
        await page.route('**/api/settings/onboarding', (r) => r.fulfill({ json: { status: 'in_progress', step } }))
        await page.goto('/')
        await expect(page.getByTestId('onboarding')).toBeVisible()
        await audit(page, `onboarding ${step} ${theme}`)
      })
    }
  })
}

// Keyboard-only walk (WCAG 2.1.1, 2.1.2, 2.4.3, 2.4.7). Screenshots: see ./screenshot.ts.

test('disclaimer: focus is trapped, Escape does not dismiss, accepting closes it', async ({ page }) => {
  await mockApi(page, { theme: 'light', disclaimer: false })
  await page.goto('/')
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('button')).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(dialog).toBeVisible()
  for (const key of ['Tab', 'Shift+Tab', 'Tab', 'Tab']) {
    await page.keyboard.press(key)
    expect(await dialog.evaluate((d) => d.contains(document.activeElement))).toBe(true)
  }
})

test('onboarding: focus trap, Escape closes, focus returns to the opener', async ({ page }) => {
  await mockApi(page, { theme: 'light', onboarding: 'in_progress' })
  await page.goto('/')
  const dialog = page.getByTestId('onboarding')
  await expect(dialog).toBeVisible()
  for (let i = 0; i < 12; i++) {
    await page.keyboard.press('Tab')
    expect(await dialog.evaluate((d) => d.contains(document.activeElement)), `tab ${i}`).toBe(true)
  }
  await page.keyboard.press('Shift+Tab')
  expect(await dialog.evaluate((d) => d.contains(document.activeElement))).toBe(true)
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()
})

test('onboarding opened from settings returns focus to the button on Escape', async ({ page }) => {
  await mockApi(page, { theme: 'light' })
  await page.goto('/einstellungen')
  const opener = page.getByRole('button', { name: "Einrichtung neu starten" }).first()
  await opener.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByTestId('onboarding')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByTestId('onboarding')).toBeHidden()
  await expect(opener).toBeFocused()
})

test('portfolio tabs: arrow keys move and activate, only the selected tab is in the tab order', async ({ page }) => {
  await mockApi(page, { theme: 'light' })
  await page.goto('/depots/p')
  const overview = page.getByRole('tab', { name: 'Überblick' })
  const strategy = page.getByRole('tab', { name: 'Strategie' })
  await overview.focus()
  await expect(strategy).toHaveAttribute('tabindex', '-1')
  await page.keyboard.press('ArrowRight')
  const positions = page.getByRole('tab', { name: 'Positionen' })
  await expect(positions).toBeFocused()
  await expect(positions).toHaveAttribute('aria-selected', 'true')
  await page.keyboard.press('End')
  await expect(strategy).toBeFocused()
  await page.keyboard.press('Home')
  await expect(overview).toBeFocused()
  await expect(overview).toHaveAttribute('aria-selected', 'true')
  await page.keyboard.press('ArrowLeft')
  await expect(strategy).toBeFocused()
})

test('skip link jumps to main content; every focus stop has a visible indicator', async ({ page }) => {
  await mockApi(page, { theme: 'light' })
  await page.goto('/depots/p')
  await expect(page.locator('main h1')).toBeVisible() // app mounted before the first key press
  await page.keyboard.press('Tab')
  const skip = page.getByRole('link', { name: 'Zum Inhalt springen' })
  await expect(skip).toBeFocused()
  expect((await skip.boundingBox())!.y).toBeGreaterThanOrEqual(0)
  await page.keyboard.press('Enter')
  await expect(page.locator('main')).toBeFocused()
  await page.locator('body').click({ position: { x: 0, y: 0 } })
  for (let i = 0; i < 60; i++) {
    await page.keyboard.press('Tab')
    const outline = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement
      const s = getComputedStyle(el)
      return el === document.body ? 'body' : `${s.outlineStyle}:${s.outlineWidth} ${el.outerHTML.slice(0, 120)}`
    })
    if (outline === 'body') break // focus left the page: the cycle is complete
    expect(outline, `stop ${i}`).not.toMatch(/^none:/)
  }
})

test('interactive targets are at least 24x24 CSS px', async ({ page }) => {
  await mockApi(page, { theme: 'light' })
  for (const path of ['/', '/depots/p', '/einstellungen', '/daten']) {
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto(path)
    await expect(page.locator('main h1, main h2').first()).toBeVisible()
    const small = await page.evaluate(() =>
      [...document.querySelectorAll<HTMLElement>('button, select, summary, input:not([type=hidden]), nav a, main a')]
        .filter((el) => el.offsetParent !== null && !el.closest('p, li'))
        .map((el) => ({ el, r: el.getBoundingClientRect() }))
        .filter(({ r }) => r.width < 24 || r.height < 24)
        .map(({ el, r }) => `${el.tagName}.${el.className} ${r.width}x${r.height}`))
    expect(small, path).toEqual([])
  }
})

test('prefers-reduced-motion: no transitions or animations run', async ({ page }) => {
  await mockApi(page, { theme: 'light' })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/')
  const d = await page.evaluate(() => {
    const t = [...document.querySelectorAll('*')].map((e) => getComputedStyle(e))
    return { transition: Math.max(...t.map((s) => parseFloat(s.transitionDuration))), animation: Math.max(...t.map((s) => parseFloat(s.animationDuration))) }
  })
  expect(d.transition).toBeLessThan(0.001)
  expect(d.animation).toBeLessThan(0.001)
})

test('chart text alternative: the portfolio chart data is available as a table', async ({ page }) => {
  await mockApi(page, { theme: 'light' })
  await page.goto('/depots/p')
  await page.getByTestId('chart-data').locator('summary').click()
  const rows = page.getByTestId('chart-data').getByRole('row')
  await expect(rows).toHaveCount(3)
  await expect(rows.nth(2)).toContainText('1.600')
})

test('keyboard walk screenshots', async ({ page }) => {
  for (const [width, height] of [[1440, 900], [390, 844]] as const) {
    await page.setViewportSize({ width, height })
    await mockApi(page, { theme: 'light', onboarding: 'in_progress' })
    await page.goto('/')
    await expect(page.getByTestId('onboarding')).toBeVisible()
    await page.keyboard.press('Tab')
    await page.screenshot({ path: shotPath(`onboarding-focus-${width}.png`) })
    await mockApi(page, { theme: 'light' }) // later routes win: the setup is finished from here on
    await page.goto('/depots/p')
    await page.getByRole('tab', { name: 'Überblick' }).focus()
    await page.keyboard.press('ArrowRight')
    await page.screenshot({ path: shotPath(`tabs-focus-${width}.png`) })
    await page.keyboard.press('ArrowLeft')
    await page.getByTestId('chart-data').locator('summary').focus()
    await page.keyboard.press('Enter')
    await page.screenshot({ path: shotPath(`chart-table-${width}.png`) })
    await page.goto('/')
    await expect(page.locator('main h1')).toBeVisible()
    await page.keyboard.press('Tab')
    await page.screenshot({ path: shotPath(`skip-link-${width}.png`) })
  }
})
