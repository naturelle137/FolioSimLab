<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiGet, apiSend } from '@/api/client'
import { decimalInput, shownDecimal } from '@/decimal'

interface Own { instrument_id: string; name: string; ticker: string | null; home_ticker: string | null; data_from: string | null; manual_prices: boolean }
interface Candidate { ticker: string; name: string; exchange: string }
interface Suggestion { name: string | null; type: string | null; listings: Candidate[]; home: Candidate[] }
interface Price { day: string; price: string }

const emit = defineEmits<{ changed: [] }>()
const { t, te, locale } = useI18n()

const FUND_TYPES = ['equity_fund', 'mixed_fund', 'real_estate_fund', 'foreign_real_estate_fund', 'other_fund']
const empty = () => ({ isin: '', name: '', type: 'equity', fund_tax_type: '', dividend_country: '', ticker: '', home_ticker: '' })
const form = ref(empty())
const own = ref<Own[]>([])
const suggestion = ref<Suggestion | null>(null)
const busy = ref<'suggest' | 'add' | null>(null)
const error = ref('')
const added = ref('')
const warnings = ref<string[]>([])

const reason = (e: unknown) => {
  const key = e instanceof ApiError ? e.message : ''
  return te(`errors.${key}`) ? t(`errors.${key}`) : t('instruments.failed')
}

async function load() {
  try {
    const list = await apiGet<Own[]>('/instruments')
    own.value = Array.isArray(list) ? list : []
  } catch {
    own.value = []
  }
}

async function suggest() {
  busy.value = 'suggest'
  error.value = added.value = ''
  suggestion.value = null
  try {
    const s = await apiGet<Suggestion>(`/instruments/suggest?isin=${encodeURIComponent(form.value.isin.trim())}`)
    suggestion.value = s
    if (s.name && !form.value.name) form.value.name = s.name
    if (s.type) form.value.type = s.type
  } catch (e) {
    error.value = reason(e)
  }
  busy.value = null
}

async function add() {
  busy.value = 'add'
  error.value = added.value = ''
  warnings.value = []
  const f = form.value
  const etf = f.type === 'etf'
  const text = (v: string) => v.trim() || null
  try {
    const result = await apiSend<{ bars: number; warnings: string[]; instrument: Own }>('POST', '/instruments', {
      isin: f.isin.trim(), name: f.name.trim(), type: f.type,
      fund_tax_type: etf ? text(f.fund_tax_type) : null,
      dividend_country: etf ? null : text(f.dividend_country),
      ticker: text(f.ticker), home_ticker: text(f.home_ticker),
    })
    const i = result.instrument
    added.value = i.ticker || i.home_ticker ? t('instruments.added', { name: i.name, bars: result.bars }) : t('instruments.addedManual', { name: i.name })
    warnings.value = result.warnings.map((key) => t(`errors.${key}`, { date: i.data_from ?? '' }))
    form.value = empty()
    suggestion.value = null
    await load()
    if (i.manual_prices) await choose(i.instrument_id)
    emit('changed')
  } catch (e) {
    error.value = reason(e)
  }
  busy.value = null
}

// -- manual prices ---------------------------------------------------------
const manual = computed(() => own.value.filter((i) => i.manual_prices))
const chosen = ref('')
const prices = ref<Price[]>([])
const day = ref('')
const price = ref('')
const priceError = ref('')
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10)

async function choose(id: string) {
  chosen.value = id
  priceError.value = ''
  prices.value = []
  if (!id) return
  try {
    const list = await apiGet<Price[]>(`/instruments/${encodeURIComponent(id)}/prices`)
    if (chosen.value === id) prices.value = list // a later choice wins
  } catch (e) {
    priceError.value = reason(e)
  }
}

async function write(send: () => Promise<unknown>) {
  priceError.value = ''
  const id = chosen.value
  try {
    await send()
    await choose(id)
    emit('changed')
    return true
  } catch (e) {
    priceError.value = reason(e)
    return false
  }
}

async function savePrice() {
  const value = decimalInput(price.value, locale.value, { decimals: 8, zero: false })
  if (value === null) {
    priceError.value = t('errors.instrument.price_invalid')
    return
  }
  const path = `/instruments/${encodeURIComponent(chosen.value)}/prices`
  if (await write(() => apiSend('POST', path, { day: day.value, price: value }))) price.value = ''
}

const remove = (d: string) => write(() => apiSend('DELETE', `/instruments/${encodeURIComponent(chosen.value)}/prices/${d}`))
const shown = (p: string) => shownDecimal(p, locale.value)

onMounted(load)
</script>

