import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Locator, Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Savings plans per instrument (#258): wizard, depot view, new version. Mocked API, synthetic data.
const instrument = (id: string, name: string) => ({ instrument_id: id, name, currency: 'EUR', simulatable: true, bar_count: 10, state: 'ok', gaps: [], errors: [] })
const plan = { id: '1', instrument_id: 'SYNETF', amount: '150.00', day: 5, start: '2024-01', end: null, pause_start: '2024-03', pause_end: '2024-05' }
const versions = [{ version: 1, effective_from: '2024-01-01', created_at: '2024-01-01T00:00:00Z', reason: 'initial', plans: [plan] }]
const portfolio = { portfolio_id: 'p', name: 'Sparplan-Depot', config: { start_date: '2024-01-01', strategy: { kind: 'hold' }, broker_profile: 'neobroker' }, last_day: '2024-04-02', total_value: '450.00', unpriced_positions: 0 }

/** Fields of a plan row must neither overlap each other nor leave their card. */
async function expectNoOverlap(row: Locator) {
  const problems = await row.evaluate((el) => {
    const card = el.getBoundingClientRect()
    const boxes = [...el.querySelectorAll('input, select, button')].map((c) => ({ name: c.closest('label')?.textContent?.slice(0, 30) ?? c.textContent, box: c.getBoundingClientRect() }))
    const out: string[] = []
    boxes.forEach((a, i) => {
      if (a.box.left < card.left - 0.5 || a.box.right > card.right + 0.5) out.push(`outside: ${a.name}`)
      for (const b of boxes.slice(i + 1)) if (a.box.left < b.box.right - 0.5 && b.box.left < a.box.right - 0.5 && a.box.top < b.box.bottom - 0.5 && b.box.top < a.box.bottom - 0.5) out.push(`overlap: ${a.name} / ${b.name}`)
    })
    return out
  })
  expect(problems).toEqual([])
}
const expectNoPageScroll = async (page: Page) => expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)

async function mock(page: Page, posted: { portfolios: unknown[]; versions: unknown[] }, saved = { savings_amount: '0', savings_day: 1, versions }) {
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname
    if (req.method() === 'POST' && path === '/api/portfolios') { posted.portfolios.push(req.postDataJSON()); return route.fulfill({ json: { portfolio_id: 'p' }, status: 201 }) }
    if (req.method() === 'POST' && path === '/api/portfolios/p/savings-plans') { posted.versions.push(req.postDataJSON()); return route.fulfill({ json: {}, status: 201 }) }
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: 'done', step: 'welcome' },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' },
      '/api/settings/fee-profiles': [],
      '/api/data/status': { instruments: [instrument('SYNETF', 'Synthetik ETF Welt mit langem Namen'), instrument('SYNAKT', 'Synthetik Aktie')] },
      '/api/portfolios': [portfolio],
      '/api/portfolios/p/savings-plans': saved,
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
      '/api/compare': { portfolios: [] },
      '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/p/journal': [{ sequence: 1, event_time: '2024-02-05T00:00:00Z', type: 'Deposit', payload: { amount: { amount: '150.00', currency: 'EUR' } }, causation_id: 'savings:1:2024-02' }],
      '/api/portfolios/p/decisions': [{ id: 'd', day: '2024-02-05', kind: 'savings_plan', outcome: 'executed', reason_key: null, config_version: 1, payload: { side: 'buy', rationale: 'savings plan', execution: 'savings_plan', amount: '150.00', instrument_id: 'SYNETF', savings_plan_id: '1', month: '2024-02' } }],
    }
    return route.fulfill({ json: responses[path] ?? {}, status: path in responses ? 200 : 404 })
  })
}

