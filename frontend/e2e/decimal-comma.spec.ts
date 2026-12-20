import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './test'
import type { Page } from '@playwright/test'
import { shotPath } from './screenshot'

// Decimal comma in every number field (#318): German UI, the API gets a point. Mocked, synthetic data.
const instrument = (id: string, name: string, isin: string) => ({ instrument_id: id, name, isin, currency: 'EUR', simulatable: true, bar_count: 10, state: 'ok', gaps: [], errors: [] })
const storedFee = {
  id: 'eigen', name: 'Eigen', flat: '1.50', percent: '0.001', minimum: '0', maximum: null, savings_plan_flat: '0', savings_plan_percent: '0.0150',
  free_savings_plans: false, is_example: false, venue_fee: '0', stock_savings_plan_flat: null, stock_savings_plan_percent: null, stock_reinvest_flat: null, stock_reinvest_percent: null,
}
const plan = { id: '1', instrument_id: 'SYNETF', amount: '150.00', day: 5, start: '2024-01', end: null, pause_start: null, pause_end: null }
const version = { version: 1, effective_from: '2024-01-02', created_at: '2024-01-02T00:00:00Z', reason: 'initial', strategy: { kind: 'hold' },
  guardrails: { max_position_weight: '0.125', max_single_stock_weight: null, max_direct_stock_allocation: null, min_cash_weight: '0.05', max_monthly_turnover: null } }

type Body = Record<string, unknown>

async function mock(page: Page, onboarding = 'done') {
  const sent: { key: string; body: Body }[] = []
  let language = 'de'
  let step = 'welcome'
  await page.route('**/api/**', async (route) => {
    const req = route.request()
    const key = `${req.method()} ${new URL(req.url()).pathname}`
    const json = (body: unknown, status = 200) => route.fulfill({ json: body, status })
    if (req.method() !== 'GET') {
      const body = (req.postDataJSON() ?? {}) as Body
      sent.push({ key, body })
      if (key === 'PUT /api/settings/language') { language = body.language as string; return json(body) }
      if (key === 'PUT /api/settings/onboarding') { step = body.step as string; return json(body) }
      if (key === 'POST /api/portfolios') return json({ portfolio_id: 'p' }, 201)
      if (key.startsWith('PUT /api/settings/fee-profiles/')) return json({ ...body, id: 'eigen', is_example: false })
      return json(body)
    }
    const responses: Record<string, unknown> = {
      '/api/settings/disclaimer': { accepted: true },
      '/api/settings/onboarding': { status: onboarding, step },
      '/api/settings/language': { language },
      '/api/settings/theme': { theme: 'light' },
      '/api/settings/tax-profile': { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '0.125' },
      '/api/settings/fee-profiles': [storedFee, { ...storedFee, id: 'neobroker', name: 'Neobroker (example)', is_example: true }],
      '/api/settings/storage': { data_dir: '/home/user/.local/share/FolioSimLab', portable: false, portable_flag: 'portable.flag' },
      '/api/notifications': { enabled: false, chat_id: '', events: [], token_set: false, last_result: null },
      '/api/data/status': { instruments: [instrument('SYNETF', 'Synthetik ETF', 'DE000SYNTH03'), instrument('SYNAKT', 'Synthetik Aktie', 'DE000SYNTH09')], fx: [], fx_attribution: '', as_of: '2024-06-28' },
      '/api/portfolios': [{ portfolio_id: 'p', name: 'Depot', config: { start_date: '2024-01-02', strategy: { kind: 'hold' }, broker_profile: 'neobroker' }, last_day: '2024-06-28', total_value: '100', unpriced_positions: 0 }],
      '/api/portfolios/p/savings-plans': { savings_amount: '0', savings_day: 1, versions: [{ ...version, plans: [plan] }] },
      '/api/portfolios/p/strategy-versions': [version],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
      '/api/compare': { portfolios: [] },
      '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/risk': { status: 'empty', as_of: null, unpriced: [] },
      '/api/portfolios/p/journal': [],
      '/api/portfolios/p/decisions': [],
    }
    const path = new URL(req.url()).pathname
    return json(responses[path] ?? {}, path in responses ? 200 : 404)
  })
  const bodies = (key: string) => sent.filter((s) => s.key === key).map((s) => s.body)
  return { bodies }
}

