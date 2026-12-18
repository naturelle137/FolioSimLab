import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'
import de from '../src/locales/de.json' with { type: 'json' }
import en from '../src/locales/en.json' with { type: 'json' }

// Synthetic data; the backend contract is covered by backend/tests/test_simulatable.py.
const SHOTS = '../docs/pr-artifacts/agent-9607-193-foreign-currency-instruments-can-be-'
const CATALOGUES = { de, en } as const
type Lang = keyof typeof CATALOGUES

const instrument = (instrument_id: string, name: string, currency: string) => ({ instrument_id, name, currency, simulatable: currency === 'EUR', state: 'ok', first_bar: '2020-01-01', last_bar: '2020-01-10', bar_count: 10, staleness_days: 0, gaps: [], errors: [] })
const MIXED = [instrument('SYN-CHF', 'Synthetik Schweiz', 'CHF'), instrument('SYN-EUR', 'Synthetik Europa', 'EUR'), instrument('SYN-EUR2', 'Synthetik Welt', 'EUR'), instrument('US0000000002', 'Synthetic & Sons', 'USD')]
const FOREIGN = MIXED.filter((i) => !i.simulatable)
const BLOCKED = [{ instrument_id: 'US0000000002', name: 'Synthetic & Sons', currency: 'USD' }]

async function mockApi(page: Page, lang: Lang, instruments: typeof MIXED, onboarding = 'done') {
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    const portfolio = { portfolio_id: 'p', name: 'Altes Depot', config: { strategy: { kind: 'passive' }, broker_profile: 'neobroker' }, last_day: null, total_value: null, unpriced_positions: 0, not_simulatable: BLOCKED }
    if (req.method() === 'POST' && path === '/api/portfolios') return route.fulfill({ status: 422, json: { detail: 'sim.currency_not_modelled:SYN-EUR' } })
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/language': { language: lang },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/onboarding': { status: onboarding, step: 'portfolio' },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/settings/fee-profiles': [],
      '/api/data/status': { as_of: '2020-01-10', fx: [], fx_attribution: '', instruments },
      '/api/portfolios': path === '/api/portfolios' && onboarding === 'done' ? [portfolio] : [],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
      '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/journal': [],
      '/api/portfolios/p/decisions': [],
    }
    await route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
}

const fits = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)