for (const width of [1440, 390]) {
  test(`wizard creates a portfolio with savings plans per instrument at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const posted = { portfolios: [] as unknown[], versions: [] as unknown[] }
    await mock(page, posted)
    await page.goto('/depots')
    await page.getByLabel('Depotname').fill('Zwei Sparpläne')
    await page.getByTestId('instrument-select').selectOption('SYNETF')
    await page.getByLabel('Startdatum').fill('2024-01-01')
    await page.getByTestId('per-instrument').check()
    await expect(page.getByLabel('Monatlicher Sparbetrag (€)')).toHaveCount(0)

    // An empty instalment is reported at the field, nothing is sent.
    await page.getByRole('button', { name: 'Depot erstellen' }).click()
    const rows = page.getByTestId('plan-row')
    await expect(rows.first().getByRole('alert')).toHaveText('Bitte einen Betrag größer 0 mit höchstens zwei Nachkommastellen eingeben (Komma oder Punkt, ohne Tausendertrennzeichen).')
    expect(posted.portfolios).toHaveLength(0)

    await rows.first().getByLabel('Rate (€)').fill('150')
    await rows.first().getByLabel('Ausführungstag im Monat').fill('5')
    await page.getByRole('button', { name: 'Sparplan hinzufügen' }).click()
    const second = rows.nth(1)
    await second.getByLabel('Instrument des Sparplans').selectOption('SYNAKT')
    await second.getByLabel('Rate (€)').fill('50.50')
    await second.getByLabel('Pause ab (optional)').fill('2024-06')
    await second.getByLabel('Pause bis (optional)').fill('2024-08')
    await expectNoOverlap(second)
    await expectNoPageScroll(page)
    expect((await new AxeBuilder({ page }).include('form').analyze()).violations).toEqual([])
    await page.screenshot({ path: shotPath(`wizard-${width}.png`), fullPage: true })
    await page.getByRole('button', { name: 'Depot erstellen' }).click()

    await expect.poll(() => posted.portfolios.length).toBe(1)
    const { config } = posted.portfolios[0] as { config: Record<string, unknown> }
    expect(config.instruments).toEqual(['SYNETF', 'SYNAKT'])
    expect(config).not.toHaveProperty('savings_amount')
    expect(config.savings_plans).toEqual([
      { id: null, instrument_id: 'SYNETF', amount: '150', day: 5, start: '2024-01', end: null, pause_start: null, pause_end: null },
      { id: null, instrument_id: 'SYNAKT', amount: '50.50', day: 1, start: '2024-01', end: null, pause_start: '2024-06', pause_end: '2024-08' },
    ])
  })

  test(`depot view shows plans and saves a new version at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const posted = { portfolios: [] as unknown[], versions: [] as unknown[] }
    await mock(page, posted)
    await page.goto('/depots/p')
    const card = page.getByTestId('savings-plans')
    // The simulation stands in April 2024, inside the pause.
    await expect(card.getByTestId('plan')).toContainText('pausiert')
    await expect(card.getByTestId('plan')).toContainText('SYNETF: 150,00 € am Tag 5; ab 01.2024; Pause 03.2024 bis 05.2024')
    await page.getByRole('tab', { name: 'Journal' }).click()
    await expect(page.getByTestId('journal-plan')).toHaveText('Sparplan 1 · 02.2024')
    await page.getByRole('tab', { name: 'Entscheidungen' }).click()
    await page.locator('details', { hasText: 'Sparplan-Ausführung' }).locator('summary').click()
    await expect(page.getByTestId('decision-plan')).toHaveText('Sparplan 1 · SYNETF · 02.2024')

    await page.getByRole('tab', { name: 'Überblick' }).click()
    await card.getByRole('button', { name: 'Sparpläne ändern' }).click()
    await card.getByLabel('Rate (€)').fill('200')
    await card.getByRole('button', { name: 'Neue Version speichern' }).click()
    await expect(card.getByText('Bitte einen Grund angeben.')).toBeVisible()
    expect(posted.versions).toHaveLength(0)
    await card.getByLabel('Grund der Änderung').fill('Rate erhöht')
    await expectNoOverlap(card.getByTestId('plan-row'))
    await expectNoPageScroll(page)
    expect((await new AxeBuilder({ page }).include('[data-testid="savings-plans"]').analyze()).violations).toEqual([])
    await card.screenshot({ path: shotPath(`edit-${width}.png`) })
    await card.getByRole('button', { name: 'Neue Version speichern' }).click()

    await expect(card.getByRole('status')).toContainText('Gespeichert')
    expect(posted.versions).toEqual([{ reason: 'Rate erhöht', plans: [{ ...plan, amount: '200' }] }])
  })

  test(`replacing the single amount explains the switch month at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await mock(page, { portfolios: [], versions: [] }, { savings_amount: '100', savings_day: 1, versions: [] })
    await page.goto('/depots/p')
    const card = page.getByTestId('savings-plans')
    await card.getByRole('button', { name: 'Sparpläne ändern' }).click()
    await expect(card.getByText('Im Umstellungsmonat zahlt kein Sparplan')).toBeVisible()
    await expectNoPageScroll(page)
    await card.screenshot({ path: shotPath(`replace-${width}.png`) })
  })
}

for (const [width, lang, text] of [
  [1440, 'de', 'SYNAKT behandelt dieses Depot weiter als Fremdwährungswert'],
  [390, 'en', 'This portfolio still treats SYNAKT as a foreign-currency instrument'],
] as const) {
  test(`a legacy share in a savings plan is refused with a reason at ${width}px (${lang})`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await mock(page, { portfolios: [], versions: [] })
    await page.route('**/api/settings/language', (route) => route.fulfill({ json: { language: lang } }))
    await page.route('**/api/portfolios/p/savings-plans', (route) => route.request().method() === 'POST'
      ? route.fulfill({ json: { detail: 'sim.savings_plan_legacy_currency:SYNAKT' }, status: 422 })
      : route.fallback())
    await page.goto('/depots/p')
    const card = page.getByTestId('savings-plans')
    await card.getByRole('button', { name: lang === 'de' ? 'Sparpläne ändern' : 'Change savings plans' }).click()
    await card.getByLabel(lang === 'de' ? 'Grund der Änderung' : 'Reason for the change').fill('Test')
    await card.getByRole('button', { name: lang === 'de' ? 'Neue Version speichern' : 'Save new version' }).click()
    await expect(card.getByText(text)).toBeVisible()
    await expectNoPageScroll(page)
    await card.screenshot({ path: shotPath(`legacy-rejected-${width}.png`) })
  })
}
