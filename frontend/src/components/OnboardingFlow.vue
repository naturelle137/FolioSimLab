<script setup lang="ts">
import BrandLogo from '@/components/BrandLogo.vue'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import DecimalField from '@/components/DecimalField.vue'
import { decimalInput, shownDecimal } from '@/decimal'
import InstrumentOptions from '@/components/InstrumentOptions.vue'
import OpeningPositions from '@/components/OpeningPositions.vue'
import { openingConfig, openingErrors, openingRow } from '@/opening'
import { ApiError, apiGet, apiSend } from '@/api/client'
import { LANGUAGES, isLanguage, saveLanguage } from '@/i18n'
import { THEMES, isTheme, saveTheme } from '@/theme'
import { useDialog } from '@/a11y'
import { canSimulate, currencyRejected, type Instrument } from '@/instruments'
import { ONBOARDING_STEPS, finishOnboarding, goToStep, onboarding, skipOnboarding } from '@/onboarding'

interface Tax { church_tax_rate: string; joint: boolean; freistellungsauftrag_share: string }
interface Update { state: string; total: number; done: number; current: string | null; errors: { subject: string; message_key: string; detail: string }[] }

const { t, te, locale } = useI18n()
const router = useRouter()
const heading = ref<HTMLElement | null>(null)
const dialog = ref<HTMLElement | null>(null)
useDialog(() => onboarding.open, dialog, () => void skipOnboarding())
const index = computed(() => ONBOARDING_STEPS.indexOf(onboarding.step))
const busy = ref(false)
const taxLoaded = ref(false) // the form stays disabled until stored values arrived (no overwrite race)
const msg = ref<{ ok: boolean; text: string } | null>(null)