/** No page scroll, and no input or message of `scope` overlaps another or leaves the window. */
async function expectClean(page: Page, scope: string) {
  const problems = await page.locator(scope).first().evaluate((el) => {
    const out: string[] = document.documentElement.scrollWidth > innerWidth ? ['page scrolls sideways'] : []
    const boxes = [...el.querySelectorAll('input, select, textarea, button, [role="alert"]')]
      .map((c) => ({ name: c.closest('label')?.textContent?.slice(0, 40) ?? c.textContent, box: c.getBoundingClientRect() }))
      .filter((b) => b.box.width > 0)
    boxes.forEach((a, i) => {
      if (a.box.left < -0.5 || a.box.right > innerWidth + 0.5) out.push(`outside: ${a.name}`)
      for (const b of boxes.slice(i + 1)) if (a.box.left < b.box.right - 0.5 && b.box.left < a.box.right - 0.5 && a.box.top < b.box.bottom - 0.5 && b.box.top < a.box.bottom - 0.5) out.push(`overlap: ${a.name} / ${b.name}`)
    })
    return out
  })
  expect(problems).toEqual([])
}
const axe = async (page: Page, include: string) => expect((await new AxeBuilder({ page }).include(include).analyze()).violations).toEqual([])
const config = (body: Body | undefined) => body?.config as Record<string, unknown>

async function startWizard(page: Page) {
  await page.goto('/depots')
  await page.getByLabel('Depotname').fill('Komma')
  await page.getByTestId('instrument-select').selectOption('SYNETF')
  await page.getByLabel('Startdatum').fill('2024-01-02')
}
const create = (page: Page) => page.getByRole('button', { name: 'Depot erstellen' }).click()

