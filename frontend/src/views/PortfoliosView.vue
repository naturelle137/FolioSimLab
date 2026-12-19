<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import InstrumentOptions from '@/components/InstrumentOptions.vue'
import { apiGet, apiSend } from '@/api/client'
import OnboardingHint from '@/components/OnboardingHint.vue'
import SavingsPlanEditor from '@/components/SavingsPlanEditor.vue'
import { planPayload, planRow, plansValid, type PlanRow } from '@/savingsPlans'
import { canSimulate, currencyRejected, type Instrument } from '@/instruments'

interface Portfolio { portfolio_id: string; name: string }
interface Status { instruments: Instrument[] }
interface FeeProfile { id: string; name: string; is_example: boolean }
interface Tax { church_tax_rate: string; joint: boolean; freistellungsauftrag_share: string }
const { t } = useI18n()
const props = defineProps<{ section: 'overview' | 'portfolios' }>()
const portfolios = ref<Portfolio[]>([])
const instruments = ref<Instrument[]>([])
const choosable = computed(() => instruments.value.some(canSimulate))
const blocked = computed(() => instruments.value.some((i) => !canSimulate(i)))
const rejectedId = ref('')
const EXAMPLE_IDS = ['neobroker', 'direktbank', 'filialbank']
// Fallback until the stored profiles arrived (or when they cannot be loaded): the shipped examples.
const feeProfiles = ref<FeeProfile[]>(EXAMPLE_IDS.map((id) => ({ id, name: id, is_example: true })))
const feeLabel = (p: FeeProfile) => (p.is_example && EXAMPLE_IDS.includes(p.id) ? t(`wizard.${p.id}`) : t('wizard.feeCustom', { name: p.name }))
const tax = ref<Tax>({ church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' })
const form = ref({ name: '', start_date: '', start_capital: '10000', savings_amount: '0', savings_day: 1,
  dividend_mode: 'reinvest', reinvest_share: '0.5', broker_profile: 'neobroker', instrument: '', satellites: [] as string[], strategy: 'passive', comparison: false })
const wd = ref({ enabled: false, mode: 'fixed', amount: '', rate: '', indexation: '', day: 1, start: '', end: '' })
const MONEY = /^[0-9]+([.][0-9]{1,2})?$/
const DECIMAL = /^[0-9]+([.][0-9]{1,4})?$/
/** Field errors of the withdrawal plan; mirrors `WithdrawalPlan.__post_init__` (sim/config.py). */
const wdErrors = computed<Record<string, string>>(() => {
  const w = wd.value
  const e: Record<string, string> = {}
  if (!w.enabled) return e
  if (w.mode === 'percent') {
    if (!DECIMAL.test(w.rate) || !(Number(w.rate) > 0 && Number(w.rate) <= 100)) e.rate = 'withdrawalRateInvalid'
  } else if (!MONEY.test(w.amount) || !(Number(w.amount) > 0)) e.amount = 'withdrawalAmountInvalid'
  if (w.mode === 'indexed' && (!DECIMAL.test(w.indexation) || Number(w.indexation) > 100)) e.indexation = 'withdrawalIndexationInvalid'
  if (!Number.isInteger(w.day) || w.day < 1 || w.day > 31) e.day = 'withdrawalDayInvalid'
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(w.start)) e.start = 'withdrawalStartInvalid'
  if (w.end && (!/^\d{4}-(0[1-9]|1[0-2])$/.test(w.end) || (e.start === undefined && w.end < w.start))) e.end = 'withdrawalEndInvalid'
  return e
})
const withdrawalConfig = () => {
  const w = wd.value
  if (!w.enabled) return {}
  return { withdrawal: { mode: w.mode, amount: w.mode === 'percent' ? '0' : w.amount, rate: w.mode === 'percent' ? w.rate : null,
    indexation: w.mode === 'indexed' ? w.indexation : null, day: w.day, start: w.start, end: w.end || null } }
}
const showErrors = ref(false)
const perInstrument = ref(false) // savings plans per instrument instead of one amount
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
    portfolios.value = await apiGet<Portfolio[]>('/portfolios')
    const [status, profile] = await Promise.all([apiGet<Status>('/data/status'), apiGet<Tax>('/settings/tax-profile')])
    instruments.value = status.instruments.filter((i) => i.bar_count > 0)
    tax.value = profile
  } catch { error.value = 'loadFailed' }
  try {
    const stored = await apiGet<FeeProfile[]>('/settings/fee-profiles')
    if (Array.isArray(stored) && stored.length) feeProfiles.value = stored
  } catch { /* keep the shipped examples */ }
}
onMounted(load)
async function submit() {
  showErrors.value = true
  if (Object.keys(wdErrors.value).length) return
  if (perInstrument.value && !plansValid(plans.value)) return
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
      await apiSend('POST', '/portfolios', { name, config: {
        instruments: [...new Set([f.instrument, ...satellites, ...(perInstrument.value ? plans.value.map((p) => p.instrument_id) : [])])], start_date: f.start_date, start_capital: f.start_capital,
        ...(perInstrument.value ? { savings_plans: planPayload(plans.value) } : { savings_amount: f.savings_amount, savings_day: f.savings_day }), dividend_mode: f.dividend_mode,
        reinvest_share: f.reinvest_share, broker_profile: f.broker_profile, ...tax.value, ...withdrawalConfig(),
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
    await load()
  } catch (e) {
    rejectedId.value = currencyRejected(e) ?? ''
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
      >
        <RouterLink :to="`/depots/${p.portfolio_id}`">{{ p.name }}</RouterLink>
      </li>
    </ul>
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
        <label class="field">{{ $t('wizard.capital') }}<input
          v-model="form.start_capital"
          type="text"
          inputmode="decimal"
          pattern="[0-9]+([.][0-9]{1,2})?"
          required
        ></label>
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
          <label class="field">{{ $t('wizard.savings') }}<input
            v-model="form.savings_amount"
            type="text"
            inputmode="decimal"
            pattern="[0-9]+([.][0-9]{1,2})?"
            required
          ></label>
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
          <label
            v-if="wd.mode !== 'percent'"
            class="field"
          >{{ $t('wizard.withdrawalAmount') }}<input
            v-model="wd.amount"
            type="text"
            inputmode="decimal"
            :aria-invalid="showErrors && !!wdErrors.amount"
            :aria-describedby="showErrors && wdErrors.amount ? 'wd-amount-error' : undefined"
          ><span
            v-if="showErrors && wdErrors.amount"
            id="wd-amount-error"
            class="error"
            role="alert"
          >{{ $t(`wizard.${wdErrors.amount}`) }}</span></label>
          <label
            v-if="wd.mode === 'percent'"
            class="field"
          >{{ $t('wizard.withdrawalRate') }}<input
            v-model="wd.rate"
            type="text"
            inputmode="decimal"
            :aria-invalid="showErrors && !!wdErrors.rate"
            :aria-describedby="showErrors && wdErrors.rate ? 'wd-rate-error' : undefined"
          ><span
            v-if="showErrors && wdErrors.rate"
            id="wd-rate-error"
            class="error"
            role="alert"
          >{{ $t(`wizard.${wdErrors.rate}`) }}</span></label>
          <label
            v-if="wd.mode === 'indexed'"
            class="field"
          >{{ $t('wizard.withdrawalIndexation') }}<input
            v-model="wd.indexation"
            type="text"
            inputmode="decimal"
            :aria-invalid="showErrors && !!wdErrors.indexation"
            :aria-describedby="showErrors && wdErrors.indexation ? 'wd-indexation-error' : undefined"
          ><span
            v-if="showErrors && wdErrors.indexation"
            id="wd-indexation-error"
            class="error"
            role="alert"
          >{{ $t(`wizard.${wdErrors.indexation}`) }}</span></label>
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
        <label
          v-if="form.dividend_mode === 'split'"
          class="field"
        >{{ $t('wizard.share') }}<input
          v-model="form.reinvest_share"
          type="text"
          inputmode="decimal"
          pattern="(0([.][0-9]{1,2})?|1([.]0{1,2})?)"
          required
        ></label>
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