/** Every select stays inside its container. */
async function selectsFit(page: Page, container: string) {
  const outer = (await page.locator(container).first().boundingBox())!
  for (const select of await page.locator(`${container} select`).all()) {
    const box = (await select.boundingBox())!
    expect(box.x).toBeGreaterThanOrEqual(outer.x)
    expect(box.x + box.width).toBeLessThanOrEqual(outer.x + outer.width + 1)
    // group heading (the reason) and each entry up to its currency fit; only the id may be cut off
    const widest = await select.evaluate((el: HTMLSelectElement) => {
      const style = getComputedStyle(el)
      const ctx = document.createElement('canvas').getContext('2d')!
      ctx.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`
      const texts = [...[...el.options].map((o) => o.text.split(' (')[0]!), ...[...el.querySelectorAll('optgroup')].map((g) => g.label)]
      const room = el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)
      return Math.max(...texts.map((t) => ctx.measureText(t.trim()).width)) - room
    })
    expect(widest, 'reason or currency cut off').toBeLessThanOrEqual(0)
  }
}

async function options(page: Page, lang: Lang, testid: string) {
  const c = CATALOGUES[lang].instrument
  const select = page.getByTestId(testid)
  await expect(select.locator('option[value="SYN-EUR"]')).toBeEnabled()
  await expect(select.locator('option[value="SYN-EUR"]')).toHaveText('Synthetik Europa · EUR (SYN-EUR)')
  const group = select.locator(`optgroup[label="${c.foreign}"]`)
  for (const [id, currency] of [['US0000000002', 'USD'], ['SYN-CHF', 'CHF']]) {
    const option = group.locator(`option[value="${id}"]`)
    await expect(option).toBeDisabled()
    await expect(option).toContainText(`· ${currency} (${id})`)
  }
}

const axe = async (page: Page) => expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([])
/** Show a closed select's entries for the screenshot. */
const unfold = (page: Page) => page.getByTestId('instrument-select').evaluate((el: HTMLSelectElement) => { el.size = el.options.length + el.querySelectorAll('optgroup').length })

for (const width of [1440, 390]) {
  for (const lang of ['de', 'en'] as const) {
    const c = CATALOGUES[lang]

    test(`form disables foreign currencies and explains a rejection (${lang}, ${width}px)`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, lang, MIXED)
      await page.goto('/depots')
      await page.getByLabel(c.wizard.strategy).selectOption('core_satellite')
      await options(page, lang, 'instrument-select')
      await options(page, lang, 'satellites-select') // no main instrument yet: all are listed
      await expect(page.getByTestId('currency-hint')).toHaveText(c.instrument.hint)
      await fits(page)
      await selectsFit(page, 'main form')
      await axe(page)
      await unfold(page)
      await selectsFit(page, 'main form')
      await page.screenshot({ path: `${SHOTS}/form-${lang}-${width}.png`, fullPage: true })

      await page.getByLabel(c.wizard.name).fill('Test')
      await page.getByTestId('instrument-select').selectOption('SYN-EUR')
      await page.getByTestId('satellites-select').selectOption('SYN-EUR2')
      await page.getByLabel(c.wizard.startDate).fill('2020-01-01')
      await page.getByRole('button', { name: c.wizard.create }).click()
      await expect(page.getByRole('alert')).toHaveText(c.instrument.rejected.replace('{id}', 'SYN-EUR'))
    })

    test(`assistant disables foreign currencies and explains a rejection (${lang}, ${width}px)`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, lang, MIXED, 'in_progress')
      await page.goto('/')
      const dialog = page.getByTestId('onboarding')
      await options(page, lang, 'instrument-select')
      await expect(dialog.getByTestId('currency-hint')).toHaveText(c.instrument.hint)
      await fits(page)
      await selectsFit(page, '[data-testid="onboarding"]')
      await axe(page)
      await unfold(page)
      await selectsFit(page, '[data-testid="onboarding"]')
      await page.screenshot({ path: `${SHOTS}/assistant-${lang}-${width}.png` })

      await page.getByLabel(c.wizard.name).fill('Test')
      await page.getByTestId('instrument-select').selectOption('SYN-EUR')
      await page.getByLabel(c.wizard.startDate).fill('2020-01-01')
      await page.getByLabel(c.onboarding.portfolio.deposit).fill('100')
      await page.getByTestId('onboarding-next').click()
      await expect(dialog.getByRole('alert')).toHaveText(c.instrument.rejected.replace('{id}', 'SYN-EUR'))
    })

    test(`only foreign data is said instead of an empty choice (${lang}, ${width}px)`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, lang, FOREIGN, 'in_progress')
      await page.goto('/depots')
      const dialog = page.getByTestId('onboarding')
      await expect(dialog.getByTestId('no-choice')).toContainText(c.instrument.onlyForeign)
      await expect(dialog.locator('select')).toHaveCount(0)
      await expect(page.getByTestId('onboarding-next')).toBeDisabled()
      await fits(page)
      await axe(page)
      await page.screenshot({ path: `${SHOTS}/assistant-only-foreign-${lang}-${width}.png` })
      await page.getByTestId('onboarding-skip').click()
      await expect(page.locator('main').getByTestId('no-choice')).toContainText(c.instrument.onlyForeign)
      await expect(page.locator('main form')).toHaveCount(0)
    })

    test(`portfolio detail names instruments that are never traded (${lang}, ${width}px)`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await mockApi(page, lang, MIXED)
      await page.goto('/depots/p')
      await expect(page.getByTestId('not-simulatable')).toHaveText(c.instrument.held.replace('{names}', 'Synthetic & Sons (US0000000002, USD)'))
      await fits(page)
      await axe(page)
      await page.screenshot({ path: `${SHOTS}/detail-${lang}-${width}.png` })
    })
  }
}
