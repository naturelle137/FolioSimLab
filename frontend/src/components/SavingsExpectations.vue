<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiSend } from '@/api/client'
import DecimalField from '@/components/DecimalField.vue'
import { decimalInput, type DecimalRule } from '@/decimal'
import { useFormat } from '@/i18n/format'

/**
 * Savings-plan instalments of a real depot (#381): "erwartet" until the user enters what the
 * broker executed ("Bestätigen": price, quantity, fee; day and amount are pre-filled) or marks the
 * instalment "ausgefallen". Nothing is booked before; holdings do not change. The depot can also
 * book its plans at the simulated close ("automatisch bestätigen").
 */
export interface Expected { key: string; instrument_id: string; name: string; due: string; amount: string }
const props = defineProps<{ portfolioId: string; items: Expected[]; auto: boolean; startDate: string; lastDay: string | null }>()
const emit = defineEmits<{ changed: [] }>()
const { t, te, locale } = useI18n()
const { number, day: formatDay } = useFormat()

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
    <h2>{{ $t('portfolio.savingsExpected.title') }}</h2>
    <p class="hint">
      {{ $t('portfolio.savingsExpected.hint') }}
    </p>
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
    <p
      v-if="!items.length"
      class="hint"
      data-testid="savings-expected-none"
    >
      {{ $t('portfolio.savingsExpected.none') }}
    </p>
    <ul
      v-else
      class="plain"
    >
      <li
        v-for="item in items"
        :key="item.key"
        data-testid="savings-expected-row"
      >
        <span class="badge">{{ $t('portfolio.savingsExpected.badge') }}</span>
        {{ $t('portfolio.savingsExpected.row', { date: formatDay(item.due), name: item.name, amount: money(item.amount) }) }}
        <button
          type="button"
          class="primary"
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
.plain { list-style: none; padding: 0; margin: 0 0 var(--space-3); }
.plain li { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); padding: var(--space-2) 0; border-bottom: 1px solid var(--color-border); }
.badge { border: 1px solid var(--color-warning); border-radius: var(--radius-lg); padding: 0 var(--space-2); font-size: 0.85em; }
.auto { display: block; margin: var(--space-2) 0; }
.confirm-form { display: block; margin: var(--space-3) 0; padding: var(--space-3); border: 1px solid var(--color-border); border-radius: var(--radius-lg); max-width: 100%; }
.confirm-form .field { display: block; margin-bottom: var(--space-3); max-width: 100%; }
.confirm-form .field input { display: block; max-width: 100%; }
</style>
