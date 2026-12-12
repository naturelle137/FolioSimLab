<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import * as echarts from 'echarts'
import { activeTheme, chartBase } from '@/theme'
import { apiSend } from '@/api/client'
import { useFormat } from '@/i18n/format'

interface Projection {
  status: 'ok' | 'insufficient_history' | 'no_valuation'
  months?: number; paths?: number; seed?: number; probability?: string; target?: string
  percentiles?: Record<string, string[]>; return_source?: string; benchmark?: string | null
  benchmark_price_return_only?: boolean; returns?: number; required?: number; as_of?: string
}
const props = defineProps<{ portfolioId: string }>()
const { t } = useI18n()
const target = ref('100000')
const years = ref(20)
const monthly = ref('200')
const benchmark = ref('')
const result = ref<Projection | null>(null)
const failed = ref(false)
const busy = ref(false)
const chart = ref<HTMLElement>()
let plot: echarts.ECharts | undefined
const { number } = useFormat()
const money = (v: string | number | undefined) => number(v, { style: 'currency', currency: 'EUR' })
const percent = (v: string | undefined) => number(v, { style: 'percent', maximumFractionDigits: 1 })
const PERCENTILES = ['5', '25', '50', '75', '95']
/** Text alternative of the chart (WCAG 1.1.1): percentile values at each full year. */
const rows = computed(() => (result.value?.percentiles ? Array.from({ length: Math.floor((result.value.months ?? 0) / 12) + 1 }, (_, y) => ({ year: y, values: PERCENTILES.map(k => result.value?.percentiles?.[k]?.[y * 12]) })) : []))
const label = (p: string) => t('portfolio.projection.percentile', { p })

async function run() {
  busy.value = true
  failed.value = false
  try {
    result.value = await apiSend<Projection>('POST', `/portfolios/${props.portfolioId}/projection`, {
      target: String(target.value), years: years.value, monthly_contribution: String(monthly.value), benchmark: benchmark.value || null,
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
    ],
  })
}
watch([result, activeTheme], async () => { await nextTick(); draw() })
watch(() => props.portfolioId, () => { result.value = null })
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
      <label>{{ $t('portfolio.projection.benchmark') }} <input
        v-model="benchmark"
        type="text"
      ></label>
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
      <template v-else>
        <p data-testid="projection-probability">
          {{ $t('portfolio.projection.probability', { target: money(result.target), probability: percent(result.probability) }) }}
        </p>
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
        <p>{{ $t('portfolio.projection.notModelled') }}</p>
      </template>
    </template>
  </section>
</template>

<style scoped>
.projection-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 12rem), 1fr)); gap: var(--space-3); align-items: end; }
.projection-form label { display: grid; gap: var(--space-1, 0.25rem); min-width: 0; }
.projection-form input { min-width: 0; width: 100%; box-sizing: border-box; }
.chart { width: 100%; height: 20rem; }
</style>
