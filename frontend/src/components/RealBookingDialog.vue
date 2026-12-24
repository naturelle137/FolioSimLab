<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiSend } from '@/api/client'
import DecimalField from '@/components/DecimalField.vue'
import { decimalInput, shownDecimal, type DecimalRule } from '@/decimal'
import { useFormat } from '@/i18n/format'
import type { BookRequest } from '@/proposalOrders'
import { instrumentLabel, type Instrument } from '@/instruments'
import type { ExpectedDividend } from '@/openItems'

/**
 * "Echte Buchung erfassen" (#360): what the broker actually did on a real depot. The numbers are
 * taken from the broker's statements; nothing is sent anywhere and no order is placed. A tax left
 * blank stays the engine's estimate, an entered one (also 0) replaces it.
 */
const props = defineProps<{ portfolioId: string; instruments: Instrument[]; startDate: string; lastDay: string | null; request?: BookRequest | null; dividend?: ExpectedDividend | null }>()
const emit = defineEmits<{ booked: []; close: [] }>()
const { t, te, locale } = useI18n()
const { number, day: dayText } = useFormat()

const KINDS = ['buy', 'sell', 'savings_plan', 'dividend', 'fee', 'deposit', 'withdrawal'] as const
type Kind = (typeof KINDS)[number]
const TRADES: Kind[] = ['buy', 'sell', 'savings_plan']
const kind = ref<Kind>('buy')
const day = ref(props.lastDay ?? '')
const instrument = ref('')
const text = ref<Record<string, string>>({ quantity: '', price: '', fee: '', amount: '', gross: '', withholding: '', kapest: '', soli: '', kist: '' })
const showErrors = ref(false)
const busy = ref(false)
const failure = ref('')
const done = ref<{ replaced: number } | null>(null)

const RULES: Record<string, DecimalRule & { optional?: boolean }> = {
  quantity: { decimals: 6, zero: false, digits: 9 },
  price: { decimals: 6, zero: false, digits: 9 },
  fee: { decimals: 2, optional: true, digits: 9 },
  amount: { decimals: 2, zero: false, digits: 9 },
  gross: { decimals: 2, zero: false, digits: 9 },
  withholding: { decimals: 2, optional: true, digits: 9 },
  kapest: { decimals: 2, optional: true, digits: 9 },
  soli: { decimals: 2, optional: true, digits: 9 },
  kist: { decimals: 2, optional: true, digits: 9 },
}
// The fields of each kind; the others are not shown and not sent.
const FIELDS: Record<Kind, string[]> = {
  buy: ['quantity', 'price', 'fee'],
  savings_plan: ['quantity', 'price', 'fee'],
  sell: ['quantity', 'price', 'fee', 'kapest', 'soli', 'kist'],
  dividend: ['gross', 'withholding', 'kapest', 'soli', 'kist'],
  fee: ['amount'],
  deposit: ['amount'],
  withdrawal: ['amount'],
}
const shown = computed(() => FIELDS[kind.value])
const hasInstrument = computed(() => TRADES.includes(kind.value) || kind.value === 'dividend')
const hasTax = computed(() => kind.value === 'sell' || kind.value === 'dividend')
const parse = (name: string): string | null => {
  const raw = text.value[name]!
  const rule = RULES[name]!
  if (rule.optional && raw.trim() === '') return null
  return decimalInput(raw, locale.value, rule)
}
const invalid = (name: string): string | null =>
  showErrors.value && shown.value.includes(name) && !(RULES[name]!.optional && text.value[name]!.trim() === '') && parse(name) === null ? 'portfolio.real.invalidNumber' : null
const dayError = computed(() => {
  if (!showErrors.value) return null
  if (!day.value) return 'portfolio.real.dayMissing'
  if (day.value < props.startDate || (props.lastDay && day.value > props.lastDay)) return 'portfolio.real.dayRange'
  return null
})
const instrumentError = computed(() => (showErrors.value && hasInstrument.value && !instrument.value ? 'portfolio.real.instrumentMissing' : null))
const labelOf = (name: string) => t(`portfolio.real.field.${name === 'amount' && kind.value === 'fee' ? 'feeAmount' : name}`)
const unit = (name: string) => (name === 'quantity' ? '' : ` (${t(name === 'price' ? 'portfolio.real.perUnit' : 'portfolio.real.eur')})`)

