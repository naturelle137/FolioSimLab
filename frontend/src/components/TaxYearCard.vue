<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiSend } from '@/api/client'
import DecimalField from '@/components/DecimalField.vue'
import { decimalInput, shownDecimal } from '@/decimal'
import { useFormat } from '@/i18n/format'

/**
 * What the last closed tax year of a real depot came to (#405): the figures of the report with
 * their source, its export, and in January the Freistellungsauftrag of the new year to confirm.
 * All figures come from the API; `null` means the figure is not available.
 */
interface Row { key: string; amount: string | null; source: 'broker' | 'estimate' }
interface Country { country: string | null; fund: boolean; withheld: string; creditable: string | null; reclaimable: string | null; source: 'broker' | 'estimate' }
export interface TaxYear {
  year: number; captured_from: string | null; opening_history_unknown: boolean; nothing_taxable: boolean; modelled: boolean
  sections: { key: string; rows: Row[] }[]; countries: Country[]; open_items: number; notes: string[]
  vorab_outlook: string | null; data_until: string | null; reminder: boolean
  new_year: { year: number; amount: string; maximum: string; confirmed: boolean; stock_loss_carry: string | null; other_loss_carry: string | null }
}
interface Line { label: string; text: string; source: string }

const props = defineProps<{ portfolioId: string; report: TaxYear }>()
const emit = defineEmits<{ changed: [] }>()
const { t, locale } = useI18n()
const { number, day } = useFormat()
const money = (v: string | null) => number(v, { style: 'currency', currency: 'EUR' })
const year = computed(() => String(props.report.year))

const line = (label: string, amount: string | null, source: string, missing = 'na'): Line => ({
  label,
  text: amount === null ? t(`portfolio.taxYear.${missing}`) : money(amount),
  source: amount === null ? '' : t(`portfolio.taxYear.${source}`),
})
const rowLine = (r: Row) => line(t(`portfolio.taxYear.rows.${r.key}`), r.amount, r.source, r.key === 'vorab_debited' ? 'notRecorded' : 'na')
function countryLines(c: Country): Line[] {
  const country = c.country ?? t('portfolio.taxYear.countryUnknown')
  return [
    line(t(c.fund ? 'portfolio.taxYear.countryFund' : 'portfolio.taxYear.country', { country }), c.withheld, c.source),
    line(t('portfolio.taxYear.creditable', { country }), c.creditable, 'estimate'),
    line(t('portfolio.taxYear.reclaimable', { country }), c.reclaimable, 'estimate'),
  ]
}
const tables = computed(() => props.report.sections.flatMap((s) => {
  const own = { key: s.key, title: t(`portfolio.taxYear.sections.${s.key}`, { year: year.value, previous: String(props.report.year - 1) }), lines: s.rows.map(rowLine) }
  return s.key === 'withheld' && props.report.countries.length
    ? [own, { key: 'foreign', title: t('portfolio.taxYear.sections.foreign'), lines: props.report.countries.flatMap(countryLines) }]
    : [own]
}))
// What stands open on the card; every figure is in the tables below it.
const HEADLINE = ['stock_net', 'fund_net', 'dividends_net', 'kapest', 'allowance_used', 'allowance_unused']
const headline = computed(() => {
  const rows = props.report.sections.flatMap(s => s.rows)
  return HEADLINE.flatMap(k => rows.filter(r => r.key === k).map(rowLine))
})
const exportUrl = (format: string) => `/api/portfolios/${props.portfolioId}/tax-year/${props.report.year}/export?format=${format}`

const amount = ref('')
const invalid = ref(false)
const failure = ref('')
const busy = ref(false)
// A confirmed or passed-over amount is reopened on request; the January reminder is open anyway.
const editing = ref(false)
function reset() {
  amount.value = shownDecimal(props.report.new_year.amount, locale.value)
  invalid.value = false
  failure.value = ''
}
function close() {
  editing.value = false
  reset()
}
watch(() => [props.portfolioId, props.report.new_year.amount, locale.value], reset, { immediate: true })
watch(() => props.portfolioId, () => { editing.value = false })

