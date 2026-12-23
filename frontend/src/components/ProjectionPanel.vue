<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import * as echarts from 'echarts'
import { activeTheme, chartBase } from '@/theme'
import { apiGet, apiSend } from '@/api/client'
import type { DepotSummary } from '@/components/DepotSummaryCard.vue'
import { activeMonthlyAmount, type SavingsPlan } from '@/savingsPlans'
import { useFormat } from '@/i18n/format'

interface Projection {
  status: 'ok' | 'insufficient_history' | 'prices_not_daily' | 'no_valuation' | 'tax_not_modelled'
  months?: number; paths?: number; seed?: number; probability?: string; target?: string
  percentiles?: Record<string, string[]>; success_probability?: string; depletion_month?: Record<string, number | null>; monthly_withdrawal?: string; return_source?: string; benchmark?: string | null
  benchmark_price_return_only?: boolean; tax_model?: string | null; flags?: string[]; tax_flags?: string[]; tax_paid_median?: string; not_modelled?: string[]; returns?: number; required?: number; steps_per_year?: string; as_of?: string
}
const props = defineProps<{ portfolioId: string }>()
const { t } = useI18n()
const target = ref('100000')
const years = ref(20)
const monthly = ref('200')
const withdrawal = ref('0')
const withdrawalStart = ref(0)
const indexation = ref('0')
const withTax = ref(false)
const benchmark = ref('')
const result = ref<Projection | null>(null)
const failed = ref(false)
const startValue = ref<{ value: string; day: string } | null>(null)
const prefilled = ref(false)
const busy = ref(false)
const chart = ref<HTMLElement>()
let plot: echarts.ECharts | undefined
const { number, day } = useFormat()
const money = (v: string | number | undefined) => number(v, { style: 'currency', currency: 'EUR' })
const percent = (v: string | undefined) => number(v, { style: 'percent', maximumFractionDigits: 1 })
const PERCENTILES = ['5', '25', '50', '75', '95']
/** Text alternative of the chart (WCAG 1.1.1): percentile values at each full year. */
const rows = computed(() => (result.value?.percentiles ? Array.from({ length: Math.floor((result.value.months ?? 0) / 12) + 1 }, (_, y) => ({ year: y, values: PERCENTILES.map(k => result.value?.percentiles?.[k]?.[y * 12]) })) : []))
const withdrawing = computed(() => Number(result.value?.monthly_withdrawal ?? 0) > 0)
/** Reichweite as "x years y months" from a depletion month. */
const span = (m: number) => t('portfolio.projection.span', { years: Math.floor(m / 12), months: m % 12 })
const reach = (k: string) => { const m = result.value?.depletion_month?.[k]; return m == null ? t('portfolio.projection.notDepleted') : span(m) }
const label = (p: string) => t('portfolio.projection.percentile', { p })

