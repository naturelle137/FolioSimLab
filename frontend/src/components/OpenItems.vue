<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiSend } from '@/api/client'
import DecimalField from '@/components/DecimalField.vue'
import RealBookingDialog from '@/components/RealBookingDialog.vue'
import { decimalInput, type DecimalRule } from '@/decimal'
import { useFormat } from '@/i18n/format'
import type { Instrument } from '@/instruments'
import { openItemsText, type Expected, type ExpectedDividend } from '@/openItems'
import type { VorabItem } from '@/components/VorabpauschaleCard.vue'

/**
 * What a real depot still waits for: savings-plan instalments (#381) and dividends (#401) are
 * "erwartet" until confirmed with what the broker did, or marked "ausgefallen"; nothing is booked
 * before and holdings do not change. One line counts them; it opens the list, where all or the
 * selected ones are confirmed at their expected values (marked "bestätigt ohne Abrechnung") or
 * failed in one step. The depot can also book its plans at the simulated close
 * ("automatisch bestätigen"); dividends are never booked on their own.
 */
const props = defineProps<{ vorab?: VorabItem[]; portfolioId: string; items: Expected[]; dividends: ExpectedDividend[]; instruments: Instrument[]; auto: boolean; startDate: string; lastDay: string | null; startOpen?: boolean }>()
const emit = defineEmits<{ changed: []; record: [year: number] }>()
const { t, te, locale } = useI18n()
const { number, day: formatDay } = useFormat()

const expanded = ref(props.startOpen ?? false)
const unselected = ref(new Set<string>())
const notDone = ref<string[]>([])
const creditKey = ref<string | null>(null)
const credit = computed(() => props.dividends.find(d => d.key === creditKey.value) ?? null)
// Debits of a booked Vorabpauschale (#404): one by one only, the amount is the broker's.
const debits = computed(() => (props.vorab ?? []).filter(v => v.state === 'expected' && !v.estimate_booked))
const count = computed(() => props.items.length + props.dividends.length + debits.value.length)
const summary = computed(() => openItemsText(t, props.items.length, props.dividends.length, debits.value.length))
const id = (kind: 'savings' | 'dividend', key: string) => `${kind}:${key}`
const allIds = computed(() => [...props.items.map(i => id('savings', i.key)), ...props.dividends.map(d => id('dividend', d.key))])
const selected = computed(() => allIds.value.filter(k => !unselected.value.has(k)))
const allSelected = computed(() => selected.value.length === allIds.value.length)
function toggle(key: string) {
  const next = new Set(unselected.value)
  if (!next.delete(key)) next.add(key)
  unselected.value = next
}
function toggleAll() {
  unselected.value = new Set(allSelected.value ? allIds.value : [])
}

const open = ref<string | null>(null)
const day = ref('')
const text = ref({ price: '', quantity: '', fee: '' })
const showErrors = ref(false)
const failure = ref('')
const busy = ref(false)
const RULES: Record<string, DecimalRule & { optional?: boolean }> = {
  price: { decimals: 6, zero: false, digits: 9 },
  quantity: { decimals: 6, zero: false, digits: 9 },
  fee: { decimals: 2, optional: true, digits: 9 },
}
const current = computed(() => props.items.find(i => i.key === open.value) ?? null)
const parse = (name: 'price' | 'quantity' | 'fee') => {
  const raw = text.value[name]
  if (RULES[name]!.optional && raw.trim() === '') return '0'
  return decimalInput(raw, locale.value, RULES[name]!)
}
const invalid = (name: 'price' | 'quantity' | 'fee') => (showErrors.value && parse(name) === null ? 'portfolio.savingsExpected.invalidNumber' : null)
const dayError = computed(() => {
  if (!showErrors.value) return null
  if (!day.value) return 'portfolio.real.dayMissing'
  if (day.value < props.startDate || (props.lastDay && day.value > props.lastDay)) return 'portfolio.real.dayRange'
  return null
})
const money = (v: string) => number(v, { style: 'currency', currency: 'EUR' })

