<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import * as echarts from 'echarts'
import { activeTheme, chartBase } from '@/theme'
import { apiGet } from '@/api/client'
import { useFormat } from '@/i18n/format'

interface Interval { coverage: number; width: number }
interface Metrics { n: number; intervals: Record<string, Interval> }
interface Fold extends Metrics { fold: number }
interface Horizon { horizon: number; folds: Fold[]; overall: Metrics }
interface CoverageRow {
  horizon: number; nominal: number; n: number; raw_coverage: number; conformal_coverage: number
  band: [number, number]; in_band: boolean
}
interface Gate { status: 'evaluated' | 'not_evaluated'; reason?: string; results: Record<string, boolean> }
interface Forecast {
  file: string; model_id: string; kind: string; horizons: Horizon[]; pit_clean: boolean; label: string | null
  conformal: { method: string; gate: Gate; coverage: CoverageRow[] } | null
}

const { t } = useI18n()
const reports = ref<Forecast[]>([])
const unreadable = ref<string[]>([])
const loaded = ref(false)
const failed = ref(false)
const file = ref('')
const horizon = ref(0)
const chart = ref<HTMLElement>()
let plot: echarts.ECharts | undefined

const models = computed(() => reports.value.filter((r) => r.pit_clean))
const model = computed(() => models.value.find((r) => r.file === file.value))
const hz = computed(() => model.value?.horizons.find((h) => h.horizon === horizon.value))
const intervals = computed(() => Object.keys(hz.value?.overall.intervals ?? {}).sort((a, b) => Number(b) - Number(a)))
const chronos = computed(() => {
  const m = reports.value.find((r) => !r.pit_clean)
  return m ? { report: m, horizon: m.horizons.find((h) => h.horizon === horizon.value) } : null
})
const rows = computed(() => (model.value?.conformal?.coverage ?? []).filter((r) => r.horizon === horizon.value))
const gate = computed(() => {
  const g = model.value?.conformal?.gate
  if (!g) return null
  if (g.status === 'not_evaluated') return { key: 'notEvaluated', ok: null, reason: g.reason }
  return Object.values(g.results).every(Boolean) ? { key: 'passed', ok: true } : { key: 'failed', ok: false }
})

const fmt = useFormat()
const pct = (v: number) => fmt.percent(v, { minimumFractionDigits: 1, maximumFractionDigits: 1 })
const num = (v: number) => fmt.number(v, { maximumFractionDigits: 4 })
const range = (b: [number, number]) => `${pct(b[0])} – ${pct(b[1])}`
const cli = 'foliosimlab research forecast train --config forecast.yaml --conformal'
const interval = (nominal: string) => pct(Number(nominal))

watch(models, (m) => { if (!m.some((r) => r.file === file.value)) file.value = m[0]?.file ?? '' }, { immediate: true })
watch(model, (m) => { if (m && !m.horizons.some((h) => h.horizon === horizon.value)) horizon.value = m.horizons[0]?.horizon ?? 0 }, { immediate: true })

function draw() {
  plot?.dispose()
  plot = undefined
  const h = hz.value
  if (!chart.value || !h) return
  plot = echarts.init(chart.value)
  plot.setOption(chartBase())
  const css = getComputedStyle(document.documentElement)
  const color = (n: number) => css.getPropertyValue(`--chart-${n}`)
  const text = css.getPropertyValue('--color-text')
  plot.setOption({
    animation: false,
    legend: { type: 'scroll', top: 0, textStyle: { color: text } },
    tooltip: { trigger: 'axis', valueFormatter: (v: number) => pct(v) },
    grid: { left: 10, right: 15, bottom: 30, top: 50, containLabel: true },
    xAxis: { type: 'category', data: h.folds.map((f) => String(f.fold)), name: t('forecast.fold'), nameLocation: 'middle', nameGap: 24 },
    yAxis: { type: 'value', min: 0, max: 1, axisLabel: { formatter: (v: number) => pct(v) } },
    series: intervals.value.map((i, k) => ({
      name: `${t('forecast.coverage')} ${interval(i)}`, type: 'line', symbolSize: 7,
      data: h.folds.map((f) => f.intervals[i]?.coverage ?? null),
      lineStyle: { color: color(k + 1), width: 2 }, itemStyle: { color: color(k + 1) },
      markLine: { silent: true, symbol: 'none', label: { show: false }, lineStyle: { color: color(k + 1), type: 'dashed' }, data: [{ yAxis: Number(i) }] },
    })),
  })
}
watch([hz, activeTheme], async () => { await nextTick(); draw() })
const resize = () => plot?.resize()
window.addEventListener('resize', resize)
onUnmounted(() => { window.removeEventListener('resize', resize); plot?.dispose() })

