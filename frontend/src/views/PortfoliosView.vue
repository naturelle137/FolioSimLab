<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import DecimalField from '@/components/DecimalField.vue'
import { decimalInput, shownDecimal, type DecimalRule } from '@/decimal'
import InstrumentOptions from '@/components/InstrumentOptions.vue'
import OpeningPositions from '@/components/OpeningPositions.vue'
import { openingConfig, openingErrors, openingRow } from '@/opening'
import { apiGet, apiSend } from '@/api/client'
import OnboardingHint from '@/components/OnboardingHint.vue'
import KindBadge from '@/components/KindBadge.vue'
import PortfolioActions from '@/components/PortfolioActions.vue'
import SavingsPlanEditor from '@/components/SavingsPlanEditor.vue'
import { planPayload, planRow, plansValid, type PlanRow } from '@/savingsPlans'
import { canSimulate, currencyRejected, type Instrument } from '@/instruments'

interface Portfolio { portfolio_id: string; name: string; kind: 'real' | 'simulation'; archived: boolean }
interface Status { instruments: Instrument[] }
interface FeeProfile { id: string; name: string; is_example: boolean }
interface Tax { church_tax_rate: string; joint: boolean; freistellungsauftrag_share: string }
const { t, locale } = useI18n()
const props = defineProps<{ section: 'overview' | 'portfolios' }>()
const portfolios = ref<Portfolio[]>([])
const archive = ref<Portfolio[]>([])
const instruments = ref<Instrument[]>([])
const choosable = computed(() => instruments.value.some(canSimulate))
const blocked = computed(() => instruments.value.some((i) => !canSimulate(i)))
const rejectedId = ref('')
const perInstrument = ref(false) // savings plans per instrument instead of one amount
const EXAMPLE_IDS = ['neobroker', 'direktbank', 'filialbank']
// Fallback until the stored profiles arrived (or when they cannot be loaded): the shipped examples.
const feeProfiles = ref<FeeProfile[]>(EXAMPLE_IDS.map((id) => ({ id, name: id, is_example: true })))
const feeLabel = (p: FeeProfile) => (p.is_example && EXAMPLE_IDS.includes(p.id) ? t(`wizard.${p.id}`) : t('wizard.feeCustom', { name: p.name }))
const tax = ref<Tax>({ church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' })
const form = ref({ name: '', start_date: '', start_capital: '10000', savings_amount: '0', savings_day: 1,
  dividend_mode: 'reinvest', reinvest_share: shownDecimal('0.5', locale.value), reinvest_min_amount: '', broker_profile: 'neobroker', instrument: '', satellites: [] as string[], strategy: 'passive', comparison: false })
const wd = ref({ enabled: false, mode: 'fixed', amount: '', rate: '', indexation: '', day: 1, start: '', end: '' })
const existing = ref(false)
/** Type of the new portfolio; null follows the take-over checkbox (a taken-over depot is a real depot). */
const chosenKind = ref<'real' | 'simulation' | null>(null)
const kind = computed(() => chosenKind.value ?? (existing.value ? 'real' : 'simulation'))
const opening = ref([openingRow()])
/** ISINs resolve against every known instrument, also one without prices (delisted). */
const allInstruments = ref<Instrument[]>([])
const CASH = { decimals: 2 }
const SHARE = { decimals: 2, max: 1 }
const AMOUNT = { decimals: 2, zero: false }
const MIN_AMOUNT = { ...AMOUNT, digits: 11 } // optional: empty = reinvest every dividend
const RATE = { decimals: 4, zero: false, max: 100 }
const INDEXATION = { decimals: 4, max: 100 }
const typed = (text: string, rule: DecimalRule) => decimalInput(text, locale.value, rule)
/** Message keys of the capital, savings and reinvest share fields; hidden fields have none. */
const amountErrors = computed(() => {
  const f = form.value
  return {
    capital: typed(f.start_capital, CASH) === null ? 'decimal.cash' : null,
    savings: !perInstrument.value && typed(f.savings_amount, CASH) === null ? 'decimal.cash' : null,
    share: f.dividend_mode === 'split' && typed(f.reinvest_share, SHARE) === null ? 'decimal.share' : null,
    reinvestMin: f.dividend_mode === 'reinvest' && f.reinvest_min_amount.trim() && typed(f.reinvest_min_amount, MIN_AMOUNT) === null ? 'decimal.amountOptional' : null,
  }
})
/** Field errors of the withdrawal plan; mirrors `WithdrawalPlan.__post_init__` (sim/config.py). */
const wdErrors = computed<Record<string, string>>(() => {
  const w = wd.value
  const e: Record<string, string> = {}
  if (!w.enabled) return e
  if (w.mode === 'percent') {
    if (typed(w.rate, RATE) === null) e.rate = 'withdrawalRateInvalid'
  } else if (typed(w.amount, AMOUNT) === null) e.amount = 'withdrawalAmountInvalid'
  if (w.mode === 'indexed' && typed(w.indexation, INDEXATION) === null) e.indexation = 'withdrawalIndexationInvalid'
  if (!Number.isInteger(w.day) || w.day < 1 || w.day > 31) e.day = 'withdrawalDayInvalid'
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(w.start)) e.start = 'withdrawalStartInvalid'
  if (w.end && (!/^\d{4}-(0[1-9]|1[0-2])$/.test(w.end) || (e.start === undefined && w.end < w.start))) e.end = 'withdrawalEndInvalid'
  return e
})
const withdrawalConfig = () => {
  const w = wd.value
  if (!w.enabled) return {}
  return { withdrawal: { mode: w.mode, amount: w.mode === 'percent' ? '0' : typed(w.amount, AMOUNT), rate: w.mode === 'percent' ? typed(w.rate, RATE) : null,
    indexation: w.mode === 'indexed' ? typed(w.indexation, INDEXATION) : null, day: w.day, start: w.start, end: w.end || null } }
}
const showErrors = ref(false)
const plans = ref<PlanRow[]>([])
const startMonth = computed(() => form.value.start_date.slice(0, 7))
function togglePlans() {
  if (perInstrument.value && !plans.value.length) plans.value = [planRow({ instrument_id: form.value.instrument, start: startMonth.value, day: form.value.savings_day || 1 })]
}
const error = ref('')
const saving = ref(false)
const created = ref<string[]>([])
async function load() {
  try {
    ;[portfolios.value, archive.value] = await Promise.all([apiGet<Portfolio[]>('/portfolios'), apiGet<Portfolio[]>('/portfolios?archived=true')])
    const [status, profile] = await Promise.all([apiGet<Status>('/data/status'), apiGet<Tax>('/settings/tax-profile')])
    allInstruments.value = status.instruments
    instruments.value = status.instruments.filter((i) => i.bar_count > 0)
    tax.value = profile
  } catch { error.value = 'loadFailed' }
  try {
    const stored = await apiGet<FeeProfile[]>('/settings/fee-profiles')
    if (Array.isArray(stored) && stored.length) feeProfiles.value = stored
  } catch { /* keep the shipped examples */ }
}
onMounted(load)
function toggleExisting() {
  // An existing depot brings its value along; extra cash is optional.
  if (existing.value && form.value.start_capital === '10000') form.value.start_capital = '0'
  else if (!existing.value && form.value.start_capital === '0') form.value.start_capital = '10000'
}
const openingInvalid = () => existing.value && openingErrors(opening.value, allInstruments.value.filter(canSimulate), form.value.start_date, locale.value).some((e) => Object.keys(e).length)
async function submit() {
  showErrors.value = true
  if (Object.values(amountErrors.value).some(Boolean) || Object.keys(wdErrors.value).length || openingInvalid()) return
  if (perInstrument.value && !plansValid(plans.value, locale.value)) return
  saving.value = true
  error.value = ''
  const f = form.value
  const strategies = f.comparison ? ['passive', 'hybrid'] : [f.strategy]
  const satellites = f.satellites.filter((id) => id !== f.instrument)
  if ((f.comparison || f.strategy === 'hybrid' || f.strategy === 'core_satellite') && !satellites.length) {
    error.value = 'satellitesRequired'
    saving.value = false
    return
  }
  try {
    for (const strategy of strategies) {
      if (created.value.includes(strategy)) continue
      const name = f.comparison ? `${f.name} (${t(`wizard.${strategy}`)})` : f.name
      await apiSend('POST', '/portfolios', { name, kind: kind.value, config: {
        instruments: [...new Set([f.instrument, ...satellites, ...(perInstrument.value ? plans.value.map((p) => p.instrument_id) : [])])], start_date: f.start_date, start_capital: typed(f.start_capital, CASH),
        ...(perInstrument.value ? { savings_plans: planPayload(plans.value, locale.value) } : { savings_amount: typed(f.savings_amount, CASH), savings_day: f.savings_day }), dividend_mode: f.dividend_mode,
        reinvest_share: typed(f.reinvest_share, SHARE) ?? '0.5',
        ...(f.dividend_mode === 'reinvest' && f.reinvest_min_amount.trim() ? { reinvest_min_amount: typed(f.reinvest_min_amount, MIN_AMOUNT) } : {}), broker_profile: f.broker_profile, ...tax.value, ...withdrawalConfig(),
        ...(existing.value ? { opening_positions: openingConfig(opening.value, locale.value) } : {}),
        strategy: strategy === 'hold' ? { kind: 'hold' } : strategy === 'target_weights'
          ? { kind: 'target_weights', weights: { [f.instrument]: '1' } } : strategy === 'passive'
            ? { kind: 'passive', instrument: f.instrument } : strategy === 'hybrid'
              ? { kind: 'hybrid', core: f.instrument, universe: satellites, holdings: Math.min(3, satellites.length) }
              : { kind: 'core_satellite', core: f.instrument, core_weight: '0.7', satellites },
      } })
      created.value.push(strategy)
    }
    created.value = []
    f.name = ''
    showErrors.value = false
    existing.value = false
    chosenKind.value = null
    opening.value = [openingRow()]
    await load()
  } catch (e) {
    rejectedId.value = currencyRejected(e) ?? ''
    showErrors.value = true
    error.value = 'saveFailed'
  }
  saving.value = false
}
</script>

<template>
  <section class="card">
    <h1>{{ $t(`views.${props.section}.title`) }}</h1>
    <p
      v-if="error"
      class="error"
      role="alert"
    >
      {{ error === 'saveFailed' && rejectedId ? $t('instrument.rejected', { id: rejectedId }) : $t(`wizard.${error}`) }}
    </p>
    <template v-if="!portfolios.length">
      <p>{{ $t('wizard.empty') }}</p>
      <OnboardingHint :step="choosable ? 'portfolio' : 'data'" />
    </template>
    <ul v-else>
      <li
        v-for="p in portfolios"
        :key="p.portfolio_id"
        class="entry"
        data-testid="portfolio-entry"
      >
        <RouterLink :to="`/depots/${p.portfolio_id}`">{{ p.name }}</RouterLink> <KindBadge :kind="p.kind" />
        <PortfolioActions
          v-if="section === 'portfolios'"
          :portfolio="p"
          @changed="load"
          @deleted="load"
        />
      </li>
    </ul>
  </section>
  <section
    v-if="section === 'portfolios' && archive.length"
    class="card"
    data-testid="archive"
  >
    <details>
      <summary>{{ $t('portfolio.archive.title', { n: archive.length }) }}</summary>
      <p class="muted">
        {{ $t('portfolio.archive.note') }}
      </p>
      <ul>
        <li
          v-for="p in archive"
          :key="p.portfolio_id"
          class="entry"
          data-testid="archive-entry"
        >
          <RouterLink :to="`/depots/${p.portfolio_id}`">{{ p.name }}</RouterLink> <KindBadge :kind="p.kind" />
          <PortfolioActions
            :portfolio="p"
            @changed="load"
            @deleted="load"
          />
        </li>
      </ul>
    </details>
  </section>
  <section
    v-if="section === 'portfolios'"
    class="card"
  >
    <h2>{{ $t('wizard.title') }}</h2>
    <p>{{ $t('wizard.intro') }}</p>
    <p
      v-if="!choosable"
      data-testid="no-choice"
    >
      {{ instruments.length ? $t('instrument.onlyForeign') : $t('wizard.noData') }} <RouterLink to="/daten">{{ $t('nav.data') }}</RouterLink>
    </p>
    <form
      v-else
      @submit.prevent="submit"
    >
      <fieldset :disabled="saving || created.length > 0">
        <label class="field">{{ $t('wizard.name') }}<input
          v-model.trim="form.name"
          required
          maxlength="80"
        ></label>
        <label class="field">{{ $t('wizard.instrument') }}<select
          v-model="form.instrument"
          :aria-describedby="blocked ? 'currency-hint' : undefined"
          data-testid="instrument-select"
          required
        ><option
          disabled
          value=""
        >{{ $t('wizard.choose') }}</option><InstrumentOptions :instruments="instruments" /></select></label>
        <p
          v-if="blocked"
          id="currency-hint"
          class="muted"
          data-testid="currency-hint"
        >
          {{ $t('instrument.hint') }}
        </p>
        <label class="field">{{ $t('wizard.startDate') }}<input
          v-model="form.start_date"
          type="date"
          required
        ></label>
        <fieldset
          class="kind"
          data-testid="kind-choice"
        >
          <legend>{{ $t('portfolio.kind.label') }}</legend>
          <label class="check"><input
            type="radio"
            name="kind"
            :checked="kind === 'real'"
            data-testid="kind-real"
            @change="chosenKind = 'real'"
          >{{ $t('portfolio.kind.real') }}</label>
          <label class="check"><input
            type="radio"
            name="kind"
            :checked="kind === 'simulation'"
            data-testid="kind-simulation"
            @change="chosenKind = 'simulation'"
          >{{ $t('portfolio.kind.simulation') }}</label>
          <p class="muted">
            {{ $t('portfolio.kind.note', { kind: $t(`portfolio.kind.${kind}`) }) }}
          </p>
        </fieldset>
        <label class="field check"><input
          v-model="existing"
          type="checkbox"
          data-testid="opening-enabled"
          @change="toggleExisting"
        >{{ $t('opening.enable') }}</label>
        <OpeningPositions
          v-if="existing"
          v-model="opening"
          :instruments="allInstruments"
          :start-date="form.start_date"
          :show-errors="showErrors"
        />
        <DecimalField
          v-model="form.start_capital"
          :label="$t(existing ? 'opening.cash' : 'wizard.capital')"
          :error="showErrors ? amountErrors.capital : null"
          aria-required="true"
        />
        <label class="field check"><input
          v-model="perInstrument"
          type="checkbox"
          data-testid="per-instrument"
          @change="togglePlans"
        >{{ $t('savingsPlans.perInstrument') }}</label>
        <template v-if="perInstrument">
          <p>{{ $t('savingsPlans.wizardNote') }}</p>
          <SavingsPlanEditor
            v-model="plans"
            :instruments="instruments"
            :show-errors="showErrors"
            :start-month="startMonth"
          />
        </template>
        <template v-else>
          <DecimalField
            v-model="form.savings_amount"
            :label="$t('wizard.savings')"
            :error="showErrors ? amountErrors.savings : null"
            aria-required="true"
          />
          <label class="field">{{ $t('wizard.savingsDay') }}<input
            v-model.number="form.savings_day"
            type="number"
            min="1"
            max="31"
            required
          ></label>
        </template>
        <label class="field check"><input
          v-model="wd.enabled"
          type="checkbox"
          data-testid="wd-enabled"
        >{{ $t('wizard.withdrawal') }}</label>
        <p>{{ $t('wizard.withdrawalNote') }}</p>
        <template v-if="wd.enabled">
          <label class="field">{{ $t('wizard.withdrawalMode') }}<select v-model="wd.mode"><option value="fixed">{{ $t('wizard.withdrawalFixed') }}</option><option value="percent">{{ $t('wizard.withdrawalPercent') }}</option><option value="indexed">{{ $t('wizard.withdrawalIndexed') }}</option></select></label>
          <DecimalField
            v-if="wd.mode !== 'percent'"
            v-model="wd.amount"
            :label="$t('wizard.withdrawalAmount')"
            error-id="wd-amount-error"
            :error="showErrors && wdErrors.amount ? `wizard.${wdErrors.amount}` : null"
          />
          <DecimalField
            v-if="wd.mode === 'percent'"
            v-model="wd.rate"
            :label="$t('wizard.withdrawalRate')"
            error-id="wd-rate-error"
            :error="showErrors && wdErrors.rate ? `wizard.${wdErrors.rate}` : null"
          />
          <DecimalField
            v-if="wd.mode === 'indexed'"
            v-model="wd.indexation"
            :label="$t('wizard.withdrawalIndexation')"
            error-id="wd-indexation-error"
            :error="showErrors && wdErrors.indexation ? `wizard.${wdErrors.indexation}` : null"
          />
          <label class="field">{{ $t('wizard.withdrawalDay') }}<input
            v-model.number="wd.day"
            type="number"
            :aria-invalid="showErrors && !!wdErrors.day"
            :aria-describedby="showErrors && wdErrors.day ? 'wd-day-error' : undefined"
          ><span
            v-if="showErrors && wdErrors.day"
            id="wd-day-error"
            class="error"
            role="alert"
          >{{ $t(`wizard.${wdErrors.day}`) }}</span></label>
          <label class="field">{{ $t('wizard.withdrawalStart') }}<input
            v-model="wd.start"
            type="month"
            :aria-invalid="showErrors && !!wdErrors.start"
            :aria-describedby="showErrors && wdErrors.start ? 'wd-start-error' : undefined"
          ><span
            v-if="showErrors && wdErrors.start"
            id="wd-start-error"
            class="error"
            role="alert"
          >{{ $t(`wizard.${wdErrors.start}`) }}</span></label>
          <label class="field">{{ $t('wizard.withdrawalEnd') }}<input
            v-model="wd.end"
            type="month"
            :aria-invalid="showErrors && !!wdErrors.end"
            :aria-describedby="showErrors && wdErrors.end ? 'wd-end-error' : undefined"
          ><span
            v-if="showErrors && wdErrors.end"
            id="wd-end-error"
            class="error"
            role="alert"
          >{{ $t(`wizard.${wdErrors.end}`) }}</span></label>
        </template>
        <label class="field">{{ $t('wizard.dividend') }}<select v-model="form.dividend_mode"><option value="reinvest">{{ $t('wizard.reinvest') }}</option><option value="payout">{{ $t('wizard.payout') }}</option><option value="split">{{ $t('wizard.split') }}</option></select></label>
        <DecimalField
          v-if="form.dividend_mode === 'split'"
          v-model="form.reinvest_share"
          :label="$t('wizard.share')"
          :error="showErrors ? amountErrors.share : null"
          aria-required="true"
        />
        <DecimalField
          v-if="form.dividend_mode === 'reinvest'"
          v-model="form.reinvest_min_amount"
          :label="$t('wizard.reinvestMin')"
          :error="showErrors ? amountErrors.reinvestMin : null"
        />
        <label class="field">{{ $t('wizard.broker') }}<select v-model="form.broker_profile"><option
          v-for="fp in feeProfiles"
          :key="fp.id"
          :value="fp.id"
        >{{ feeLabel(fp) }}</option></select></label>
        <p>{{ $t('wizard.feeSnapshot') }}</p>
        <label class="field">{{ $t('wizard.strategy') }}<select
          v-model="form.strategy"
          :disabled="form.comparison"
        ><option value="hold">{{ $t('wizard.hold') }}</option><option value="target_weights">{{ $t('wizard.target_weights') }}</option><option value="passive">{{ $t('wizard.passive') }}</option><option value="core_satellite">{{ $t('wizard.core_satellite') }}</option><option value="hybrid">{{ $t('wizard.hybrid') }}</option></select></label>
        <p>{{ $t('wizard.strategyNote') }}</p>
        <label
          v-if="form.comparison || form.strategy === 'hybrid' || form.strategy === 'core_satellite'"
          class="field"
        >{{ $t('wizard.satellites') }}<select
          v-model="form.satellites"
          data-testid="satellites-select"
          :aria-describedby="blocked ? 'currency-hint' : undefined"
          multiple
          required
        ><InstrumentOptions :instruments="instruments.filter((item) => item.instrument_id !== form.instrument)" /></select></label>
        <label class="field check"><input
          v-model="form.comparison"
          type="checkbox"
        >{{ $t('wizard.comparison') }}</label>
        <p>{{ $t('wizard.taxNote') }} <RouterLink to="/einstellungen">{{ $t('nav.settings') }}</RouterLink></p>
      </fieldset>
      <button
        class="primary"
        :disabled="saving"
        type="submit"
      >
        {{ $t('wizard.create') }}
      </button>
      <p v-if="created.length">
        {{ $t('wizard.partial') }}
      </p>
    </form>
  </section>
</template>

<style scoped>
.entry { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: center; margin-bottom: var(--space-3); }
.kind { border: 0; padding: 0; margin: 0 0 var(--space-3); }
.kind .check { display: inline-flex; gap: var(--space-2); margin-right: var(--space-4, 1rem); }
</style>
