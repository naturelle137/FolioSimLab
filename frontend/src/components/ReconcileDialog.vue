<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiSend } from '@/api/client'
import { useFormat } from '@/i18n/format'

/**
 * "Depotauszug abgleichen" (#380): the broker's depot statement (generic CSV or ING Depotübersicht)
 * is compared with the real depot per position; the chosen differences are booked as real position
 * corrections. The file is read in the browser and sent to the local server only; nothing goes to
 * a broker.
 */
interface Diff {
  isin: string; instrument_id: string | null; name: string | null; status: string; bookable: boolean
  app_quantity: string; broker_quantity: string; app_cost: string; broker_cost: string
  app_avg_cost: string | null; broker_avg_cost: string | null; quantity_delta: string; cost_delta: string
}
interface Result {
  format: string; format_version: number; as_of: string; matching: number
  differences: Diff[]; matches: Diff[]; booked: number[]
}
const props = defineProps<{ portfolioId: string; startDate: string; lastDay: string | null }>()
const emit = defineEmits<{ booked: []; close: [] }>()
const { t, te } = useI18n()
const { number, day: formatDay } = useFormat()

const content = ref('')
const fileName = ref('')
const asOf = ref('')
const result = ref<Result | null>(null)
const chosen = ref<Set<string>>(new Set())
const busy = ref(false)
const failure = ref('')
const done = ref(false)

const money = (v: string) => number(v, { style: 'currency', currency: 'EUR' })
const qty = (v: string) => number(v, { maximumFractionDigits: 6 })
const signed = (v: string) => (Number(v) > 0 ? '+' : '') + qty(v)
const label = (d: Diff) => d.name ?? d.isin
const dayError = computed(() => (asOf.value && (asOf.value < props.startDate || (props.lastDay && asOf.value > props.lastDay)) ? 'portfolio.reconcile.dayRange' : null))
const diffText = (d: Diff) => t(`portfolio.reconcile.status.${d.status}`, {
  name: label(d), app: qty(d.app_quantity), broker: qty(d.broker_quantity), delta: signed(d.quantity_delta),
  appCost: money(d.app_cost), brokerCost: money(d.broker_cost), costDelta: money(d.cost_delta),
})

/** UTF-8, else Windows-1252 (a German Excel or broker export). */
function decode(bytes: ArrayBuffer): string {
  try { return new TextDecoder('utf-8', { fatal: true }).decode(bytes) } catch { return new TextDecoder('windows-1252').decode(bytes) }
}
async function pick(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  content.value = decode(await file.arrayBuffer())
  fileName.value = file.name
  result.value = null
  failure.value = ''
  done.value = false
}
function errorText(message: string): string {
  const [key = '', ...rest] = message.split(':')
  if (key === 'reconcile.import_invalid') {
    const [line = '', code = ''] = rest
    const reason = te(`portfolio.reconcile.reasons.${code}`) ? t(`portfolio.reconcile.reasons.${code}`) : code
    return t('portfolio.reconcile.errors.import_invalid', { line, reason })
  }
  const k = `portfolio.reconcile.errors.${key.replace(/^reconcile\./, '')}`
  if (te(k)) return t(k, { value: rest.join(':') })
  const real = `portfolio.real.errors.${key.replace(/^real\./, '').replace(/^sim\./, 'sim_')}`
  return te(real) ? t(real, { value: rest.join(':') }) : t('portfolio.reconcile.errors.generic')
}
const body = (extra: Record<string, unknown> = {}) => ({ csv: content.value, ...(asOf.value ? { as_of: asOf.value } : {}), ...extra })
async function compare() {
  if (!content.value || dayError.value) return
  busy.value = true
  failure.value = ''
  done.value = false
  try {
    result.value = await apiSend<Result>('POST', `/portfolios/${props.portfolioId}/reconcile`, body())
    chosen.value = new Set(result.value.differences.filter(d => d.bookable).map(d => d.isin))
  } catch (e) {
    result.value = null
    failure.value = errorText(e instanceof ApiError ? e.message : '')
  }
  busy.value = false
}
function toggle(isin: string, on: boolean) {
  const next = new Set(chosen.value)
  if (on) next.add(isin); else next.delete(isin)
  chosen.value = next
}
async function book() {
  if (!chosen.value.size) return
  busy.value = true
  failure.value = ''
  try {
    result.value = await apiSend<Result>('POST', `/portfolios/${props.portfolioId}/reconcile/book`, body({ isins: [...chosen.value] }))
    chosen.value = new Set()
    done.value = true
    emit('booked')
  } catch (e) {
    failure.value = errorText(e instanceof ApiError ? e.message : '')
  }
  busy.value = false
}
</script>