onMounted(async () => {
  try {
    const r = await apiGet<{ reports: Forecast[]; unreadable: string[] }>('/research/forecasts')
    reports.value = r.reports
    unreadable.value = r.unreadable
  } catch {
    failed.value = true
  }
  loaded.value = true
  await nextTick()
  draw()
})
</script>

<template>
  <section
    class="card"
    aria-labelledby="forecast-h"
    data-testid="forecast-view"
  >
    <h2 id="forecast-h">
      {{ $t('forecast.title') }}
    </h2>
    <p class="muted">
      {{ $t('forecast.disclaimer') }}
    </p>
    <p
      v-if="failed"
      class="error"
      role="alert"
    >
      {{ $t('forecast.loadFailed') }}
    </p>
    <template v-else-if="loaded">
      <div
        v-if="!models.length"
        data-testid="forecast-empty"
      >
        <p class="muted">
          {{ $t('forecast.empty') }}
        </p>
        <code class="cmd">{{ cli }}</code>
      </div>
      <template v-else>
        <div class="controls">
          <label class="field">
            {{ $t('forecast.model') }}
            <select v-model="file">
              <option
                v-for="r in models"
                :key="r.file"
                :value="r.file"
              >{{ `${r.model_id} (${r.kind})` }}</option>
            </select>
          </label>
          <label class="field">
            {{ $t('forecast.horizon') }}
            <select v-model.number="horizon">
              <option
                v-for="h in model?.horizons ?? []"
                :key="h.horizon"
                :value="h.horizon"
              >{{ $t('forecast.horizonDays', { n: h.horizon }) }}</option>
            </select>
          </label>
        </div>

        <h3>{{ $t('forecast.perFold') }}</h3>
        <div
          ref="chart"
          class="chart"
          role="img"
          :aria-label="$t('forecast.chartLabel')"
        />
        <div
          class="table-wrap"
          tabindex="0"
        >
          <table data-testid="fold-table">
            <thead>
              <tr>
                <th>{{ $t('forecast.fold') }}</th>
                <th class="num">
                  {{ $t('forecast.observations') }}
                </th>
                <template
                  v-for="i in intervals"
                  :key="i"
                >
                  <th class="num">
                    {{ $t('forecast.coverage') }} {{ interval(i) }}
                  </th>
                  <th class="num">
                    {{ $t('forecast.width') }} {{ interval(i) }}
                  </th>
                </template>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="f in hz?.folds ?? []"
                :key="f.fold"
              >
                <td>{{ f.fold }}</td>
                <td class="num">
                  {{ f.n }}
                </td>
                <template
                  v-for="i in intervals"
                  :key="i"
                >
                  <td class="num">
                    {{ pct(f.intervals[i].coverage) }}
                  </td>
                  <td class="num">
                    {{ num(f.intervals[i].width) }}
                  </td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>

        <h3>{{ $t('forecast.conformal') }}</h3>
        <p
          v-if="!model?.conformal"
          class="muted"
          data-testid="not-conformal"
        >
          {{ $t('forecast.notConformal') }}
        </p>
        <template v-else>
          <p>
            {{ $t('forecast.gateLabel') }}
            <span
              class="badge"
              :class="{ ok: gate?.ok === true, bad: gate?.ok === false }"
              data-testid="gate-status"
            >{{ $t(`forecast.${gate?.key === 'passed' ? 'gatePassed' : gate?.key === 'failed' ? 'gateFailed' : 'gateNotEvaluated'}`) }}</span>
            <span
              v-if="gate?.reason"
              class="muted"
            >{{ $t('forecast.gateReason', { reason: gate.reason }) }}</span>
          </p>
          <div
            class="table-wrap"
            tabindex="0"
          >
            <table data-testid="coverage-table">
              <thead>
                <tr>
                  <th class="num">
                    {{ $t('forecast.nominal') }}
                  </th>
                  <th class="num">
                    {{ $t('forecast.observations') }}
                  </th>
                  <th class="num">
                    {{ $t('forecast.rawCoverage') }}
                  </th>
                  <th class="num">
                    {{ $t('forecast.conformalCoverage') }}
                  </th>
                  <th class="num">
                    {{ $t('forecast.band') }}
                  </th>
                  <th>{{ $t('forecast.inBand') }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="r in rows"
                  :key="r.nominal"
                >
                  <td class="num">
                    {{ pct(r.nominal) }}
                  </td>
                  <td class="num">
                    {{ r.n }}
                  </td>
                  <td class="num">
                    {{ pct(r.raw_coverage) }}
                  </td>
                  <td class="num">
                    {{ pct(r.conformal_coverage) }}
                  </td>
                  <td class="num">
                    {{ range(r.band) }}
                  </td>
                  <td :class="r.in_band ? 'ok-text' : 'bad-text'">
                    {{ r.in_band ? $t('forecast.yes') : $t('forecast.no') }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>

        <h3>{{ $t('forecast.benchmark') }}</h3>
        <p
          v-if="!chronos?.horizon"
          class="muted"
          data-testid="no-chronos"
        >
          {{ $t('forecast.noBenchmark') }}
        </p>
        <div
          v-else
          class="table-wrap"
          tabindex="0"
        >
          <table data-testid="chronos-table">
            <thead>
              <tr>
                <th>{{ $t('forecast.benchmark') }}</th>
                <th class="num">
                  {{ $t('forecast.observations') }}
                </th>
                <template
                  v-for="i in intervals"
                  :key="i"
                >
                  <th class="num">
                    {{ $t('forecast.coverage') }} {{ interval(i) }}
                  </th>
                  <th class="num">
                    {{ $t('forecast.width') }} {{ interval(i) }}
                  </th>
                </template>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="[name, m, badge] in [[model?.model_id, hz?.overall, false], [chronos.report.model_id, chronos.horizon.overall, true]] as const"
                :key="name"
              >
                <td>
                  {{ name }}
                  <span
                    v-if="badge"
                    class="badge bad"
                    tabindex="0"
                    data-testid="pit-badge"
                    :title="$t('forecast.notPitCleanHint')"
                    :aria-label="`${$t('forecast.pitBadge')}: ${$t('forecast.notPitCleanHint')}`"
                  >{{ $t('forecast.pitBadge') }}</span>
                </td>
                <td class="num">
                  {{ m?.n }}
                </td>
                <template
                  v-for="i in intervals"
                  :key="i"
                >
                  <td class="num">
                    {{ m?.intervals[i] ? pct(m.intervals[i].coverage) : $t('forecast.unavailable') }}
                  </td>
                  <td class="num">
                    {{ m?.intervals[i] ? num(m.intervals[i].width) : $t('forecast.unavailable') }}
                  </td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>
        <p
          v-if="chronos?.horizon"
          class="muted"
        >
          {{ $t('forecast.notPitCleanHint') }}
        </p>
      </template>
      <ul
        v-if="unreadable.length"
        class="error"
      >
        <li
          v-for="f in unreadable"
          :key="f"
        >
          {{ $t('forecast.unreadable', { file: f }) }}
        </li>
      </ul>
    </template>
  </section>
</template>

<style scoped>
.controls { display: flex; flex-wrap: wrap; gap: var(--space-4); }
.chart { width: 100%; height: 18rem; }
.cmd { display: block; padding: var(--space-2) var(--space-3); background: var(--color-surface-alt); border-radius: var(--radius-sm); font-family: var(--font-family-mono); overflow-wrap: anywhere; }
.badge { display: inline-block; padding: 0 var(--space-3); border: 2px solid var(--color-border); border-radius: var(--radius-lg); font-weight: var(--font-weight-bold); background: var(--color-surface-alt); }
.badge.ok { border-color: var(--color-positive); color: var(--color-positive); }
.badge.bad { border-color: var(--color-negative); color: var(--color-negative); }
.ok-text { color: var(--color-positive); }
.bad-text { color: var(--color-negative); }
</style>