const FAILURES: Record<string, string> = { 'tax_year.not_modelled': 'failedTax', 'sim.job_running': 'failedBusy' }
async function confirm() {
  const value = decimalInput(amount.value, locale.value, { decimals: 2, zero: true, digits: 9 })
  invalid.value = value === null || Number(value) > Number(props.report.new_year.maximum)
  if (invalid.value) return
  busy.value = true
  failure.value = ''
  try {
    await apiSend('POST', `/portfolios/${props.portfolioId}/tax-year/${props.report.new_year.year}/allowance`, { amount: value })
    editing.value = false
    emit('changed')
  } catch (e) {
    const key = e instanceof ApiError ? FAILURES[e.message] : undefined
    failure.value = t(`portfolio.taxYear.${key ?? 'failed'}`)
  }
  busy.value = false
}
</script>

<template>
  <section
    class="card tax-year"
    data-testid="tax-year"
    aria-labelledby="tax-year-title"
  >
    <h2 id="tax-year-title">
      {{ $t('portfolio.taxYear.title', { year }) }}
    </h2>
    <p
      v-if="report.captured_from"
      data-testid="tax-year-captured"
    >
      <strong>{{ $t('portfolio.taxYear.captured', { date: day(report.captured_from) }) }}</strong>{{ ' ' }}{{ $t('portfolio.taxYear.capturedNote') }}
    </p>
    <p
      v-if="report.data_until"
      class="warning"
    >
      {{ $t('portfolio.taxYear.dataUntil', { date: day(report.data_until) }) }}
    </p>
    <p
      v-if="report.nothing_taxable"
      data-testid="tax-year-nothing"
    >
      {{ $t('portfolio.taxYear.nothing') }}
    </p>
    <p
      v-if="!report.modelled"
      class="warning"
    >
      {{ $t('portfolio.taxYear.notModelled') }}
    </p>
    <dl
      v-if="headline.length"
      class="figures"
      data-testid="tax-year-headline"
    >
      <template
        v-for="l in headline"
        :key="l.label"
      >
        <dt>{{ l.label }}</dt>
        <dd>{{ l.text }} <span class="source">{{ l.source }}</span></dd>
      </template>
    </dl>
    <p
      v-if="report.open_items"
      data-testid="tax-year-open"
    >
      {{ $t('portfolio.taxYear.open', { n: report.open_items }) }}
    </p>
    <form
      v-if="report.reminder || editing"
      class="reminder"
      novalidate
      data-testid="tax-year-reminder"
      @submit.prevent="confirm"
    >
      <h3>{{ $t(`portfolio.taxYear.${editing ? 'changeTitle' : 'reminderTitle'}`, { year: String(report.new_year.year) }) }}</h3>
      <p>{{ $t(`portfolio.taxYear.${editing ? 'changeHint' : 'reminder'}`, { year: String(report.new_year.year), maximum: money(report.new_year.maximum) }) }}</p>
      <p v-if="!editing">
        {{ $t('portfolio.taxYear.reminderCarry', { previous: year, stock: money(report.new_year.stock_loss_carry), other: money(report.new_year.other_loss_carry) }) }}
      </p>
      <DecimalField
        v-model="amount"
        :label="$t('portfolio.taxYear.reminderAmount')"
        data-testid="tax-year-amount"
        :aria-invalid="invalid"
        @input="invalid = false"
      />
      <p
        v-if="invalid"
        class="error"
        role="alert"
      >
        {{ $t('portfolio.taxYear.invalidAmount', { maximum: money(report.new_year.maximum) }) }}
      </p>
      <button
        class="primary"
        :disabled="busy"
        data-testid="tax-year-confirm"
      >
        {{ $t('portfolio.taxYear.confirm') }}
      </button>
      <button
        v-if="editing"
        type="button"
        class="cancel"
        :disabled="busy"
        data-testid="tax-year-cancel"
        @click="close"
      >
        {{ $t('portfolio.taxYear.cancel') }}
      </button>
      <p
        v-if="failure"
        class="error"
        role="alert"
      >
        {{ failure }}
      </p>
    </form>
    <p
      v-else
      data-testid="tax-year-confirmed"
    >
      {{ $t(`portfolio.taxYear.${report.new_year.confirmed ? 'confirmed' : 'unconfirmed'}`, { year: String(report.new_year.year), amount: money(report.new_year.amount) }) }}
      <button
        type="button"
        data-testid="tax-year-change"
        @click="editing = true"
      >
        {{ $t('portfolio.taxYear.change') }}
      </button>
    </p>
    <details
      v-if="tables.length || report.notes.length || report.vorab_outlook !== null"
      data-testid="tax-year-all"
    >
      <summary>{{ $t('portfolio.taxYear.all') }}</summary>
      <template
        v-for="table in tables"
        :key="table.key"
      >
        <h3>{{ table.title }}</h3>
        <dl class="figures">
          <template
            v-for="l in table.lines"
            :key="l.label"
          >
            <dt>{{ l.label }}</dt>
            <dd>{{ l.text }} <span class="source">{{ l.source }}</span></dd>
          </template>
        </dl>
      </template>
      <template v-if="report.notes.length">
        <h3>{{ $t('portfolio.taxYear.sections.notes') }}</h3>
        <ul>
          <li
            v-for="code in report.notes"
            :key="code"
          >
            {{ $t(`portfolio.taxYear.flags.${code}`) }}
          </li>
        </ul>
      </template>
      <p v-if="report.vorab_outlook !== null">
        {{ $t('portfolio.taxYear.outlook', { year, next: String(report.year + 1), amount: money(report.vorab_outlook) }) }}
      </p>
      <p v-if="report.opening_history_unknown">
        {{ $t('portfolio.taxYear.history') }}
      </p>
      <p
        v-if="tables.length"
        class="source"
      >
        {{ $t('portfolio.taxYear.legend') }}
      </p>
    </details>
    <div class="buttons">
      <a
        :href="exportUrl('html')"
        download
        data-testid="tax-year-html"
      >{{ $t('portfolio.taxYear.exportHtml') }}</a>
      <a
        :href="exportUrl('csv')"
        download
        data-testid="tax-year-csv"
      >{{ $t('portfolio.taxYear.exportCsv') }}</a>
    </div>
    <p class="source">
      {{ $t('portfolio.taxYear.disclaimer') }}
    </p>
  </section>
