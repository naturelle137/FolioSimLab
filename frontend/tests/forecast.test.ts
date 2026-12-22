import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ForecastPanel from '@/components/ForecastPanel.vue'
import de from '@/locales/de.json'
import { createAppI18n } from '@/i18n'
import { chronos, linear } from './forecastFixture'

vi.mock('echarts', () => ({ init: () => ({ setOption: vi.fn(), dispose: vi.fn(), resize: vi.fn() }) }))
afterEach(() => vi.unstubAllGlobals())

async function mountWith(body: unknown, ok = true) {
  vi.stubGlobal('fetch', async () => ({ ok, status: ok ? 200 : 500, statusText: '', json: async () => body }))
  const w = mount(ForecastPanel, { global: { plugins: [createAppI18n()] } })
  await flushPromises()
  return w
}

describe('forecast panel', () => {
  it('shows the empty state in words without a CLI command when no run exists', async () => {
    const w = await mountWith({ reports: [], unreadable: [] })
    expect(w.get('[data-testid=forecast-empty]').text()).toContain(de.forecast.empty)
    expect(w.get('[data-testid=forecast-empty]').text()).not.toContain('foliosimlab')
    expect(w.text()).toContain(de.forecast.disclaimer)
  })
  it('reports a load failure instead of an empty state', async () => {
    const w = await mountWith({}, false)
    expect(w.get('[role=alert]').text()).toBe(de.forecast.loadFailed)
    expect(w.find('[data-testid=forecast-empty]').exists()).toBe(false)
  })
  it('renders coverage before/after conformal with gate and band status', async () => {
    const w = await mountWith({ reports: [linear, chronos], unreadable: [] })
    expect(w.get('[data-testid=gate-status]').text()).toBe(de.forecast.gateFailed)
    const rows = w.findAll('[data-testid=coverage-table] tbody tr').map((r) => r.findAll('td').map((c) => c.text().replace(/\u00a0/g, ' ')))
    expect(rows).toEqual([
      ['80,0 %', '600', '72,7 %', '79,5 %', '76,5 % – 83,5 %', 'ja'],
      ['50,0 %', '600', '44,3 %', '43,0 %', '46,0 % – 54,0 %', 'nein'],
    ])
    expect(w.findAll('[data-testid=fold-table] tbody tr')).toHaveLength(3)
  })
  it('switches horizon and marks Chronos-2 as not PIT-clean, only where a benchmark exists', async () => {
    const w = await mountWith({ reports: [linear, chronos], unreadable: [] })
    const badge = w.get('[data-testid=pit-badge]')
    expect(badge.text()).toBe(de.forecast.pitBadge)
    expect(badge.attributes('title')).toBe(de.forecast.notPitCleanHint)
    expect(w.get('[data-testid=chronos-table]').text()).toContain('chronos-2')
    await w.findAll('select')[1].setValue(5)
    expect(w.find('[data-testid=pit-badge]').exists()).toBe(false)
    expect(w.get('[data-testid=no-chronos]').text()).toBe(de.forecast.noBenchmark)
    expect(w.findAll('[data-testid=coverage-table] tbody tr')).toHaveLength(1)
  })
  it('flags runs without conformal section and a not-evaluated gate', async () => {
    const plain = { ...linear, conformal: null }
    expect((await mountWith({ reports: [plain], unreadable: [] })).find('[data-testid=not-conformal]').exists()).toBe(true)
    const open = { ...linear, conformal: { ...linear.conformal, gate: { status: 'not_evaluated', reason: 'no gates', results: {} } } }
    const w = await mountWith({ reports: [open], unreadable: [] })
    expect(w.get('[data-testid=gate-status]').text()).toBe(de.forecast.gateNotEvaluated)
    expect(w.text()).toContain('no gates')
  })
})
