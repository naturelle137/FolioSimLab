<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiSend } from '@/api/client'
import DecimalField from '@/components/DecimalField.vue'
import { decimalInput } from '@/decimal'
import { useFormat } from '@/i18n/format'

/**
 * Vorabpauschale of a real depot (#404): what the broker will debit early next year per fund and
 * whether the cash covers it; after the year turn the debit is "erwartet" until the user records
 * the broker's amount or marks it "ausgefallen". All figures come from the API; `null` fields
 * belong to a fund that is not modelled.
 */
export interface VorabFund {
  instrument_id: string; name: string; reason: string | null; start_day: string | null; end_day: string | null
  value_start: string | null; value_end: string | null; basisertrag: string | null; gain: string | null
  distributions: string | null; vorabpauschale: string | null; teilfreistellung: string | null
  taxable: string | null; tax: string | null; prorated: boolean
}
export interface VorabItem {
  year: number; state: 'forecast' | 'expected' | 'recorded' | 'not_modelled'; funds: VorabFund[]
  basiszins: string | null; basiszins_letter: string | null; allowance: string | null
  vorabpauschale: string; tax_allowance: string | null; tax_no_allowance: string | null
  cash: string | null; cash_check: 'covered' | 'short' | 'unknown' | 'none'; missing: string | null
  covered_with_allowance: boolean; complete: boolean; upper_estimate: boolean; estimate_booked: boolean
  recorded_amount: string | null; recorded_day: string | null; recorded_paid_in: string | null
}
const props = defineProps<{ portfolioId: string; items: VorabItem[]; lastDay: string | null }>()
const emit = defineEmits<{ changed: [] }>()
const { t, te, locale } = useI18n()
const { number, percent, day: formatDay } = useFormat()
const money = (v: string | null) => number(v, { style: 'currency', currency: 'EUR' })
const date = (v: string | null) => v ? formatDay(v) : '–'

const amounts = ref<Record<number, string>>({})
const days = ref<Record<number, string>>({})
const errors = ref<Record<number, string>>({})
const failure = ref<Record<number, string>>({})
const busy = ref(false)
const RULE = { decimals: 2, zero: true, digits: 9 }
const firstDay = (item: VorabItem) => `${item.year + 1}-01-01`
const dayOf = (item: VorabItem) => days.value[item.year] ?? (props.lastDay && props.lastDay >= firstDay(item) ? props.lastDay : '')

function errorText(message: string): string {
  const [key = '', ...rest] = message.split(':')
  const k = `portfolio.real.errors.${key.replace(/^real\./, '').replace(/^sim\./, 'sim_')}`
  return te(k) ? t(k, { value: rest.join(':') }) : t('portfolio.real.errors.generic')
}
async function send(item: VorabItem, amount: string) {
  const day = dayOf(item)
  if (!day || day < firstDay(item) || (props.lastDay && day > props.lastDay)) {
    failure.value = { [item.year]: t('portfolio.vorab.dayRange', { from: date(firstDay(item)), to: date(props.lastDay) }) }
    return
  }
  busy.value = true
  failure.value = {}
  try {
    await apiSend('POST', `/portfolios/${props.portfolioId}/vorabpauschale/${item.year}`, { amount, day })
    emit('changed')
  } catch (e) {
    failure.value = { [item.year]: errorText(e instanceof ApiError ? e.message : '') }
  }
  busy.value = false
}
async function save(item: VorabItem) {
  const amount = decimalInput(amounts.value[item.year] ?? '', locale.value, RULE)
  errors.value = amount === null ? { [item.year]: 'portfolio.vorab.invalidAmount' } : {}
  if (amount !== null) await send(item, amount)
}
</script>