<template>
  <form
    class="panel reconcile"
    data-testid="reconcile-dialog"
    novalidate
    @submit.prevent="compare"
    @keydown.esc="emit('close')"
  >
    <h3>{{ $t('portfolio.reconcile.title') }}</h3>
    <p class="hint">
      {{ $t('portfolio.reconcile.hint') }}
    </p>
    <label class="field">{{ $t('portfolio.reconcile.file') }}<input
      type="file"
      accept=".csv,.txt,text/csv,text/plain"
      data-testid="reconcile-file"
      @change="pick"
    ></label>
    <label class="field">{{ $t('portfolio.reconcile.asOf') }}<input
      v-model="asOf"
      type="date"
      :min="startDate"
      :max="lastDay ?? undefined"
      data-testid="reconcile-as-of"
      :aria-invalid="!!dayError"
    ><span
      v-if="dayError"
      class="error"
      role="alert"
    >{{ $t(dayError) }}</span><span class="hint">{{ $t('portfolio.reconcile.asOfHint') }}</span></label>
    <button
      class="primary"
      :disabled="busy || !content || !!dayError"
      data-testid="reconcile-compare"
    >
      {{ $t('portfolio.reconcile.compare') }}
    </button>
    <button
      type="button"
      @click="emit('close')"
    >
      {{ $t('portfolio.real.close') }}
    </button>
    <p
      v-if="failure"
      class="error"
      role="alert"
      data-testid="reconcile-error"
    >
      {{ failure }}
    </p>
    <section
      v-if="result"
      class="result"
      data-testid="reconcile-result"
      aria-live="polite"
    >
      <p data-testid="reconcile-summary">
        {{ $t('portfolio.reconcile.summary', { format: $t(`portfolio.reconcile.formats.${result.format}`), date: formatDay(result.as_of), n: result.differences.length, m: result.matching }) }}
      </p>
      <p
        v-if="done"
        role="status"
        data-testid="reconcile-done"
      >
        {{ $t('portfolio.reconcile.done') }}
      </p>
      <p
        v-else-if="!result.differences.length"
        role="status"
        data-testid="reconcile-clean"
      >
        {{ $t('portfolio.reconcile.clean') }}
      </p>
      <ul
        v-if="result.differences.length"
        class="diffs"
      >
        <li
          v-for="d in result.differences"
          :key="d.isin"
          data-testid="reconcile-diff"
          :data-status="d.status"
        >
          <label>
            <input
              type="checkbox"
              :checked="chosen.has(d.isin)"
              :disabled="!d.bookable"
              :data-testid="`reconcile-pick-${d.isin}`"
              @change="toggle(d.isin, ($event.target as HTMLInputElement).checked)"
            >
            <span>
              <strong>{{ label(d) }}</strong> <span class="isin">{{ d.isin }}</span><br>
              {{ diffText(d) }}
            </span>
          </label>
        </li>
      </ul>
      <p
        v-if="result.differences.length"
        class="hint"
      >
        {{ $t('portfolio.reconcile.bookHint') }}
      </p>
      <button
        v-if="result.differences.length"
        type="button"
        class="primary"
        :disabled="busy || !chosen.size"
        data-testid="reconcile-book"
        @click="book"
      >
        {{ $t('portfolio.reconcile.book', { n: chosen.size }, chosen.size) }}
      </button>
      <details
        v-if="result.matches.length"
        data-testid="reconcile-matches"
      >
        <summary>{{ $t('portfolio.reconcile.matches', { n: result.matches.length }, result.matches.length) }}</summary>
        <ul>
          <li
            v-for="d in result.matches"
            :key="d.isin"
          >
            {{ $t('portfolio.reconcile.matchLine', { name: label(d), isin: d.isin, qty: qty(d.app_quantity), cost: money(d.app_cost) }) }}
          </li>
        </ul>
      </details>
    </section>
  </form>
</template>

<style scoped>
.reconcile { display: block; margin: var(--space-3) 0; padding: var(--space-3); border: 1px solid var(--color-border); border-radius: var(--radius-lg); max-width: 100%; }
.reconcile .field { display: block; margin-bottom: var(--space-3); max-width: 100%; }
.reconcile .field input { display: block; max-width: 100%; min-width: 0; box-sizing: border-box; }
.reconcile input[type='file'] { width: 100%; }
.hint { color: var(--color-text-muted); }
.diffs { list-style: none; padding: 0; margin: var(--space-3) 0; }
.diffs li { padding: var(--space-2) 0; border-top: 1px solid var(--color-border); overflow-wrap: anywhere; }
.diffs label { display: flex; gap: var(--space-2); align-items: flex-start; }
.isin { color: var(--color-text-muted); font-size: 0.9em; }
.result { margin-top: var(--space-3); }
</style>