async function run() {
  busy.value = true
  failed.value = false
  try {
    const withdrawals = Number(withdrawal.value) > 0 ? { monthly_withdrawal: String(withdrawal.value), withdrawal_start_month: withdrawalStart.value, indexation: String(indexation.value), ...(withTax.value ? { tax_model: 'gain_share' } : {}) } : {}
    result.value = await apiSend<Projection>('POST', `/portfolios/${props.portfolioId}/projection`, {
      target: String(target.value), years: years.value, monthly_contribution: String(monthly.value), benchmark: benchmark.value || null, ...withdrawals,
    })
  } catch { failed.value = true; result.value = null } finally { busy.value = false }
}
function draw() {
  plot?.dispose()
  plot = undefined
  const r = result.value
  if (!chart.value || !r?.percentiles) return
  plot = echarts.init(chart.value)
  plot.setOption(chartBase())
  const css = getComputedStyle(document.documentElement)
  const color = (n: number) => css.getPropertyValue(`--chart-${n}`)
  const p = r.percentiles
  const x = Array.from({ length: (r.months ?? 0) + 1 }, (_, i) => i / 12)
  const line = (key: string, c: string, width: number) => ({ name: label(key), type: 'line' as const, data: p[key], showSymbol: false, lineStyle: { width, color: c }, itemStyle: { color: c } })
  plot.setOption({
    animation: false,
    legend: { type: 'scroll', top: 0, textStyle: { color: css.getPropertyValue('--color-text') } },
    tooltip: { trigger: 'axis' },
    grid: { left: 10, right: 15, bottom: 30, top: 50, containLabel: true },
    xAxis: { type: 'category', data: x.map(v => number(v, { maximumFractionDigits: 1 })), name: t('portfolio.projection.yearsAxis'), nameLocation: 'middle', nameGap: 24, axisLabel: { hideOverlap: true } },
    yAxis: { type: 'value', axisLabel: { formatter: (value: number) => number(value, { notation: 'compact' }) } },
    series: [
      line('5', color(6), 1), line('25', color(4), 1), line('50', color(1), 3), line('75', color(4), 1), line('95', color(6), 1),
      { name: t('portfolio.projection.target'), type: 'line', data: [], markLine: { silent: true, symbol: 'none', label: { show: false }, lineStyle: { color: color(3), type: 'dashed' }, data: [{ yAxis: Number(r.target) }] }, lineStyle: { color: color(3), type: 'dashed' }, itemStyle: { color: color(3) } },
      ...(r.depletion_month?.['50'] != null ? [{ name: t('portfolio.projection.depletionMarker'), type: 'line' as const, data: [], markLine: { silent: true, symbol: 'none', label: { show: false }, lineStyle: { color: color(2), type: 'dotted' as const, width: 2 }, data: [{ xAxis: r.depletion_month['50'] }] }, lineStyle: { color: color(2), type: 'dotted' as const }, itemStyle: { color: color(2) } }] : []),
    ],
  })
}
watch([result, activeTheme], async () => { await nextTick(); draw() })
/** Pre-fills the form from the depot: its current value and the savings plans active now. */
async function prefill() {
  startValue.value = null
  prefilled.value = false
  const id = props.portfolioId
  try {
    const [sum, plans] = await Promise.all([
      apiGet<DepotSummary>(`/portfolios/${id}/summary`),
      apiGet<{ savings_amount: string; versions: { plans: SavingsPlan[] }[] }>(`/portfolios/${id}/savings-plans`),
    ])
    if (id !== props.portfolioId) return
    if (sum.value && sum.day) startValue.value = { value: sum.value, day: sum.day }
    const current = plans.versions.at(-1)
    const amount = current ? activeMonthlyAmount(current.plans, (sum.day ?? new Date().toISOString().slice(0, 10)).slice(0, 7)) : plans.savings_amount
    monthly.value = amount
    prefilled.value = true
  } catch { /* the form keeps its defaults */ }
}
watch(() => props.portfolioId, () => { result.value = null; void prefill() }, { immediate: true })
const resize = () => plot?.resize()
window.addEventListener('resize', resize)
onUnmounted(() => { window.removeEventListener('resize', resize); plot?.dispose() })
</script>