const theme = ref<string>(document.documentElement.getAttribute('data-theme') ?? 'light')
const tax = ref<Tax>({ church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' })
const instruments = ref<Instrument[]>([])
const allInstruments = ref<Instrument[]>([]) // also those without prices: opening positions name them by ISIN
/** First depot: a simulation, or an existing (real) depot taken over from its positions. */
const mode = ref<'simulation' | 'takeover'>('simulation')
const opening = ref([openingRow()])
const takeover = computed(() => mode.value === 'takeover')
// A taken-over depot brings its value along: the extra cash may stay empty (0).
watch(mode, (m) => { if (m === 'takeover' && !form.value.start_capital) form.value.start_capital = '0' })
const update = ref<Update>({ state: 'idle', total: 0, done: 0, current: null, errors: [] })
const form = ref({ name: '', instrument: '', start_date: '', start_capital: '', savings_amount: '0' })
const CASH = { decimals: 2 }
const TAX_SHARE = { decimals: 4, max: 1 }
const showErrors = ref(false)
const cash = (text: string) => decimalInput(text, locale.value, CASH)
const taxShare = () => decimalInput(tax.value.freistellungsauftrag_share, locale.value, TAX_SHARE)
const shownTax = (p: Tax): Tax => ({ ...p, freistellungsauftrag_share: shownDecimal(p.freistellungsauftrag_share, locale.value) })
let timer: ReturnType<typeof setTimeout> | undefined

const choosable = computed(() => instruments.value.some(canSimulate))
const blocked = computed(() => instruments.value.some((i) => !canSimulate(i)))
const running = computed(() => update.value.state === 'running')
const msgText = (key: string, detail: string) => (te(`errors.${key}`) ? t(`errors.${key}`) : detail)

async function loadData() {
  try {
    allInstruments.value = (await apiGet<{ instruments: Instrument[] }>('/data/status')).instruments
    instruments.value = allInstruments.value.filter((i) => i.bar_count > 0)
  } catch {
    msg.value = { ok: false, text: t('data.loadFailed') }
  }
}
async function poll() {
  try {
    update.value = await apiGet<Update>('/data/update')
  } catch {
    msg.value = { ok: false, text: t('data.loadFailed') }
    return
  }
  if (update.value.state === 'running') timer = setTimeout(poll, 500)
  else await loadData()
}
async function fetchData() {
  msg.value = null
  try {
    update.value = await apiSend<Update>('POST', '/data/update')
  } catch {
    /* 409: an update is already running; just follow it */
  }
  await poll()
}

async function enter() {
  msg.value = null
  showErrors.value = false
  if (onboarding.step === 'tax') {
    taxLoaded.value = false
    try {
      tax.value = shownTax(await apiGet<Tax>('/settings/tax-profile'))
      taxLoaded.value = true
    } catch {
      msg.value = { ok: false, text: t('settings.loadFailed') }
    }
  } else if (onboarding.step === 'data' || onboarding.step === 'portfolio') {
    await loadData()
    if (onboarding.step === 'data') await poll() // pick up an update that is already running
  }
  await nextTick()
  heading.value?.focus()
}
watch(() => [onboarding.open, onboarding.step], () => { if (onboarding.open) void enter() })
onMounted(() => { if (onboarding.open) void enter() })
onUnmounted(() => clearTimeout(timer))

async function changeLanguage(e: Event) {
  const lang = (e.target as HTMLSelectElement).value
  if (!isLanguage(lang)) return
  msg.value = null
  try {
    await saveLanguage(locale, lang)
  } catch {
    ;(e.target as HTMLSelectElement).value = locale.value
    msg.value = { ok: false, text: t('settings.saveFailed') }
  }
}
async function changeTheme(e: Event) {
  const name = (e.target as HTMLSelectElement).value
  if (!isTheme(name)) return
  msg.value = null
  try {
    await saveTheme(name)
    theme.value = name
  } catch {
    ;(e.target as HTMLSelectElement).value = theme.value
    msg.value = { ok: false, text: t('settings.saveFailed') }
  }
}

async function saveTax(): Promise<boolean> {
  const share = taxShare()
  showErrors.value = share === null
  if (share === null) return false
  try {
    tax.value = shownTax(await apiSend<Tax>('PUT', '/settings/tax-profile', { ...tax.value, freistellungsauftrag_share: share }))
    return true
  } catch (e) {
    msg.value = { ok: false, text: e instanceof ApiError && e.status === 422 ? t('settings.invalid') : t('settings.saveFailed') }
    return false
  }
}

async function createPortfolio(): Promise<boolean> {
  const f = form.value
  const capital = cash(f.start_capital)
  const savings = cash(f.savings_amount)
  const rowsInvalid = takeover.value && openingErrors(opening.value, allInstruments.value.filter(canSimulate), f.start_date, locale.value).some((e) => Object.keys(e).length)
  showErrors.value = capital === null || savings === null || rowsInvalid
  if (showErrors.value) return false
  try {
    const taxNow = await apiGet<Tax>('/settings/tax-profile')
    const { portfolio_id } = await apiSend<{ portfolio_id: string }>('POST', '/portfolios', {
      name: f.name,
      kind: takeover.value ? 'real' : 'simulation',
      config: {
        instruments: takeover.value ? [] : [f.instrument], start_date: f.start_date, start_capital: capital,
        savings_amount: savings, savings_day: 1, broker_profile: 'neobroker', ...taxNow,
        ...(takeover.value
          ? { opening_positions: openingConfig(opening.value, locale.value), strategy: { kind: 'hold' } }
          : { strategy: { kind: 'passive', instrument: f.instrument } }),
      },
    })
    await finishOnboarding()
    await router.push(`/depots/${portfolio_id}`)
    return true
  } catch (e) {
    const rejected = currencyRejected(e)
    if (rejected) {
      msg.value = { ok: false, text: t('instrument.rejected', { id: rejected }) }
      return false
    }
    msg.value = { ok: false, text: e instanceof ApiError && e.status === 422 ? t('onboarding.portfolio.invalid') : t('onboarding.portfolio.failed') }
    return false
  }
}

async function next() {
  busy.value = true
  msg.value = null
  try {
    if (onboarding.step === 'tax' && !(await saveTax())) return
    if (onboarding.step === 'portfolio') {
      await createPortfolio()
      return
    }
    await goToStep(ONBOARDING_STEPS[index.value + 1])
  } finally {
    busy.value = false
  }
}
function onNext() {
  const f = document.getElementById('onboarding-form') as HTMLFormElement | null
  if (f) f.requestSubmit() // runs the browser's field validation first
  else void next()
}
async function back() {
  msg.value = null
  if (index.value > 0) await goToStep(ONBOARDING_STEPS[index.value - 1])
}
</script>

<template>
  <div
    v-if="onboarding.open"
    class="backdrop"
  >
    <div
      ref="dialog"
      class="dialog"
      role="dialog"
      aria-modal="true"
      aria-labelledby="onboarding-title"
      data-testid="onboarding"
    >
      <p
        class="muted progress"
        data-testid="onboarding-progress"
      >
        {{ $t('onboarding.progress', { current: index + 1, total: ONBOARDING_STEPS.length }) }}
      </p>
      <BrandLogo
        v-if="onboarding.step === 'welcome'"
        kind="lockup"
      />
      <h2
        id="onboarding-title"
        ref="heading"
        tabindex="-1"
      >
        {{ $t(`onboarding.${onboarding.step}.title`) }}
      </h2>
      <p>{{ $t(`onboarding.${onboarding.step}.intro`) }}</p>

      <template v-if="onboarding.step === 'welcome'">
        <label class="field">
          {{ $t('settings.language.label') }}
          <select
            data-testid="onboarding-language"
            :value="locale"
            @change="changeLanguage"
          >
            <option
              v-for="l in LANGUAGES"
              :key="l"
              :value="l"
            >{{ $t(`settings.language.${l}`) }}</option>
          </select>
        </label>
        <label class="field">
          {{ $t('onboarding.welcome.theme') }}
          <select
            data-testid="onboarding-theme"
            :value="theme"
            @change="changeTheme"
          >
            <option
              v-for="n in THEMES"
              :key="n"
              :value="n"
            >{{ $t(`onboarding.welcome.themes.${n}`) }}</option>
          </select>
        </label>
      </template>

      <form
        v-else-if="onboarding.step === 'tax'"
        id="onboarding-form"
        @submit.prevent="next"
      >
        <fieldset :disabled="!taxLoaded">
          <p class="field">
            <span>{{ $t('onboarding.tax.currency') }}</span>
            <strong>{{ $t('onboarding.tax.currencyValue') }}</strong>
            <span class="muted">{{ $t('onboarding.tax.currencyHint') }}</span>
          </p>
          <label class="field">
            {{ $t('settings.tax.churchTax') }}
            <select v-model="tax.church_tax_rate">
              <option value="0">{{ $t('settings.tax.churchNone') }}</option>
              <option value="0.08">{{ $t('settings.tax.church8') }}</option>
              <option value="0.09">{{ $t('settings.tax.church9') }}</option>
            </select>
          </label>
          <label class="field check">
            <input
              v-model="tax.joint"
              type="checkbox"
            >
            {{ $t('settings.tax.joint') }}
          </label>
          <DecimalField
            v-model="tax.freistellungsauftrag_share"
            :label="$t('settings.tax.share')"
            :error="showErrors && taxShare() === null ? 'decimal.taxShare' : null"
          >
            <span class="muted">{{ $t('settings.tax.shareHint') }}</span>
          </DecimalField>
        </fieldset>
      </form>

      <template v-else-if="onboarding.step === 'data'">
        <p class="muted">
          {{ $t('onboarding.data.own') }}
        </p>
        <button
          type="button"
          class="primary"
          data-testid="onboarding-fetch"
          :disabled="running"
          @click="fetchData"
        >
          {{ $t('data.update') }}
        </button>
        <div
          v-if="running || update.state === 'done'"
          class="status"
          role="status"
        >
          <progress
            :max="Math.max(update.total, 1)"
            :value="update.done"
            :aria-label="$t('data.progress')"
          />
          <span>{{ running ? $t('data.running', { done: update.done, total: update.total, current: update.current ?? '–' }) : $t('data.finished', { done: update.done, total: update.total }) }}</span>
        </div>
        <ul
          v-if="update.errors.length"
          class="error"
        >
          <li
            v-for="(e, i) in update.errors"
            :key="i"
          >
            {{ `${e.subject}: ${msgText(e.message_key, e.detail)}` }}
          </li>
        </ul>
        <p
          :class="instruments.length ? 'ok' : 'muted'"
          data-testid="onboarding-data-count"
        >
          {{ instruments.length ? $t('onboarding.data.available', { n: instruments.length }) : $t('onboarding.data.none') }}
        </p>
      </template>

      <form
        v-else
        id="onboarding-form"
        @submit.prevent="next"
      >
        <p
          v-if="!choosable"
          class="muted"
          data-testid="no-choice"
        >
          {{ instruments.length ? $t('instrument.onlyForeign') : $t('wizard.noData') }}
          <button
            type="button"
            @click="goToStep('data')"
          >
            {{ $t('onboarding.portfolio.toData') }}
          </button>
        </p>
        <fieldset
          v-else
          :disabled="busy"
        >
          <fieldset
            class="mode"
            data-testid="onboarding-mode"
          >
            <legend>{{ $t('onboarding.portfolio.modeLabel') }}</legend>
            <label class="check"><input
              v-model="mode"
              type="radio"
              value="simulation"
              data-testid="mode-simulation"
            >{{ $t('onboarding.portfolio.modeSimulation') }}</label>
            <label class="check"><input
              v-model="mode"
              type="radio"
              value="takeover"
              data-testid="mode-takeover"
            >{{ $t('onboarding.portfolio.modeTakeover') }}</label>
            <p class="muted">
              {{ $t(takeover ? 'onboarding.portfolio.takeoverNote' : 'onboarding.portfolio.simulationNote') }}
            </p>
          </fieldset>
          <label class="field">{{ $t('wizard.name') }}<input
            v-model.trim="form.name"
            required
            maxlength="80"
          ></label>
          <label
            v-if="!takeover"
            class="field"
          >{{ $t('wizard.instrument') }}<select
            v-model="form.instrument"
            :aria-describedby="blocked ? 'currency-hint' : undefined"
            data-testid="instrument-select"
            :required="!takeover"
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
          <OpeningPositions
            v-if="takeover"
            v-model="opening"
            :instruments="allInstruments"
            :start-date="form.start_date"
            :show-errors="showErrors"
          />
          <DecimalField
            v-model="form.start_capital"
            :label="$t(takeover ? 'opening.cash' : 'onboarding.portfolio.deposit')"
            :error="showErrors && cash(form.start_capital) === null ? 'decimal.cash' : null"
            aria-required="true"
          >
            <span class="muted">{{ $t('onboarding.portfolio.depositHint') }}</span>
          </DecimalField>
          <DecimalField
            v-model="form.savings_amount"
            :label="$t('wizard.savings')"
            :error="showErrors && cash(form.savings_amount) === null ? 'decimal.cash' : null"
            aria-required="true"
          />
          <p class="muted">
            {{ $t(takeover ? 'onboarding.portfolio.noteTakeover' : 'onboarding.portfolio.note') }}
          </p>
        </fieldset>
      </form>

      <p
        v-if="msg"
        :class="msg.ok ? 'ok' : 'error'"
        role="alert"
      >
        {{ msg.text }}
      </p>

      <div class="actions">
        <button
          type="button"
          data-testid="onboarding-skip"
          @click="skipOnboarding"
        >
          {{ $t('onboarding.skip') }}
        </button>
        <span class="spacer" />
        <button
          v-if="index > 0"
          type="button"
          data-testid="onboarding-back"
          :disabled="busy"
          @click="back"
        >
          {{ $t('onboarding.back') }}
        </button>
        <button
          type="button"
          class="primary"
          data-testid="onboarding-next"
          :disabled="busy || (onboarding.step === 'portfolio' && !choosable)"
          @click="onNext"
        >
          {{ onboarding.step === 'portfolio' ? $t('onboarding.finish') : $t('onboarding.next') }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mode { border: 0; padding: 0; margin: 0 0 var(--space-3); }
.mode .check { display: block; margin-bottom: var(--space-2); }
.backdrop {
  position: fixed;
  inset: 0;
  z-index: 9;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-4);
  background: color-mix(in srgb, var(--color-nav-bg) 70%, transparent);
}
.dialog {
  box-sizing: border-box;
  width: 100%;
  max-width: 36rem;
  max-height: 100%;
  overflow: auto;
  padding: var(--space-6);
  background: var(--color-surface);
  border-radius: var(--radius-lg);
  box-shadow: var(--elevation-2);
}
h2 {
  margin: 0 0 var(--space-3);
  font-size: var(--font-size-lg);
}
h2:focus {
  outline: none;
}
.progress {
  margin: 0 0 var(--space-1);
  font-size: var(--font-size-sm);
}
fieldset {
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
}
.status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-3);
  margin-top: var(--space-3);
}
progress {
  accent-color: var(--color-primary);
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  margin-top: var(--space-4);
}
.spacer {
  flex: 1;
}
</style>
