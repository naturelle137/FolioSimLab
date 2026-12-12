import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import DisclaimerDialog from '@/components/DisclaimerDialog.vue'
import ComparisonView from '@/views/ComparisonView.vue'
import DataView from '@/views/DataView.vue'
import ResearchView from '@/views/ResearchView.vue'
import SettingsView from '@/views/SettingsView.vue'
import { createAppI18n } from '@/i18n'

type Handler = (init?: RequestInit) => unknown
function stubApi(routes: Record<string, Handler>) {
  const calls: { url: string; method: string; body?: string }[] = []
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    const path = new URL(url).pathname
    const method = init?.method ?? 'GET'
    calls.push({ url: path, method, body: init?.body as string | undefined })
    const h = routes[`${method} ${path}`]
    if (!h) return { ok: false, status: 404, statusText: 'nf', json: async () => ({}) }
    return { ok: true, status: 200, statusText: 'ok', json: async () => h(init) }
  })
  return calls
}
const mountView = (c: object) => mount(c, { global: { plugins: [createAppI18n()] } })
afterEach(() => vi.unstubAllGlobals())

describe('disclaimer dialog', () => {
  it('shows until accepted, then PUTs acceptance and closes', async () => {
    const calls = stubApi({
      'GET /api/settings/disclaimer': () => ({ accepted: false }),
      'PUT /api/settings/disclaimer': () => ({ accepted: true }),
    })
    const w = mountView(DisclaimerDialog)
    await flushPromises()
    expect(w.find('[role=dialog]').text()).toContain('keine Anlageberatung')
    await w.find('button').trigger('click')
    await flushPromises()
    expect(w.find('[role=dialog]').exists()).toBe(false)
    expect(calls.map((c) => c.method)).toEqual(['GET', 'PUT'])
  })
  it('stays hidden when already accepted, and fails closed when the API is down', async () => {
    stubApi({ 'GET /api/settings/disclaimer': () => ({ accepted: true }) })
    const ok = mountView(DisclaimerDialog)
    await flushPromises()
    expect(ok.find('[role=dialog]').exists()).toBe(false)
    stubApi({})
    const down = mountView(DisclaimerDialog)
    await flushPromises()
    expect(down.find('[role=dialog]').exists()).toBe(true)
  })
})