function start(item: Expected) {
  creditKey.value = null
  open.value = item.key
  day.value = item.due
  text.value = { price: '', quantity: '', fee: '' }
  showErrors.value = false
  failure.value = ''
}
function errorText(message: string): string {
  const [key = '', ...rest] = message.split(':')
  const k = `portfolio.real.errors.${key.replace(/^real\./, '').replace(/^sim\./, 'sim_')}`
  const direct = `portfolio.savingsExpected.errors.${key.replace(/^real\./, '')}`
  if (te(direct)) return t(direct)
  return te(k) ? t(k, { value: rest.join(':') }) : t('portfolio.real.errors.generic')
}
async function confirm() {
  showErrors.value = true
  const price = parse('price')
  const quantity = parse('quantity')
  const fee = parse('fee')
  if (price === null || quantity === null || fee === null || dayError.value || !current.value) return
  busy.value = true
  failure.value = ''
  try {
    await apiSend('POST', `/portfolios/${props.portfolioId}/savings-expectations/confirm?key=${encodeURIComponent(current.value.key)}`, { price, quantity, fee, day: day.value })
    open.value = null
    emit('changed')
  } catch (e) {
    failure.value = errorText(e instanceof ApiError ? e.message : '')
  }
  busy.value = false
}
async function fail(item: Expected) {
  busy.value = true
  failure.value = ''
  try {
    await apiSend('POST', `/portfolios/${props.portfolioId}/savings-expectations/fail?key=${encodeURIComponent(item.key)}`)
    if (open.value === item.key) open.value = null
    emit('changed')
  } catch (e) {
    failure.value = errorText(e instanceof ApiError ? e.message : '')
  }
  busy.value = false
}
function confirmCredit(item: ExpectedDividend) {
  open.value = null
  failure.value = ''
  creditKey.value = item.key
}
async function failDividend(item: ExpectedDividend) {
  busy.value = true
  failure.value = ''
  try {
    await apiSend('POST', `/portfolios/${props.portfolioId}/dividend-expectations/fail?key=${encodeURIComponent(item.key)}`)
    if (creditKey.value === item.key) creditKey.value = null
    emit('changed')
  } catch (e) {
    failure.value = errorText(e instanceof ApiError ? e.message : '')
  }
  busy.value = false
}
async function failDebit(item: VorabItem) {
  busy.value = true
  failure.value = ''
  try {
    await apiSend('POST', `/portfolios/${props.portfolioId}/vorabpauschale/${item.year}`, { amount: '0', day: props.lastDay })
    emit('changed')
  } catch (e) {
    failure.value = errorText(e instanceof ApiError ? e.message : '')
  }
  busy.value = false
}
function itemName(kind: string, key: string): string {
  if (kind === 'savings') {
    const item = props.items.find(i => i.key === key)
    return item ? `${formatDay(item.due)} ${item.name}` : key
  }
  const item = props.dividends.find(i => i.key === key)
  return item ? `${formatDay(item.due)} ${item.name}` : key
}
async function resolveSelected(action: 'confirm' | 'fail') {
  const keys = (kind: string) => selected.value.filter(k => k.startsWith(`${kind}:`)).map(k => k.slice(kind.length + 1))
  busy.value = true
  failure.value = ''
  notDone.value = []
  try {
    const r = await apiSend<{ done: number; failed: { kind: string; key: string; error: string }[] }>(
      'POST', `/portfolios/${props.portfolioId}/open-items`, { action, savings: keys('savings'), dividends: keys('dividend') })
    notDone.value = r.failed.map(f => `${itemName(f.kind, f.key)}: ${errorText(f.error)}`)
    open.value = null
    creditKey.value = null
    unselected.value = new Set()
    emit('changed')
  } catch (e) {
    failure.value = errorText(e instanceof ApiError ? e.message : '')
  }
  busy.value = false
}
async function setAuto(event: Event) {
  const checked = (event.target as HTMLInputElement).checked
  try {
    await apiSend('PATCH', `/portfolios/${props.portfolioId}`, { auto_confirm_savings: checked })
  } catch {
    failure.value = t('portfolio.real.errors.generic')
  }
  emit('changed')
}
</script>

