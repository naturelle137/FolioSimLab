<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import * as echarts from 'echarts'
import { activeTheme, chartBase } from '@/theme'
import { ApiError, apiGet, apiSend } from '@/api/client'
import { useFormat } from '@/i18n/format'

/** Shadow alternatives of a real depot (`/api/portfolios/{id}/alternatives`, #367). */
interface Point { day: string; value: string | null; net_liquidation_value: string | null }
interface Entry { value: string | null; net_liquidation_value: string | null; fees: string | null; taxes: string | null; series: Point[] }
interface Alternative extends Partial<Entry> {
  shadow_id: string
  alternative: string
  kind: 'keep' | 'switch' | 'rebalance' | 'hybrid'
  in_sample_until: string | null
  /** Strategy shadows only: whether the strategy has traded on its own yet. */
  decided?: boolean | null
  benchmark: string | null
  status: 'ok' | 'pending'
  verdict: 'better' | 'worse' | 'equal' | 'unavailable' | 'pending'
  basis: 'net' | 'value' | null
  difference: string | null
}
interface Comparison { takeover: string; as_of: string | null; limit: number; depot: Entry | null; alternatives: Alternative[]; available: string[] }
interface Job { job_id: string; state: string }

const props = defineProps<{ portfolioId: string; name: string; lastDay: string | null }>()
const { t, te } = useI18n()
const { number, day } = useFormat()
const data = ref<Comparison | null>(null)
const failed = ref(false)
const errorKey = ref('')
const busy = ref(false)
const chart = ref<HTMLElement>()
let plot: echarts.ECharts | undefined
let timer: ReturnType<typeof setTimeout> | undefined

const money = (v: string | null | undefined) => (v == null ? '–' : number(v, { style: 'currency', currency: 'EUR' }))
const signed = (v: string | null | undefined) => (v == null ? '–' : number(v, { style: 'currency', currency: 'EUR', signDisplay: 'exceptZero' }))
/** `msci-world@1` -> the name of the benchmark, else its id. */
const benchmarkName = (ref: string | null) => {
  const id = (ref ?? '').split('@')[0] ?? ''
  return te(`alternatives.benchmarks.${id}`) ? t(`alternatives.benchmarks.${id}`) : id
}
const label = (a: Alternative) => (a.kind === 'switch' ? t('alternatives.names.switch', { benchmark: benchmarkName(a.benchmark) }) : t(`alternatives.names.${a.kind}`))
/** Strategy shadows only: which part of the run was chosen with hindsight (in-sample). */
const isStrategy = (a: Alternative) => a.kind === 'rebalance' || a.kind === 'hybrid'
const sample = (a: Alternative) => (a.in_sample_until ? t('alternatives.sample.mixed', { date: day(a.in_sample_until) }) : t('alternatives.sample.out'))
const undecided = (a: Alternative) => a.status === 'ok' && a.decided === false
/** The key of an available alternative as the request that creates it. */
const request = (key: string) => {
  const [kind = '', ref = ''] = key.split(':')
  return kind === 'switch' || kind === 'hybrid' ? { kind, benchmark: ref.split('@')[0] } : { kind }
}
/** One plain sentence per alternative: what it would have yielded compared with the depot. */
const sentence = (a: Alternative) => {
  const params = { name: label(a), date: day(data.value?.takeover ?? ''), amount: a.difference == null ? '' : money(String(Math.abs(Number(a.difference)))), basis: a.basis ? t(`alternatives.basis.${a.basis}`) : '' }
  const text = t(`alternatives.sentence.${a.verdict}`, params)
  return undecided(a) ? `${text} ${t('alternatives.sentence.undecided')}` : text
}
const rows = computed(() => (data.value?.alternatives ?? []).filter(a => a.status === 'ok'))
const pending = computed(() => (data.value?.alternatives ?? []).some(a => a.status === 'pending'))
const missing = computed(() => data.value?.available ?? [])
const chosen = ref<string[]>([])
const slots = computed(() => Math.max((data.value?.limit ?? 0) - (data.value?.alternatives.length ?? 0), 0))
const nameOf = (key: string) => label({ kind: request(key).kind, benchmark: key.split(':')[1] ?? null } as Alternative)
watch(missing, m => { chosen.value = m.slice(0, slots.value) }, { immediate: true })
const series = computed(() => {
  const d = data.value
  if (!d?.depot) return []
  const point = (p: Point) => [p.day, p.net_liquidation_value ?? p.value] as [string, string | null]
  return [{ name: props.name, data: d.depot.series.map(point) }, ...rows.value.map(a => ({ name: label(a), data: (a.series ?? []).map(point) }))]
})

function draw() {
  plot?.dispose()
  plot = undefined
  if (!chart.value || !series.value.length) return
  plot = echarts.init(chart.value)
  plot.setOption(chartBase())
  const styles = getComputedStyle(document.documentElement)
  const days = [...new Set(series.value.flatMap(s => s.data.map(p => p[0])))].sort()
  plot.setOption({
    animation: false,
    color: Array.from({ length: 6 }, (_, i) => styles.getPropertyValue(`--chart-${i + 1}`)),
    tooltip: { trigger: 'axis' },
    legend: { type: 'scroll', top: 0, textStyle: { color: styles.getPropertyValue('--color-text') } },
    grid: { left: 10, right: 15, bottom: 20, top: 50, containLabel: true },
    xAxis: { type: 'category', data: days, axisLabel: { hideOverlap: true, formatter: (v: string) => day(v) } },
    yAxis: { type: 'value', scale: true, axisLabel: { formatter: (v: number) => number(v, { maximumFractionDigits: 0 }) } },
    series: series.value.map(s => ({ name: s.name, type: 'line', showSymbol: days.length < 40, connectNulls: false, lineStyle: { width: 2 }, data: days.map(d => s.data.find(p => p[0] === d)?.[1] ?? null) })),
  })
}