<template>
  <section
    v-for="item in items"
    :key="item.year"
    class="card vorab"
    :data-testid="`vorab-${item.year}`"
  >
    <h2>
      {{ $t('portfolio.vorab.title', { year: String(item.year) }) }}
      <span
        v-if="item.state !== 'recorded' && item.state !== 'not_modelled'"
        class="badge"
      >{{ $t('portfolio.vorab.estimate') }}</span>
      <span
        v-if="item.state === 'expected'"
        class="badge"
      >{{ $t('portfolio.vorab.expected') }}</span>
    </h2>
    <p
      v-if="item.state === 'not_modelled'"
      data-testid="vorab-not-modelled"
    >
      {{ $t('portfolio.vorab.notModelled') }}
    </p>
    <template v-else>
      <p class="hint">
        {{ $t(item.state === 'forecast' ? 'portfolio.vorab.introForecast' : 'portfolio.vorab.introBooked', { next: String(item.year + 1) }) }}
        <template v-if="item.basiszins !== null">
          {{ $t('portfolio.vorab.basiszins', { year: String(item.year), rate: percent(item.basiszins) }) }}
          <template v-if="item.basiszins_letter">
            {{ $t('portfolio.vorab.source', { date: date(item.basiszins_letter) }) }}
          </template>
        </template>
      </p>
      <p
        v-if="item.state === 'recorded'"
        class="result"
        data-testid="vorab-recorded"
      >
        {{ $t(Number(item.recorded_amount) === 0 ? 'portfolio.vorab.recordedNone' : 'portfolio.vorab.recorded', { amount: money(item.recorded_amount), date: date(item.recorded_day) }) }}
        <template v-if="item.recorded_paid_in">
          {{ $t('portfolio.vorab.paidIn', { amount: money(item.recorded_paid_in) }) }}
        </template>
      </p>
      <template v-else>
        <dl class="totals">
          <dt>{{ $t('portfolio.vorab.sumNone') }}</dt>
          <dd data-testid="vorab-tax-none">
            {{ money(item.tax_no_allowance) }}
          </dd>
          <dt>{{ $t('portfolio.vorab.sumAllowance', { next: String(item.year + 1), allowance: money(item.allowance) }) }}</dt>
          <dd data-testid="vorab-tax-allowance">
            {{ money(item.tax_allowance) }}
          </dd>
          <dt>{{ $t('portfolio.vorab.cash') }}</dt>
          <dd>{{ money(item.cash) }}</dd>
        </dl>
        <p
          v-if="item.cash_check !== 'none'"
          class="result"
          :class="item.cash_check"
          data-testid="vorab-cash-check"
        >
          <template v-if="item.cash_check === 'short'">
            {{ $t('portfolio.vorab.short', { missing: money(item.missing) }) }}
            <template v-if="item.covered_with_allowance">
              {{ $t('portfolio.vorab.shortCovered') }}
            </template>
          </template>
          <template v-else>
            {{ $t(`portfolio.vorab.${item.cash_check}`) }}
          </template>
        </p>
        <p
          v-if="!item.complete"
          class="hint"
        >
          {{ $t('portfolio.vorab.partial') }}
        </p>
      </template>
      <p
        v-if="item.upper_estimate && item.state !== 'recorded'"
        class="hint"
        data-testid="vorab-upper"
      >
        {{ $t('portfolio.vorab.upper') }}
      </p>
      <p
        v-if="item.estimate_booked"
        class="hint"
      >
        {{ $t('portfolio.vorab.estimateBooked') }}
      </p>
      <form
        v-if="item.state === 'expected'"
        class="record"
        novalidate
        data-testid="vorab-form"
        @submit.prevent="save(item)"
      >
        <p class="hint">
          {{ $t('portfolio.vorab.recordHint') }}
        </p>
        <DecimalField
          v-model="amounts[item.year]!"
          :label="$t('portfolio.vorab.amount')"
          :error="errors[item.year]"
          data-testid="vorab-amount"
          @input="delete errors[item.year]"
        />
        <label class="field">{{ $t('portfolio.vorab.day') }}<input
          type="date"
          :value="dayOf(item)"
          :min="firstDay(item)"
          :max="lastDay ?? undefined"
          data-testid="vorab-day"
          @input="days[item.year] = ($event.target as HTMLInputElement).value"
        ></label>
        <div class="buttons">
          <button
            class="primary"
            :disabled="busy"
            data-testid="vorab-save"
          >
            {{ $t('portfolio.vorab.save') }}
          </button>
          <button
            type="button"
            :disabled="busy"
            data-testid="vorab-none"
            @click="send(item, '0')"
          >
            {{ $t('portfolio.vorab.none') }}
          </button>
        </div>
      </form>
      <p
        v-if="failure[item.year]"
        class="error"
        role="alert"
        data-testid="vorab-error"
      >
        {{ failure[item.year] }}
      </p>
      <ul class="funds">
        <li
          v-for="f in item.funds"
          :key="f.instrument_id"
          :data-testid="`vorab-fund-${f.instrument_id}`"
        >
          <h3>{{ f.name }}</h3>
          <p v-if="f.reason">
            {{ $t('portfolio.vorab.fundNotModelled', { reason: $t(`portfolio.vorab.reason.${f.reason}`) }) }}
          </p>
          <dl v-else>
            <dt>{{ $t('portfolio.vorab.valueStart', { date: date(f.start_day) }) }}</dt>
            <dd>{{ money(f.value_start) }}</dd>
            <dt>{{ $t('portfolio.vorab.valueEnd', { date: date(f.end_day) }) }}</dt>
            <dd>{{ money(f.value_end) }}</dd>
            <dt>{{ $t('portfolio.vorab.basisertrag') }}</dt>
            <dd>{{ money(f.basisertrag) }}</dd>
            <dt>{{ $t('portfolio.vorab.cap') }}</dt>
            <dd>{{ money(f.gain) }}</dd>
            <template v-if="Number(f.distributions) > 0">
              <dt>{{ $t('portfolio.vorab.distributions') }}</dt>
              <dd>{{ money(f.distributions) }}</dd>
            </template>
            <dt>{{ $t('portfolio.vorab.amountFund') }}</dt>
            <dd>{{ money(f.vorabpauschale) }}</dd>
            <dt>{{ $t('portfolio.vorab.exemption', { share: percent(f.teilfreistellung ?? '0') }) }}</dt>
            <dd>{{ money(f.taxable) }}</dd>
            <dt>{{ $t('portfolio.vorab.fundTax') }}</dt>
            <dd>{{ money(f.tax) }}</dd>
          </dl>
          <p
            v-if="f.prorated"
            class="hint"
          >
            {{ $t('portfolio.vorab.prorated') }}
          </p>
        </li>
      </ul>
    </template>
  </section>