<template>
  <section
    class="card"
    data-testid="projection"
  >
    <h2>{{ $t('portfolio.projection.title') }}</h2>
    <p>{{ $t('portfolio.projection.disclaimer') }}</p>
    <p
      v-if="startValue"
      data-testid="projection-start"
    >
      {{ $t('portfolio.projection.startValue', { value: money(startValue.value), day: day(startValue.day) }) }}
    </p>
    <p
      v-if="prefilled"
      class="muted"
      data-testid="projection-prefilled"
    >
      {{ $t('portfolio.projection.prefilled') }}
    </p>
    <form
      class="projection-form"
      @submit.prevent="run"
    >
      <label>{{ $t('portfolio.projection.targetInput') }} <input
        v-model="target"
        type="number"
        min="1"
        step="any"
        required
      ></label>
      <label>{{ $t('portfolio.projection.years') }} <input
        v-model.number="years"
        type="number"
        min="1"
        max="40"
        step="1"
        required
      ></label>
      <label>{{ $t('portfolio.projection.monthly') }} <input
        v-model="monthly"
        type="number"
        min="0"
        step="any"
        required
      ></label>
      <label>{{ $t('portfolio.projection.withdrawal') }} <input
        v-model="withdrawal"
        type="number"
        min="0"
        step="any"
        required
      ></label>
      <label>{{ $t('portfolio.projection.withdrawalStart') }} <input
        v-model.number="withdrawalStart"
        type="number"
        min="0"
        :max="years * 12"
        step="1"
        required
      ></label>
      <label>{{ $t('portfolio.projection.indexation') }} <input
        v-model="indexation"
        type="number"
        min="0"
        max="100"
        step="any"
        required
      ></label>
      <label>{{ $t('portfolio.projection.benchmark') }} <input
        v-model="benchmark"
        type="text"
      ></label>
      <label class="check"><input
        v-model="withTax"
        type="checkbox"
      > {{ $t('portfolio.projection.tax') }}</label>
      <button :disabled="busy">
        {{ $t('portfolio.projection.run') }}
      </button>
    </form>
    <p
      v-if="failed"
      class="error"
      role="alert"
    >
      {{ $t('portfolio.projection.failed') }}
    </p>
    <template v-if="result">
      <p
        v-if="result.status === 'no_valuation'"
        class="error"
      >
        {{ $t('portfolio.projection.noValuation') }}
      </p>
      <p
        v-else-if="result.status === 'insufficient_history'"
        class="error"
      >
        {{ $t('portfolio.projection.insufficient', { have: result.returns, need: result.required }) }}
      </p>
      <p
        v-else-if="result.status === 'prices_not_daily'"
        class="error"
        data-testid="projection-prices-not-daily"
      >
        {{ $t(result.return_source === 'benchmark' ? 'portfolio.projection.benchmarkNotDaily' : 'portfolio.projection.notDaily', { id: result.benchmark, steps: number(result.steps_per_year, { maximumFractionDigits: 0 }) }) }}
      </p>
      <p
        v-else-if="result.status === 'tax_not_modelled'"
        class="error"
        data-testid="projection-tax-not-modelled"
      >
        {{ $t(result.flags?.includes('tax_price_changed') ? 'portfolio.projection.taxPriceChanged' : 'portfolio.projection.taxNotModelled') }}
      </p>
      <template v-else>
        <p data-testid="projection-probability">
          {{ $t('portfolio.projection.probability', { target: money(result.target), probability: percent(result.probability) }) }}
        </p>
        <template v-if="withdrawing">
          <p data-testid="projection-success">
            {{ $t('portfolio.projection.success', { probability: percent(result.success_probability) }) }}
          </p>
          <p data-testid="projection-reach">
            {{ $t('portfolio.projection.reach', { median: reach('50'), p25: reach('25'), p5: reach('5') }) }}
          </p>
        </template>
        <div
          ref="chart"
          class="chart"
          role="img"
          :aria-label="$t('portfolio.projection.chart')"
        />
        <details data-testid="projection-table">
          <summary>{{ $t('portfolio.projection.chartTable') }}</summary>
          <div
            class="table-wrap"
            tabindex="0"
          >
            <table>
              <caption>{{ $t('portfolio.projection.chart') }}</caption>
              <thead>
                <tr>
                  <th scope="col">
                    {{ $t('portfolio.projection.yearColumn') }}
                  </th>
                  <th
                    v-for="k in PERCENTILES"
                    :key="k"
                    scope="col"
                    class="num"
                  >
                    {{ label(k) }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="r in rows"
                  :key="r.year"
                >
                  <th scope="row">
                    {{ r.year }}
                  </th>
                  <td
                    v-for="(v, i) in r.values"
                    :key="i"
                    class="num"
                  >
                    {{ money(v) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </details>
        <p v-if="result.return_source === 'benchmark'">
          {{ $t('portfolio.projection.sourceBenchmark', { id: result.benchmark }) }}
          <template v-if="result.benchmark_price_return_only">
            {{ $t('portfolio.projection.priceOnly') }}
          </template>
        </p>
        <p v-else>
          {{ $t('portfolio.projection.sourcePortfolio') }}
        </p>
        <p>{{ $t('portfolio.projection.method', { paths: result.paths, seed: result.seed }) }}</p>
        <div
          v-if="result.tax_model"
          data-testid="projection-tax"
        >
          <p>{{ $t('portfolio.projection.taxModel', { paid: money(result.tax_paid_median) }) }}</p>
          <ul>
            <li
              v-for="f in result.tax_flags"
              :key="f"
            >
              {{ $t(`portfolio.projection.taxFlags.${f}`) }}
            </li>
          </ul>
        </div>
        <p>{{ $t(result.tax_model ? 'portfolio.projection.notModelledTax' : 'portfolio.projection.notModelled') }}</p>
      </template>
    </template>
  </section>
</template>

<style scoped>
.projection-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr)); gap: var(--space-3); align-items: end; }
.projection-form label { display: grid; gap: var(--space-1, 0.25rem); min-width: 0; }
.projection-form input { min-width: 0; width: 100%; box-sizing: border-box; }
.projection-form .check { grid-template-columns: auto 1fr; align-items: center; }
.projection-form .check input { width: 1.5rem; height: 1.5rem; }
.chart { width: 100%; height: 20rem; }
</style>