<template>
  <section
    class="card savings-expected"
    data-testid="savings-expected"
  >
    <h2>{{ $t('portfolio.openItems.title') }}</h2>
    <p
      v-if="!count"
      class="hint"
      data-testid="savings-expected-none"
    >
      {{ $t('portfolio.openItems.none') }}
    </p>
    <button
      v-else
      type="button"
      class="summary"
      data-testid="open-items-summary"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      {{ summary }}
    </button>
    <label class="auto">
      <input
        type="checkbox"
        :checked="auto"
        data-testid="savings-auto"
        @change="setAuto"
      >
      {{ $t('portfolio.savingsExpected.auto') }}
    </label>
    <p
      v-if="auto"
      class="hint"
    >
      {{ $t('portfolio.savingsExpected.autoHint') }}
    </p>
    <ul
      v-if="expanded && debits.length"
      class="plain"
    >
      <li
        v-for="item in debits"
        :key="item.year"
        data-testid="vorab-expected-row"
      >
        <span class="row"><span class="badge">{{ $t('portfolio.savingsExpected.badge') }}</span> {{ $t(item.complete ? 'portfolio.openItems.vorabRow' : 'portfolio.openItems.vorabRowIncomplete', { year: String(item.year), next: String(item.year + 1), amount: money(item.tax_no_allowance ?? '0') }) }}</span>
        <button
          type="button"
          data-testid="vorab-record"
          @click="emit('record', item.year)"
        >
          {{ $t('portfolio.openItems.vorabRecord') }}
        </button>
        <button
          type="button"
          data-testid="vorab-fail"
          :disabled="busy"
          @click="failDebit(item)"
        >
          {{ $t('portfolio.savingsExpected.fail') }}
        </button>
      </li>
    </ul>
    <template v-if="expanded && (items.length || dividends.length)">
      <p class="hint">
        {{ $t('portfolio.openItems.hint') }}
      </p>
      <div class="bulk">
        <label><input
          type="checkbox"
          :checked="allSelected"
          data-testid="open-items-all"
          @change="toggleAll"
        > {{ $t('portfolio.openItems.all') }}</label>
        <button
          type="button"
          class="primary"
          data-testid="open-items-confirm"
          :disabled="busy || !selected.length"
          @click="resolveSelected('confirm')"
        >
          {{ $t('portfolio.openItems.confirmSelected', { n: selected.length }) }}
        </button>
        <button
          type="button"
          data-testid="open-items-fail"
          :disabled="busy || !selected.length"
          @click="resolveSelected('fail')"
        >
          {{ $t('portfolio.openItems.failSelected', { n: selected.length }) }}
        </button>
      </div>
      <p
        v-if="busy"
        class="hint"
        role="status"
        data-testid="open-items-busy"
      >
        {{ $t('portfolio.openItems.busy') }}
      </p>
      <ul class="plain">
        <li
          v-for="item in items"
          :key="item.key"
          data-testid="savings-expected-row"
        >
          <label class="row"><input
            type="checkbox"
            :checked="!unselected.has(id('savings', item.key))"
            @change="toggle(id('savings', item.key))"
          > <span class="badge">{{ $t('portfolio.savingsExpected.badge') }}</span> {{ $t('portfolio.savingsExpected.row', { date: formatDay(item.due), name: item.name, amount: money(item.amount) }) }}</label>
          <button
            type="button"
            data-testid="savings-confirm"
            :disabled="busy"
            @click="start(item)"
          >
            {{ $t('portfolio.savingsExpected.confirm') }}
          </button>
          <button
            type="button"
            data-testid="savings-fail"
            :disabled="busy"
            @click="fail(item)"
          >
            {{ $t('portfolio.savingsExpected.fail') }}
          </button>
        </li>
        <li
          v-for="item in dividends"
          :key="item.key"
          data-testid="dividend-expected-row"
        >
          <label class="row"><input
            type="checkbox"
            :checked="!unselected.has(id('dividend', item.key))"
            @change="toggle(id('dividend', item.key))"
          > <span class="badge">{{ $t('portfolio.savingsExpected.badge') }}</span> {{ $t('portfolio.openItems.dividendRow', { date: formatDay(item.due), name: item.name, gross: money(item.gross), withholding: money(item.withholding), net: money(item.net) }) }}</label>
          <button
            type="button"
            data-testid="dividend-confirm"
            :disabled="busy"
            @click="confirmCredit(item)"
          >
            {{ $t('portfolio.openItems.confirmCredit') }}
          </button>
          <button
            type="button"
            data-testid="dividend-fail"
            :disabled="busy"
            @click="failDividend(item)"
          >
            {{ $t('portfolio.savingsExpected.fail') }}
          </button>
        </li>
      </ul>
    </template>
    <RealBookingDialog
      v-if="credit"
      :key="credit.key"
      :portfolio-id="portfolioId"
      :instruments="instruments"
      :start-date="startDate"
      :last-day="lastDay"
      :dividend="credit"
      @booked="creditKey = null; emit('changed')"
      @close="creditKey = null"
    />
    <ul
      v-if="notDone.length"
      class="error"
      role="alert"
      data-testid="open-items-not-done"
    >
      <li
        v-for="line in notDone"
        :key="line"
      >
        {{ line }}
      </li>
    </ul>
    <form
      v-if="current"
      class="panel confirm-form"
      data-testid="savings-form"
      novalidate
      @submit.prevent="confirm"
      @keydown.esc="open = null"
    >
      <h3>{{ $t('portfolio.savingsExpected.formTitle', { name: current.name }) }}</h3>
      <p class="hint">
        {{ $t('portfolio.savingsExpected.formHint', { amount: money(current.amount) }) }}
      </p>
      <label class="field">{{ $t('portfolio.real.day') }}<input
        v-model="day"
        type="date"
        :min="startDate"
        :max="lastDay ?? undefined"
        data-testid="savings-day"
        :aria-invalid="!!dayError"
      ><span
        v-if="dayError"
        class="error"
        role="alert"
      >{{ $t(dayError) }}</span></label>
      <DecimalField
        v-model="text.price"
        :label="$t('portfolio.real.field.price') + ' (' + $t('portfolio.real.perUnit') + ')'"
        :error="invalid('price')"
        data-testid="savings-price"
      />
      <DecimalField
        v-model="text.quantity"
        :label="$t('portfolio.real.field.quantity')"
        :error="invalid('quantity')"
        data-testid="savings-quantity"
      />
      <DecimalField
        v-model="text.fee"
        :label="$t('portfolio.real.field.fee') + ' (' + $t('portfolio.real.eur') + ')'"
        :error="invalid('fee')"
        data-testid="savings-fee"
      />
      <button
        class="primary"
        :disabled="busy"
        data-testid="savings-submit"
      >
        {{ $t('portfolio.savingsExpected.save') }}
      </button>
      <button
        type="button"
        @click="open = null"
      >
        {{ $t('portfolio.real.close') }}
      </button>
    </form>
    <p
      v-if="failure"
      class="error"
      role="alert"
      data-testid="savings-error"
    >
      {{ failure }}
    </p>
  </section>
</template>

<style scoped>
.hint { color: var(--color-text-muted); }
.summary { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); max-width: 100%; text-align: left; }
.bulk { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); margin: var(--space-2) 0; }
.row { flex: 1 1 16rem; min-width: 0; }
.plain { list-style: none; padding: 0; margin: 0 0 var(--space-3); }
.plain li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); padding: var(--space-2) 0; border-bottom: 1px solid var(--color-border); }
.badge { border: 1px solid var(--color-warning); border-radius: var(--radius-lg); padding: 0 var(--space-2); font-size: 0.85em; }
.auto { display: block; margin: var(--space-2) 0; }
.confirm-form { display: block; margin: var(--space-3) 0; padding: var(--space-3); border: 1px solid var(--color-border); border-radius: var(--radius-lg); max-width: 100%; }
.confirm-form .field { display: block; margin-bottom: var(--space-3); max-width: 100%; }
.confirm-form .field input { display: block; max-width: 100%; }
</style>