</template>

<style scoped>
.source { color: var(--color-text-muted); font-size: 0.85em; }
.warning { border-left: 4px solid var(--color-warning); padding-left: var(--space-3); }
.figures { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: var(--space-1) var(--space-3); margin: 0 0 var(--space-3); max-width: 44rem; }
dt { color: var(--color-text-muted); overflow-wrap: anywhere; }
dd { margin: 0; text-align: right; font-variant-numeric: tabular-nums; }
dd .source { display: inline-block; min-width: 6.5em; }
summary { cursor: pointer; }
.reminder { border: 1px solid var(--color-warning); border-radius: var(--radius-lg); padding: var(--space-3); margin-bottom: var(--space-3); max-width: 44rem; }
.reminder h3 { margin-top: 0; }
.reminder .field { display: block; margin-bottom: var(--space-3); }
.reminder :deep(input) { display: block; box-sizing: border-box; width: min(100%, 16rem); }
.cancel { margin-left: var(--space-2); }
.buttons { display: flex; flex-wrap: wrap; gap: var(--space-3); margin: var(--space-3) 0; }
.buttons a { color: var(--color-primary-text); }
@media (max-width: 30rem) {
  .figures { grid-template-columns: minmax(0, 1fr); }
  dd { text-align: left; margin-bottom: var(--space-2); }
}
</style>