for (const width of [1440, 390]) {
  test.describe(`decimal comma at ${width}px`, () => {
    test.use({ viewport: { width, height: 900 } })

    test('wizard: capital, savings plan, withdrawal rate and reinvest share', async ({ page }) => {
      const { bodies } = await mock(page)
      await startWizard(page)
      const capital = page.getByLabel('Startkapital (€)')
      await capital.fill('1.000,50')
      await page.getByTestId('per-instrument').check()
      const amount = page.getByTestId('plan-row').getByLabel('Rate (€)')
      await amount.fill('33,333')
      await page.getByTestId('wd-enabled').check()
      await page.getByLabel('Entnahmeart').selectOption('percent')
      const rate = page.getByLabel('Entnahmerate (% p. a.)')
      await rate.fill('3.125')
      await page.getByLabel('Erster Entnahmemonat').fill('2024-03')
      await page.getByLabel('Dividenden').selectOption('split')
      const share = page.getByLabel('Anteil wieder angelegt (0 bis 1)')
      await expect(share).toHaveValue('0,5')
      await share.fill('1,5')
      await create(page)

      // Each refused field says what is accepted; nothing is sent.
      for (const field of [capital, amount, rate, share]) await expect(field).toHaveAttribute('aria-invalid', 'true')
      await expect(page.locator('form [role="alert"]')).toHaveCount(4)
      expect(bodies('POST /api/portfolios')).toHaveLength(0)
      await expectClean(page, 'form')
      await axe(page, 'form')
      await page.screenshot({ path: shotPath(`wizard-errors-${width}.png`), fullPage: true })

      await capital.fill('1000,50')
      await amount.fill('33,33')
      await rate.fill('3,5')
      await share.fill('0,25')
      await expect(page.locator('form [role="alert"]')).toHaveCount(0)
      await axe(page, 'form')
      await page.screenshot({ path: shotPath(`wizard-${width}.png`), fullPage: true })
      await create(page)
      await expect.poll(() => bodies('POST /api/portfolios').length).toBe(1)
      const sent = config(bodies('POST /api/portfolios')[0])
      expect(sent).toMatchObject({ start_capital: '1000.50', reinvest_share: '0.25', withdrawal: { mode: 'percent', rate: '3.5' } })
      expect(sent.savings_plans).toMatchObject([{ instrument_id: 'SYNETF', amount: '33.33' }])
    })

    test('wizard: existing depot, savings amount and indexed withdrawal', async ({ page }) => {
      const { bodies } = await mock(page)
      await startWizard(page)
      await page.getByTestId('opening-enabled').check()
      await page.getByLabel('ISIN').fill('DE000SYNTH09')
      await page.getByLabel('Anzahl').fill('10,5')
      await page.getByLabel('Durchschnittskosten je Anteil (€, inkl. Gebühren)').fill('33,33')
      await page.getByLabel('Nicht handelbar').check()
      const manual = page.getByLabel('Manueller Kurs')
      await manual.fill('1.234')
      await page.getByLabel('Monatlicher Sparbetrag (€)').fill('')
      await page.getByTestId('wd-enabled').check()
      await page.getByLabel('Entnahmeart').selectOption('indexed')
      await page.getByLabel('Monatliche Entnahme (€)').fill('100,5')
      await page.getByLabel('Jährliche Steigerung im Januar (%)').fill('2,5')
      await page.getByLabel('Erster Entnahmemonat').fill('2024-03')
      await create(page)
      await expect(manual).toHaveAttribute('aria-invalid', 'true')
      await expect(page.locator('form [role="alert"]')).toHaveCount(2)
      expect(bodies('POST /api/portfolios')).toHaveLength(0)
      await expectClean(page, 'form')
      await axe(page, 'form')
      await page.screenshot({ path: shotPath(`depot-errors-${width}.png`), fullPage: true })

      await manual.fill('12,34567891')
      await page.getByLabel('Monatlicher Sparbetrag (€)').fill('20,25')
      await create(page)
      await expect.poll(() => bodies('POST /api/portfolios').length).toBe(1)
      expect(config(bodies('POST /api/portfolios')[0])).toMatchObject({
        start_capital: '0', savings_amount: '20.25', withdrawal: { mode: 'indexed', amount: '100.5', indexation: '2.5' },
        opening_positions: [{ quantity: '10.5', avg_cost: '33.33', manual_price: '12.34567891' }],
      })
    })

    test('stored values show the comma and stay unchanged: guardrails and savings plan', async ({ page }) => {
      const { bodies } = await mock(page)
      await page.goto('/depots/p')
      const card = page.getByTestId('savings-plans')
      await card.getByRole('button', { name: 'Sparpläne ändern' }).click()
      await expect(card.getByLabel('Rate (€)')).toHaveValue('150,00')
      await card.getByLabel('Grund der Änderung').fill('unverändert')
      await card.getByRole('button', { name: 'Neue Version speichern' }).click()
      await expect.poll(() => bodies('POST /api/portfolios/p/savings-plans').length).toBe(1)
      expect(bodies('POST /api/portfolios/p/savings-plans')[0]?.plans).toEqual([plan])

      await page.getByRole('tab', { name: 'Strategie' }).click()
      const position = page.getByLabel('Maximalgewicht je Position')
      const floor = page.getByLabel('Mindestkassenanteil')
      await expect(position).toHaveValue('0,125')
      await expect(floor).toHaveValue('0,05')
      await page.getByLabel('Grund der Änderung').fill('Grenzen')
      const save = page.getByRole('button', { name: 'Neue Version speichern' }).last()
      await save.click()
      await expect.poll(() => bodies('POST /api/portfolios/p/strategy-versions').length).toBe(1)
      expect(bodies('POST /api/portfolios/p/strategy-versions')[0]?.guardrails).toEqual(version.guardrails)
      await expect(page.getByText('Neue Version gespeichert', { exact: false })).toBeVisible() // reloaded; typing now is not overwritten

      await position.fill('0.125')
      await page.getByLabel('Grund der Änderung').fill('Grenzen')
      await save.click()
      await expect(position).toHaveAttribute('aria-invalid', 'true')
      expect(bodies('POST /api/portfolios/p/strategy-versions')).toHaveLength(1)
      await expectClean(page, 'form:has(textarea)')
      await axe(page, 'form:has(textarea)')
      await page.screenshot({ path: shotPath(`guardrails-${width}.png`), fullPage: true })
      await position.fill('0,4')
      await floor.fill('0')
      await save.click()
      await expect.poll(() => bodies('POST /api/portfolios/p/strategy-versions').length).toBe(2)
      expect(bodies('POST /api/portfolios/p/strategy-versions')[1]?.guardrails).toMatchObject({ max_position_weight: '0.4', min_cash_weight: '0', max_single_stock_weight: null })
    })

    test('settings: allowance share and fee profile, also across a language change', async ({ page }) => {
      const { bodies } = await mock(page)
      await page.goto('/einstellungen')
      const tax = page.locator('section[aria-labelledby="tax-h"]') // the same in both languages
      const share = tax.getByRole('textbox')
      await expect(share).toHaveValue('0,125')
      await tax.getByRole('button', { name: 'Speichern' }).click()
      await expect.poll(() => bodies('PUT /api/settings/tax-profile').length).toBe(1)
      expect(bodies('PUT /api/settings/tax-profile')[0]?.freistellungsauftrag_share).toBe('0.125')
      await expect(tax.getByText('Gespeichert.')).toBeVisible() // the response is in; typing now is not overwritten
      await share.fill('1,5')
      await tax.getByRole('button', { name: 'Speichern' }).click()
      await expect(share).toHaveAttribute('aria-invalid', 'true')
      expect(bodies('PUT /api/settings/tax-profile')).toHaveLength(1)
      await axe(page, 'section[aria-labelledby="tax-h"]')
      await share.fill('0,5')
      await tax.getByRole('button', { name: 'Speichern' }).click()
      await expect.poll(() => bodies('PUT /api/settings/tax-profile')[1]?.freistellungsauftrag_share).toBe('0.5')

      // An untouched profile is sent back as stored.
      const form = page.getByRole('form', { name: 'Bearbeiten' })
      const edit = () => page.getByRole('button', { name: 'Bearbeiten: Eigen' }).click()
      const saveFee = () => form.getByRole('button', { name: 'Speichern' }).click()
      const put = () => bodies('PUT /api/settings/fee-profiles/eigen')
      await edit()
      await expect(form.getByLabel('Anteil am Ordervolumen (0,0025 = 0,25 %)')).toHaveValue('0,001')
      await saveFee()
      await expect.poll(() => put().length).toBe(1)
      expect(put()[0]).toMatchObject({ flat: '1.50', percent: '0.001', savings_plan_percent: '0.0150', maximum: null })

      await edit()
      await form.getByLabel('Fixgebühr pro Order (€)', { exact: true }).fill('')
      await form.getByLabel('Höchstgebühr (€)').fill('abc')
      await saveFee()
      await expect(form.getByRole('alert')).toHaveCount(2)
      expect(put()).toHaveLength(1)
      await expectClean(page, 'form[aria-labelledby="fee-form-h"]')
      await axe(page, 'form[aria-labelledby="fee-form-h"]')
      await page.screenshot({ path: shotPath(`settings-errors-${width}.png`), fullPage: true })
      await form.getByLabel('Fixgebühr pro Order (€)').fill('2,50')
      await form.getByLabel('Höchstgebühr (€)').fill('30,5')

      // Typed and stored values keep their meaning in the other language.
      await page.getByTestId('language-select').selectOption('en')
      await expect(share).toHaveValue('0.5')
      await page.getByTestId('language-select').selectOption('de')
      await expect(share).toHaveValue('0,5')
      await saveFee()
      await expect.poll(() => put().length).toBe(2)
      expect(put()[1]).toMatchObject({ flat: '2.50', maximum: '30.5', percent: '0.001' })
    })

    test('first start: allowance share, capital and savings amount', async ({ page }) => {
      const { bodies } = await mock(page, 'pending')
      await page.goto('/')
      const dialog = page.getByTestId('onboarding')
      const next = page.getByTestId('onboarding-next')
      await next.click()
      const share = dialog.getByRole('textbox')
      await expect(share).toHaveValue('0,125')
      await share.fill('2')
      await next.click()
      await expect(share).toHaveAttribute('aria-invalid', 'true')
      expect(bodies('PUT /api/settings/tax-profile')).toHaveLength(0)
      await share.fill('0,75')
      await next.click()
      await expect.poll(() => bodies('PUT /api/settings/tax-profile')[0]?.freistellungsauftrag_share).toBe('0.75')
      await expect(dialog.getByTestId('onboarding-data-count')).toContainText('2')
      await next.click()
      await dialog.getByLabel('Depotname').fill('Erstes')
      await dialog.getByTestId('instrument-select').selectOption('SYNETF')
      await dialog.getByLabel('Startdatum').fill('2024-01-02')
      await dialog.getByLabel('Erste Einzahlung (Startkapital, €)').fill('1000,50')
      const savings = dialog.getByLabel('Monatlicher Sparbetrag (€)')
      await savings.fill('1.000')
      await next.click()
      await expect(savings).toHaveAttribute('aria-invalid', 'true')
      expect(bodies('POST /api/portfolios')).toHaveLength(0)
      await expectClean(page, '[data-testid="onboarding"]')
      await axe(page, '[data-testid="onboarding"]')
      await page.screenshot({ path: shotPath(`onboarding-errors-${width}.png`) })
      await savings.fill('33,33')
      await next.click()
      await expect.poll(() => bodies('POST /api/portfolios').length).toBe(1)
      expect(config(bodies('POST /api/portfolios')[0])).toMatchObject({ start_capital: '1000.50', savings_amount: '33.33' })
    })
  })
}