async function load() {
  failed.value = false
  try { data.value = await apiGet<Comparison>(`/portfolios/${props.portfolioId}/alternatives`) } catch { failed.value = true }
  clearTimeout(timer)
  if (pending.value) timer = setTimeout(load, 1000)
}
async function start() {
  busy.value = true
  errorKey.value = ''
  const alternatives = chosen.value.map(request)
  try {
    await apiSend<{ shadows: { job: Job }[] }>('POST', `/portfolios/${props.portfolioId}/alternatives`, { alternatives })
  } catch (e) { errorKey.value = e instanceof ApiError ? e.message : 'unknown' }
  busy.value = false
  await load()
}
const errorText = computed(() => {
  const [key = '', arg = ''] = errorKey.value.split(/:(.*)/s)
  if (!errorKey.value) return ''
  return te(`alternatives.errors.${key.replace(/\./g, '_')}`) ? t(`alternatives.errors.${key.replace(/\./g, '_')}`, { id: arg }) : t('alternatives.errors.unknown')
})

watch([series, activeTheme], async () => { await nextTick(); draw() })
watch(() => [props.portfolioId, props.lastDay], load)
const resize = () => plot?.resize()
onMounted(() => { window.addEventListener('resize', resize); void load() })
onUnmounted(() => { window.removeEventListener('resize', resize); clearTimeout(timer); plot?.dispose() })
</script>

<template>
  <section
    class="card"
    data-testid="alternatives"
  >
    <h2>{{ $t('alternatives.title') }}</h2>
    <p v-if="failed">
      {{ $t('alternatives.unavailable') }}
    </p>
    <template v-else-if="data">
      <p v-if="!data.alternatives.length">
        {{ $t('alternatives.intro') }}
      </p>
      <p
        v-if="errorText"
        class="error"
        role="alert"
      >
        {{ errorText }}
      </p>
      <fieldset
        v-if="missing.length && slots"
        class="choices"
      >
        <legend>{{ $t('alternatives.choose', { n: slots }) }}</legend>
        <label
          v-for="key in missing"
          :key="key"
          class="choice"
        >
          <input
            v-model="chosen"
            type="checkbox"
            :value="key"
            :data-testid="`alternative-choice-${key.split(':')[0]}`"
            :disabled="!chosen.includes(key) && chosen.length >= slots"
          >
          {{ nameOf(key) }}
        </label>
      </fieldset>
      <button
        v-if="missing.length && slots"
        type="button"
        data-testid="alternatives-start"
        :disabled="busy || !chosen.length"
        @click="start"
      >
        {{ $t('alternatives.start') }}
      </button>
      <p v-if="pending">
        {{ $t('alternatives.pending') }}
      </p>
      <template v-if="data.depot && rows.length">
        <p>{{ $t('alternatives.asOf', { takeover: day(data.takeover), date: day(data.as_of ?? '') }) }}</p>
        <div
          class="table-wrap"
          tabindex="0"
        >
          <table class="alternatives-table">
            <caption class="sr-only">
              {{ $t('alternatives.title') }}
            </caption>
            <thead>
              <tr>
                <th scope="col">
                  {{ $t('alternatives.columns.name') }}
                </th>
                <th scope="col">
                  {{ $t('alternatives.columns.value') }}
                </th>
                <th scope="col">
                  {{ $t('alternatives.columns.net') }}
                </th>
                <th scope="col">
                  {{ $t('alternatives.columns.difference') }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">
                  {{ $t('alternatives.depotRow', { name }) }}
                </th>
                <td class="num">
                  {{ money(data.depot.value) }}
                </td>
                <td class="num">
                  {{ money(data.depot.net_liquidation_value) }}
                </td>
                <td class="num">
                  {{ signed(null) }}
                </td>
              </tr>
              <tr
                v-for="a in rows"
                :key="a.shadow_id"
                :data-testid="`alternative-${a.kind}`"
              >
                <th scope="row">
                  {{ label(a) }}
                  <small
                    v-if="isStrategy(a)"
                    class="muted sample"
                    data-testid="alternative-sample"
                  >{{ sample(a) }}</small>
                  <small
                    v-if="undecided(a)"
                    class="muted sample"
                    data-testid="alternative-undecided"
                  >{{ $t('alternatives.sample.undecided') }}</small>
                </th>
                <td class="num">
                  {{ money(a.value) }}
                </td>
                <td class="num">
                  {{ money(a.net_liquidation_value) }}
                </td>
                <td
                  class="num"
                  :class="a.verdict === 'better' ? 'ok' : a.verdict === 'worse' ? 'error' : ''"
                >
                  {{ signed(a.difference) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div
          ref="chart"
          class="chart"
          role="img"
          :aria-label="$t('alternatives.chart')"
        />
        <ul class="sentences">
          <li
            v-for="a in data.alternatives"
            :key="a.shadow_id"
            data-testid="alternative-sentence"
          >
            {{ sentence(a) }}
          </li>
        </ul>
      </template>
      <p class="muted">
        {{ $t('alternatives.note') }}
      </p>
    </template>
  </section>
</template>

<style scoped>
.chart { height: 18rem; width: 100%; margin-block: var(--space-4); }
.choices { border: 0; padding: 0; margin: 0 0 var(--space-3); }
.choice { display: block; }
.sample { display: block; font-weight: normal; }
.sentences { padding-left: var(--space-4); }
.num { text-align: right; font-variant-numeric: tabular-nums; }
.sr-only { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
</style>
