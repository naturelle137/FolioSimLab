<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiGet, apiSend } from '@/api/client'
import OnboardingHint from '@/components/OnboardingHint.vue'

interface Portfolio { portfolio_id: string; name: string }
interface Instrument { instrument_id: string; name: string; bar_count: number }
interface Status { instruments: Instrument[] }
interface Tax { church_tax_rate: string; joint: boolean; freistellungsauftrag_share: string }
const { t } = useI18n()
const props = defineProps<{ section: 'overview' | 'portfolios' }>()
const portfolios = ref<Portfolio[]>([])
const instruments = ref<Instrument[]>([])
const tax = ref<Tax>({ church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' })
const form = ref({ name: '', start_date: '', start_capital: '10000', savings_amount: '0', savings_day: 1,
  dividend_mode: 'reinvest', reinvest_share: '0.5', broker_profile: 'neobroker', instrument: '', satellites: [] as string[], strategy: 'passive', comparison: false })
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
}
onMounted(load)
async function submit() {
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
        instruments: [f.instrument, ...satellites], start_date: f.start_date, start_capital: f.start_capital,
        savings_amount: f.savings_amount, savings_day: f.savings_day, dividend_mode: f.dividend_mode,
        reinvest_share: f.reinvest_share, broker_profile: f.broker_profile, ...tax.value,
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
  } catch { error.value = 'saveFailed' }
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
      {{ $t(`wizard.${error}`) }}
    </p>
    <template v-if="!portfolios.length">
      <p>{{ $t('wizard.empty') }}</p>
      <OnboardingHint :step="instruments.length ? 'portfolio' : 'data'" />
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
    <p v-if="!instruments.length">
      {{ $t('wizard.noData') }} <RouterLink to="/daten">{{ $t('nav.data') }}</RouterLink>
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
          required
        ><option
          disabled
          value=""
        >{{ $t('wizard.choose') }}</option><option
          v-for="i in instruments"
          :key="i.instrument_id"
          :value="i.instrument_id"
        >{{ `${i.name} (${i.instrument_id})` }}</option></select></label>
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
        <label class="field">{{ $t('wizard.broker') }}<select v-model="form.broker_profile"><option value="neobroker">{{ $t('wizard.neobroker') }}</option><option value="direktbank">{{ $t('wizard.direktbank') }}</option><option value="filialbank">{{ $t('wizard.filialbank') }}</option></select></label>
        <p>{{ $t('wizard.feeNote') }}</p>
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
          multiple
          required
        ><option
          v-for="i in instruments.filter((item) => item.instrument_id !== form.instrument)"
          :key="i.instrument_id"
          :value="i.instrument_id"
        >{{ `${i.name} (${i.instrument_id})` }}</option></select></label>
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