</template>

<style scoped>
.hint { color: var(--color-text-muted); }
.badge { border: 1px solid var(--color-warning); border-radius: var(--radius-lg); padding: 0 var(--space-2); font-size: 0.6em; margin-left: var(--space-2); white-space: nowrap; }
.result { font-weight: 600; border-left: 4px solid var(--color-border); padding-left: var(--space-3); }
.result.covered { border-left-color: var(--color-positive); }
.result.short { border-left-color: var(--color-warning); }
dl { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: var(--space-1) var(--space-3); margin: 0 0 var(--space-3); }
dt { color: var(--color-text-muted); }
dd { margin: 0; text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.totals { max-width: 40rem; }
.funds { list-style: none; padding: 0; margin: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 20rem), 1fr)); gap: var(--space-3); }
.funds li { border: 1px solid var(--color-border); border-radius: var(--radius-lg); padding: var(--space-3); min-width: 0; }
.funds h3 { margin: 0 0 var(--space-2); overflow-wrap: anywhere; }
.record { display: block; margin: var(--space-3) 0; max-width: 24rem; }
.record .field { display: block; margin-bottom: var(--space-3); }
.record .field input { display: block; max-width: 100%; }
.buttons { display: flex; flex-wrap: wrap; gap: var(--space-2); }
</style>