watch(kind, () => { showErrors.value = false; failure.value = ''; done.value = null })

// Opened from an accepted proposal (#393): the proposed order, one after the other. Date = today
// (not after the last calculated day), price = the last close the proposal showed; the user edits.
const step = ref(0)
const order = computed(() => props.request?.orders[step.value] ?? null)
const todayIso = () => {
  const n = new Date()
  return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}-${String(n.getDate()).padStart(2, '0')}`
}
function fill() {
  const o = order.value
  if (!o) return
  kind.value = o.kind
  const today = todayIso()
  day.value = props.lastDay && today > props.lastDay ? props.lastDay : today
  instrument.value = o.instrumentId
  for (const k of Object.keys(text.value)) text.value[k] = ''
  text.value.quantity = shownDecimal(o.quantity, locale.value)
  text.value.price = shownDecimal(o.price, locale.value)
  text.value.fee = Number(o.fee) > 0 ? shownDecimal(o.fee, locale.value) : ''
  showErrors.value = false; failure.value = ''; done.value = null
}
watch(() => props.request, () => { step.value = 0; fill() }, { immediate: true })
// "Gutschrift bestätigen" (#401): the expected dividend pre-filled; the user puts in what the
// broker's statement says. Day = the ex-date, gross and taxes = the estimate.
watch(() => props.dividend, d => {
  if (!d) return
  kind.value = 'dividend'
  day.value = d.due
  instrument.value = d.instrument_id
  text.value.gross = shownDecimal(d.gross, locale.value)
  // A tax of zero stays blank: entered, it would book the estimate as the broker's figure.
  for (const k of ['withholding', 'kapest', 'soli', 'kist'] as const) text.value[k] = Number(d[k]) ? shownDecimal(d[k], locale.value) : ''
}, { immediate: true })
/** Gross less every tax as entered: what arrives on the account. */
const netCredit = computed(() => {
  const value = (name: string) => (text.value[name]!.trim() === '' ? 0 : Number(parse(name) ?? NaN))
  const net = value('gross') - value('withholding') - value('kapest') - value('soli') - value('kist')
  return Number.isFinite(net) ? number(net.toFixed(2), { style: 'currency', currency: 'EUR' }) : '–'
})
const proposalNote = computed(() => {
  const o = order.value
  if (!o || !props.request) return ''
  return t('portfolio.real.fromProposal', {
    n: step.value + 1, total: props.request.orders.length, kind: t(`portfolio.real.kinds.${o.kind}`),
    quantity: number(o.quantity, { maximumFractionDigits: 12 }), name: o.name,
    price: number(o.price, { style: 'currency', currency: 'EUR' }), day: dayText(o.priceDate),
  })
})

function body(): Record<string, unknown> | null {
  showErrors.value = true
  if (dayError.value || instrumentError.value) return null
  const out: Record<string, unknown> = { kind: kind.value, day: day.value }
  if (props.request) out.proposal_id = props.request.proposalId
  if (props.dividend) out.expectation_key = props.dividend.key
  if (hasInstrument.value) out.instrument_id = instrument.value
  for (const name of shown.value) {
    const v = parse(name)
    if (v === null && !(RULES[name]!.optional && text.value[name]!.trim() === '')) return null
    if (v !== null) out[name] = v
  }
  return out
}
function errorText(message: string): string {
  const [key = '', ...rest] = message.split(':')
  const k = `portfolio.real.errors.${key.replace(/^real\./, '').replace(/^sim\./, 'sim_')}`
  return te(k) ? t(k, { value: rest.join(':') }) : t('portfolio.real.errors.generic')
}
async function submit() {
  const payload = body()
  if (!payload) return
  busy.value = true
  failure.value = ''
  done.value = null
  try {
    const r = await apiSend<{ sequences: number[]; reversed: number[] }>('POST', `/portfolios/${props.portfolioId}/real-bookings`, payload)
    const replaced = r.reversed.length
    for (const k of Object.keys(text.value)) text.value[k] = ''
    showErrors.value = false
    if (props.request && step.value + 1 < props.request.orders.length) { step.value++; fill(); await nextTick() } // the kind watcher resets the message
    done.value = { replaced }
    emit('booked')
  } catch (e) {
    failure.value = errorText(e instanceof ApiError ? e.message : '')
  }
  busy.value = false
}
</script>

<template>
  <form
    class="panel real-booking"
    data-testid="real-booking-form"
    novalidate
    @submit.prevent="submit"
    @keydown.esc="emit('close')"
  >
    <h3>{{ dividend ? $t('portfolio.openItems.creditTitle', { name: dividend.name }) : $t('portfolio.real.title') }}</h3>
    <p class="hint">
      {{ dividend ? $t('portfolio.openItems.creditHint') : $t('portfolio.real.hint') }}
    </p>
    <p
      v-if="proposalNote"
      class="hint"
      data-testid="real-from-proposal"
    >
      {{ proposalNote }}
    </p>
    <label
      v-if="!dividend"
      class="field"
    >{{ $t('portfolio.real.kind') }}<select
      v-model="kind"
      data-testid="real-kind"
    ><option
      v-for="k in KINDS"
      :key="k"
      :value="k"
    >{{ $t(`portfolio.real.kinds.${k}`) }}</option></select></label>
    <label class="field">{{ $t('portfolio.real.day') }}<input
      v-model="day"
      type="date"
      :min="startDate"
      :max="lastDay ?? undefined"
      data-testid="real-day"
      :aria-invalid="!!dayError"
    ><span
      v-if="dayError"
      class="error"
      role="alert"
    >{{ $t(dayError) }}</span></label>
    <label
      v-if="hasInstrument && !dividend"
      class="field"
    >{{ $t('portfolio.real.instrument') }}<select
      v-model="instrument"
      data-testid="real-instrument"
      :aria-invalid="!!instrumentError"
    ><option
      value=""
      disabled
    >{{ $t('wizard.choose') }}</option><option
      v-for="i in instruments"
      :key="i.instrument_id"
      :value="i.instrument_id"
    >{{ instrumentLabel(i) }}</option></select><span
      v-if="instrumentError"
      class="error"
      role="alert"
    >{{ $t(instrumentError) }}</span></label>
    <template
      v-for="name in shown.filter((n) => !['kapest', 'soli', 'kist'].includes(n))"
      :key="name"
    >
      <DecimalField
        v-model="text[name]!"
        :label="labelOf(name) + unit(name)"
        :error="invalid(name)"
        :data-testid="`real-${name}`"
      />
    </template>
    <fieldset
      v-if="hasTax"
      class="tax"
    >
      <legend>{{ $t('portfolio.real.taxLegend') }}</legend>
      <p class="hint">
        {{ $t('portfolio.real.taxHint') }}
      </p>
      <DecimalField
        v-for="name in ['kapest', 'soli', 'kist']"
        :key="name"
        v-model="text[name]!"
        :label="labelOf(name) + unit(name)"
        :error="invalid(name)"
        :data-testid="`real-${name}`"
      />
    </fieldset>
    <p
      v-if="dividend"
      data-testid="real-net"
    >
      {{ $t('portfolio.openItems.netCredit', { amount: netCredit }) }}
    </p>
    <p
      v-if="failure"
      class="error"
      role="alert"
      data-testid="real-error"
    >
      {{ failure }}
    </p>
    <p
      v-if="done"
      role="status"
      data-testid="real-done"
    >
      {{ $t('portfolio.real.done', { n: done.replaced }) }}
    </p>
    <button
      class="primary"
      :disabled="busy"
      data-testid="real-submit"
    >
      {{ $t('portfolio.real.save') }}
    </button>
    <button
      type="button"
      @click="emit('close')"
    >
      {{ $t('portfolio.real.close') }}
    </button>
  </form>
</template>

<style scoped>
.real-booking { display: block; margin: var(--space-3) 0; padding: var(--space-3); border: 1px solid var(--color-border); border-radius: var(--radius-lg); max-width: 100%; }
.real-booking .field { display: block; margin-bottom: var(--space-3); max-width: 100%; }
.real-booking .field input, .real-booking .field select { display: block; max-width: 100%; }
.tax { border: 1px solid var(--color-border); border-radius: var(--radius-lg); margin: 0 0 var(--space-3); padding: var(--space-3); min-width: 0; }
.hint { color: var(--color-text-muted); }
</style>