<template>
  <section
    class="card"
    aria-labelledby="add-h"
  >
    <h2 id="add-h">
      {{ $t('instruments.title') }}
    </h2>
    <p class="muted">
      {{ $t('instruments.intro') }}
    </p>
    <form
      data-testid="instrument-form"
      @submit.prevent="add"
    >
      <div class="grid">
        <label class="field">
          {{ $t('instruments.isin') }}
          <input
            v-model="form.isin"
            required
            maxlength="12"
            autocapitalize="characters"
            spellcheck="false"
          >
        </label>
        <button
          type="button"
          class="suggest"
          :disabled="!form.isin.trim() || busy !== null"
          @click="suggest"
        >
          {{ busy === 'suggest' ? $t('instruments.searching') : $t('instruments.suggest') }}
        </button>
      </div>
      <div
        v-if="suggestion"
        data-testid="suggestions"
      >
        <p
          v-if="!suggestion.listings.length && !suggestion.home.length"
          class="muted"
          role="status"
        >
          {{ $t('instruments.noSuggestion') }}
        </p>
        <template v-else>
          <p class="muted">
            {{ $t('instruments.pick') }}
          </p>
          <fieldset
            v-for="group in (['listings', 'home'] as const)"
            v-show="suggestion[group].length"
            :key="group"
          >
            <legend>{{ $t(`instruments.${group}`) }}</legend>
            <div class="chips">
              <button
                v-for="c in suggestion[group]"
                :key="c.ticker"
                type="button"
                :aria-pressed="(group === 'home' ? form.home_ticker : form.ticker) === c.ticker"
                @click="group === 'home' ? (form.home_ticker = c.ticker) : (form.ticker = c.ticker)"
              >
                <strong>{{ c.ticker }}</strong> <span class="muted">{{ `${c.exchange} · ${c.name}` }}</span>
              </button>
            </div>
          </fieldset>
        </template>
      </div>
      <div class="grid">
        <label class="field">
          {{ $t('instruments.name') }}
          <input
            v-model="form.name"
            required
            maxlength="120"
          >
        </label>
        <label class="field">
          {{ $t('instruments.type') }}
          <select v-model="form.type">
            <option value="equity">{{ $t('instruments.equity') }}</option>
            <option value="etf">{{ $t('instruments.etf') }}</option>
          </select>
        </label>
        <label
          v-if="form.type === 'etf'"
          class="field"
        >
          {{ $t('instruments.fundType') }}
          <select
            v-model="form.fund_tax_type"
            required
          >
            <option
              value=""
              disabled
            >{{ $t('instruments.choose') }}</option>
            <option
              v-for="f in FUND_TYPES"
              :key="f"
              :value="f"
            >{{ $t(`instruments.fund.${f}`) }}</option>
          </select>
        </label>
        <label
          v-else
          class="field"
        >
          {{ $t('instruments.country') }}
          <input
            v-model="form.dividend_country"
            maxlength="2"
            pattern="[A-Za-z]{2}"
            autocapitalize="characters"
          >
        </label>
        <label class="field">
          {{ $t('instruments.ticker') }}
          <input
            v-model="form.ticker"
            maxlength="30"
            spellcheck="false"
          >
        </label>
        <label class="field">
          {{ $t('instruments.homeTicker') }}
          <input
            v-model="form.home_ticker"
            maxlength="30"
            spellcheck="false"
          >
        </label>
      </div>
      <p class="muted">
        {{ $t('instruments.tickerHint') }}
      </p>
      <button
        type="submit"
        class="primary"
        :disabled="busy !== null"
      >
        {{ busy === 'add' ? $t('instruments.checking') : $t('instruments.save') }}
      </button>
    </form>
    <p
      v-if="error"
      class="error"
      role="alert"
    >
      {{ error }}
    </p>
    <div role="status">
      <p
        v-if="added"
        class="ok"
      >
        {{ added }}
      </p>
      <p
        v-for="w in warnings"
        :key="w"
        class="warning"
      >
        {{ w }}
      </p>
    </div>
  </section>

  <section
    v-if="manual.length"
    class="card"
    aria-labelledby="price-h"
  >
    <h2 id="price-h">
      {{ $t('instruments.manualTitle') }}
    </h2>
    <p class="muted">
      {{ $t('instruments.manualIntro') }}
    </p>
    <p
      class="muted"
      data-testid="fund-year-end-hint"
    >
      {{ $t('instruments.fundYearEnd') }}
    </p>
    <form
      data-testid="price-form"
      @submit.prevent="savePrice"
    >
      <div class="grid">
        <label class="field">
          {{ $t('instruments.instrument') }}
          <select
            :value="chosen"
            required
            @change="choose(($event.target as HTMLSelectElement).value)"
          >
            <option
              value=""
              disabled
            >{{ $t('instruments.choose') }}</option>
            <option
              v-for="i in manual"
              :key="i.instrument_id"
              :value="i.instrument_id"
            >{{ `${i.name} (${i.instrument_id})` }}</option>
          </select>
        </label>
        <label class="field">
          {{ $t('instruments.day') }}
          <input
            v-model="day"
            type="date"
            required
            :max="today()"
          >
        </label>
        <label class="field">
          {{ $t('instruments.price') }}
          <input
            v-model="price"
            required
            inputmode="decimal"
          >
        </label>
      </div>
      <button
        type="submit"
        class="primary"
        :disabled="!chosen"
      >
        {{ $t('instruments.savePrice') }}
      </button>
    </form>
    <p
      v-if="priceError"
      class="error"
      role="alert"
    >
      {{ priceError }}
    </p>
    <div
      v-if="prices.length"
      class="table-wrap"
      tabindex="0"
    >
      <table data-testid="manual-prices">
        <thead>
          <tr>
            <th>{{ $t('instruments.day') }}</th>
            <th class="num">
              {{ $t('instruments.price') }}
            </th>
            <th>{{ $t('instruments.action') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="p in prices"
            :key="p.day"
          >
            <td>{{ p.day }}</td>
            <td class="num">
              {{ shown(p.price) }}
            </td>
            <td>
              <button
                type="button"
                :aria-label="$t('instruments.removeDay', { day: p.day })"
                @click="remove(p.day)"
              >
                {{ $t('instruments.remove') }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<style scoped>
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 16rem), 1fr));
  column-gap: var(--space-4);
  align-items: end;
}
.grid .field {
  max-width: none;
  min-width: 0;
}
.grid input,
.grid select {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
}
.suggest {
  justify-self: start;
  margin-bottom: var(--space-3);
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  margin-bottom: var(--space-3);
}
.chips button {
  max-width: 100%;
  text-align: left;
  overflow-wrap: anywhere;
}
.chips button[aria-pressed='true'] {
  border-color: var(--color-primary);
  box-shadow: inset 0 0 0 1px var(--color-primary);
}
</style>