describe('settings view', () => {
  const tax = { church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' }
  const fee = { id: 'neobroker', name: 'Neobroker', flat: '1.00', percent: '0', minimum: '0', maximum: null,
    savings_plan_flat: '0', savings_plan_percent: '0', free_savings_plans: true, is_example: true }
  it('saves the tax profile with decimals as strings', async () => {
    const calls = stubApi({
      'GET /api/settings/tax-profile': () => tax,
      'GET /api/settings/fee-profiles': () => [fee],
      'GET /api/settings/storage': () => ({ data_dir: '/d', portable: false, portable_flag: 'portable.flag' }),
      'GET /api/notifications': () => ({ enabled: false, chat_id: '', events: [], token_set: false, last_result: null }),
      'GET /api/settings/llm': () => ({ provider: 'none', endpoint: '', model: '' }),
      'GET /api/llm/status': () => ({ status: 'not_configured', provider: 'none', model: '', reason: null, allowed_models: [] }),
      'PUT /api/settings/tax-profile': (i) => JSON.parse(i!.body as string),
    })
    const w = mountView(SettingsView)
    await flushPromises()
    expect(w.text()).toContain('Neobroker')
    expect(w.text()).toContain('portable.flag')
    await w.find('section[aria-labelledby=tax-h] select').setValue('0.09')
    await w.find('input[type=checkbox]').setValue(true)
    await w.find('form').trigger('submit')
    await flushPromises()
    const put = calls.find((c) => c.method === 'PUT')!
    expect(JSON.parse(put.body!)).toEqual({ church_tax_rate: '0.09', joint: true, freistellungsauftrag_share: '1' })
    expect(w.text()).toContain('Gespeichert.')
  })
})

describe('data view', () => {
  it('renders the status table and the German state label', async () => {
    stubApi({
      'GET /api/data/status': () => ({
        as_of: '2026-01-02', fx_attribution: 'ECB',
        instruments: [{ instrument_id: 'X', name: 'Beispiel AG', state: 'stale', first_bar: '2020-01-01', last_bar: '2025-12-01',
          bar_count: 10, staleness_days: 32, gaps: [{ after: '2020-02-01', before: '2020-02-10', days: 9 }],
          errors: [{ provider: 'yahoo', occurred_at: 'x', message_key: 'data.error.network', detail: 'boom' }] }],
        fx: [],
      }),
      'GET /api/data/update': () => ({ state: 'idle', total: 0, done: 0, current: null, errors: [] }),
    })
    const w = mountView(DataView)
    await flushPromises()
    const row = w.find('tbody tr').text()
    expect(row).toContain('Beispiel AG')
    expect(row).toContain('Veraltet')
    expect(row).toContain('Netzwerkfehler')
  })
})

describe('research view', () => {
  const model = {
    model_id: 'ridge', version: 1, kind: 'ridge', status: 'champion', training_start: '2015-01-01',
    training_end: '2019-12-31', benchmark_id: 'bm-1', feature_set_id: 'fs-1', metrics: { ic: '0.0312' },
  }
  const full = {
    'GET /api/research/models': () => [model],
    'GET /api/research/models/ridge/1': () => ({
      ...model, hyperparameters: { alpha: '0.5' }, code_version: 'v0-test', artifact_sha256: 'ab'.repeat(32),
      history: [
        { status: 'candidate', gate_results: {}, reason: 'registered', created_at: '2026-01-01T00:00:00+00:00' },
        { status: 'champion', gate_results: { ic_gate: true }, reason: 'gates passed', created_at: '2026-01-02T00:00:00+00:00' },
      ],
    }),
    'GET /api/research/benchmarks': () => [{
      id: 'syn-world', version: 1, kind: 'single_instrument', instruments: ['SYN1'], rebalancing: 'cashflow',
      currency: 'EUR', content_hash: 'cd'.repeat(32), registered_at: '2026-01-01T00:00:00+00:00',
    }],
    'GET /api/research/reports': () => ({
      reports: [{
        file: 'wf.json', config_hash: 'abcdef123456', benchmark: 'syn-world@1', feature_snapshot_id: null, fold_count: 4,
        aggregate: { twr: { n: 4, mean: '0.0500', std: '0.01' }, excess_twr_vs_benchmark: { n: 4, mean: '0.0100', std: null } },
      }],
      unreadable: ['kaputt.json'],
    }),
  }

  it('shows an empty state when nothing is registered', async () => {
    stubApi({
      'GET /api/research/models': () => [],
      'GET /api/research/benchmarks': () => [],
      'GET /api/research/reports': () => ({ reports: [], unreadable: [] }),
    })
    const w = mountView(ResearchView)
    await flushPromises()
    expect(w.text()).toContain('Noch nichts registriert')
    expect(w.findAll('table')).toHaveLength(0)
  })

  it('lists models, benchmarks and reports; detail shows promotion history', async () => {
    stubApi(full)
    const w = mountView(ResearchView)
    await flushPromises()
    expect(w.findAll('table')).toHaveLength(3)
    expect(w.text()).toContain('ic 0.0312')
    expect(w.text()).toContain('Champion')
    expect(w.text()).toContain('syn-world')
    expect(w.text()).toContain('Bericht nicht lesbar: kaputt.json')
    await w.find('button').trigger('click')
    await flushPromises()
    const detail = w.find('[aria-labelledby=detail-h]')
    expect(detail.text()).toContain('Modell ridge, Version 1')
    expect(detail.text()).toContain('ic_gate: bestanden')
    expect(detail.findAll('tbody tr')).toHaveLength(2)
  })

  it('reports an API failure', async () => {
    stubApi({})
    const w = mountView(ResearchView)
    await flushPromises()
    expect(w.find('[role=alert]').text()).toContain('nicht geladen')
  })
})

describe('comparison view', () => {
  const entry = (id: string, kind: string) => ({
    kind, id, name: id, strategy_kind: 'passive', status: 'ok', rank: 1, final_value: '100.00',
    metrics: { twr: '0.05', xirr: null, max_drawdown: '0.01', fees: '1.00', taxes: '0' },
    decisions: { total: 1, do_nothing: 0, by_type: [{ kind: 'strategy', outcome: 'hold', count: 1 }] },
    crisis: { triggers: 0, by_level: {} },
    ...(kind === 'portfolio' ? { variants: [], counterfactual: { status: 'ok', deltas: { final_value: '-2.50' } } } : {}),
  })
  it('posts the selection and renders the report with formatted values', async () => {
    const calls = stubApi({
      'GET /api/portfolios': () => [{ portfolio_id: 'a', name: 'Depot A' }],
      'GET /api/research/benchmarks': () => [{ id: 'b', version: 1 }],
      'POST /api/comparison': () => ({
        report: {
          period: { start: '2021-01-01', end: '2021-02-01' }, conditions: { identical: false, differences: [{ portfolio_id: 'a', field: 'joint' }] },
          agents: [entry('a', 'portfolio')], benchmarks: [entry('b@1', 'benchmark')],
        },
        files: null,
      }),
    })
    const w = mountView(ComparisonView)
    await flushPromises()
    await w.findAll('input[type=checkbox]')[0].setValue(true)
    await w.findAll('input[type=checkbox]')[1].setValue(true)
    await w.find('form').trigger('submit')
    await flushPromises()
    expect(JSON.parse(calls.at(-1)!.body!)).toMatchObject({ portfolio_ids: ['a'], benchmarks: [{ id: 'b', version: 1 }], export: false })
    expect(w.text().replace(/\s/g, ' ')).toContain('5,00 %')
    expect(w.text()).toContain('-2,50')
    expect(w.text()).toContain('a: joint')
    expect(w.text()).toContain('nichts getan')
  })
})
