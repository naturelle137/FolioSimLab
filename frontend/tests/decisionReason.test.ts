import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { decisionReason } from '@/decisionReason'
import { createAppI18n } from '@/i18n'
import PortfolioView from '@/views/PortfolioView.vue'

// jsdom has no canvas; the chart is not under test here.
vi.mock('echarts', () => ({ init: () => ({ setOption() {}, resize() {}, dispose() {} }) }))

const i18n = createAppI18n()
const { t, te } = i18n.global
const text = (reasonKey: string | null, rationale: unknown) => {
  const r = decisionReason(reasonKey, rationale, te)
  return r && t(r.key, { weight: r.weight ?? '' })
}

describe('decision reason', () => {
  it.each([
    ['cashflow rebalancing', 'Verfügbares Kapital in untergewichtete Positionen investieren.'],
    ['band rebalancing', 'Zielband überschritten: Übergewicht verkaufen.'],
    ['invest cashflow', 'Verfügbares Kapital passiv investieren.'],
    ['switch to higher score', 'Wechsel in einen höher bewerteten Titel.'],
    ['crisis rebalance', 'Krisenregel: Rückführung auf Zielgewichte.'],
    ['dividend reinvestment', 'Dividende wieder anlegen.'],
    ['target weight 0.25', 'Auf Zielgewicht 0.25 zukaufen.'],
  ])('names the order rationale %s', (rationale, expected) => {
    expect(text(null, rationale)).toBe(expected)
  })
  it('prefers the rejection reason over the order rationale', () => {
    expect(text('insufficient_cash', 'cashflow rebalancing')).toBe('Zahlungsmittel reichen nicht')
  })
  it('uses the reason code when the rationale key has no message (withdrawals)', () => {
    expect(text('withdrawal_from_cash', { key: 'withdrawal.rationale.withdrawal_from_cash' }))
      .toBe('Entnahme aus vorhandenem Cash')
  })
  it('gives nothing when nothing was recorded', () => {
    expect(text(null, undefined)).toBeNull()
  })
  it('says so when the recorded value has no message', () => {
    expect(text(null, 'something new')).toBe('Keine Angaben')
    expect(text('something_new', undefined)).toBe('Keine Angaben')
    expect(text(null, { key: 'strategy.new.case' })).toBe('Keine Angaben')
  })
})

afterEach(() => vi.unstubAllGlobals())

describe('portfolio detail decision list', () => {
  it('shows a reason for orders and no reason line for dividends', async () => {
    const base = { config_version: 1, day: '2021-06-04' }
    const responses: Record<string, unknown> = {
      '/api/portfolios': [{ portfolio_id: 'p', name: 'P', config: { strategy: { kind: 'passive' } }, last_day: null, total_value: '1', unpriced_positions: 0 }],
      '/api/portfolios/p/decisions': [
        { ...base, id: '1', kind: 'proposal', outcome: 'executed', reason_key: null, payload: { rationale: 'invest cashflow' } },
        { ...base, id: '2', kind: 'dividend', outcome: 'executed', reason_key: null, payload: { instrument_id: 'SYN' } },
        ...['spin_off', 'stock_merger', 'cash_merger', 'delisting'].map(kind => (
          { ...base, id: kind, kind, outcome: 'executed', reason_key: null, payload: { instrument_id: 'SYN' } })),
      ],
      '/api/portfolios/p/journal': [],
      '/api/portfolios/p/holdings': [],
      '/api/portfolios/p/performance': { metrics: {}, valuations: [], series: [] },
      '/api/compare': { portfolios: [] },
      '/api/data/status': { instruments: [] },
    }
    vi.stubGlobal('fetch', async (url: string) => {
      const path = new URL(url).pathname
      return { ok: path in responses, status: path in responses ? 200 : 404, statusText: '', json: async () => responses[path] ?? {} }
    })
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/depots/:id', component: PortfolioView }] })
    await router.push('/depots/p')
    const w = mount(PortfolioView, { global: { plugins: [createAppI18n(), router], stubs: { ExplanationPanel: true, CrisisPanel: true, ProjectionPanel: true, WithdrawalReport: true, StrategyTab: true } } })
    await flushPromises()
    await w.get('#tab-decisions').trigger('click')
    const [order, dividend, ...actions] = w.findAll('article').filter(a => a.find('h3').exists())
    expect(order!.text()).toContain('Verfügbares Kapital passiv investieren.')
    expect(dividend!.find('h3').text()).toContain('Dividende')
    expect(dividend!.find('h3 + p').exists()).toBe(false)
    expect(actions).toHaveLength(4)
    for (const action of actions) expect(action.find('h3 + p').text()).toBe('Kapitalmaßnahme aus den Marktdaten angewendet.')
    expect(w.text()).not.toContain('Keine Angaben')
    w.unmount()
  })
})
