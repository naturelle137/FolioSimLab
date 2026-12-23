<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiGet, apiSend } from '@/api/client'
import { waitForRestart, type UpdateStatus } from '@/updateStatus'
import DecimalField from '@/components/DecimalField.vue'
import { decimalInput, reshownDecimal, shownDecimal } from '@/decimal'
import { THEME_SETTINGS, isThemeSetting, setThemeSetting, themeSetting, type ThemeSetting } from '@/theme'
import { LANGUAGES, isLanguage, saveLanguage } from '@/i18n'
import { onboarding, restartOnboarding } from '@/onboarding'
import { lab, setLabEnabled } from '@/lab'

// Decimals travel as strings (never floats); the form keeps them as strings.
interface TaxProfile { church_tax_rate: string; joint: boolean; freistellungsauftrag_share: string }
interface FeeProfile {
  id: string; name: string; flat: string; percent: string; minimum: string; maximum: string | null
  savings_plan_flat: string; savings_plan_percent: string; free_savings_plans: boolean; is_example: boolean
  venue_fee: string; stock_savings_plan_flat: string | null; stock_savings_plan_percent: string | null
  stock_reinvest_flat: string | null; stock_reinvest_percent: string | null
}
type Threshold = { enabled: boolean; threshold: string }
interface WatchRules { year_end: { enabled: boolean }; concentration: Threshold; crisis: Threshold; opportunity: Threshold }
const THRESHOLD_RULES = ['concentration', 'crisis', 'opportunity'] as const
type ThresholdRule = (typeof THRESHOLD_RULES)[number]
interface Storage { data_dir: string; portable: boolean; portable_flag: string }

interface Notify {
  enabled: boolean; chat_id: string; events: string[]; depots: string[] | null; weekly_weekday: number; token_set: boolean
  quiet_pct?: string; stale_days?: number; portfolios?: { id: string; name: string }[]
  last_result: { status: string; message_key?: string } | null
}
const NOTIFY_EVENTS = ['daily_summary', 'weekly_digest', 'new_decision', 'data_problem', 'dividend_corporate_action'] as const

interface LlmSettings { provider: 'none' | 'ollama' | 'llamacpp'; endpoint: string; model: string }
interface LlmModel { id: string; license: string; source_url: string; installed: boolean | null }
interface LlmStatus {
  status: 'not_configured' | 'unreachable' | 'model_missing' | 'ready'
  reason: string | null; allowed_models: LlmModel[]
}

const { t, te, locale } = useI18n()
const langMsg = ref<{ ok: boolean; text: string } | null>(null)
const llm = ref<LlmSettings>({ provider: 'none', endpoint: '', model: '' })
const llmStatus = ref<LlmStatus | null>(null)
const llmMsg = ref<{ ok: boolean; text: string } | null>(null)
const updateCheck = ref(false)
const updateAuto = ref(false)
const updateStatus = ref<UpdateStatus | null>(null)
const rollingBack = ref(false)
const updateMsg = ref<{ ok: boolean; text: string } | null>(null)
const previewKind = ref<'daily' | 'weekly'>('daily')
const previewText = ref('')
const notify = ref<Notify>({ enabled: false, chat_id: '', events: [], depots: null, weekly_weekday: 4, token_set: false, last_result: null, quiet_pct: '1', stale_days: 3, portfolios: [] })
const notifyToken = ref('')
const notifyMsg = ref<{ ok: boolean; text: string } | null>(null)
const tax = ref<TaxProfile>({ church_tax_rate: '0', joint: false, freistellungsauftrag_share: '1' })
const taxMsg = ref<{ ok: boolean; text: string } | null>(null)
const fees = ref<FeeProfile[]>([])
const editing = ref<(FeeProfile & { isNew: boolean }) | null>(null)
const feeMsg = ref<{ ok: boolean; text: string } | null>(null)
const storage = ref<Storage | null>(null)
const loadError = ref(false)
const loaded = ref(false) // forms stay disabled until stored values arrived (no overwrite race)

const FEE_FIELDS = [
  'flat', 'percent', 'minimum', 'maximum', 'venue_fee', 'savings_plan_flat', 'savings_plan_percent',
  'stock_savings_plan_flat', 'stock_savings_plan_percent', 'stock_reinvest_flat', 'stock_reinvest_percent',
] as const
// Unset (null) is a meaning of its own for these: no maximum, or no separate price.
const OPTIONAL_FEE_FIELDS = ['maximum', 'stock_savings_plan_flat', 'stock_savings_plan_percent', 'stock_reinvest_flat', 'stock_reinvest_percent'] as const
// As the backend accepts them (`Money`, `Rate` in api/settings.py).
const FEE_MONEY = { decimals: 4, digits: 8 }
const FEE_RATE = { decimals: 6, max: 1 }
const TAX_SHARE = { decimals: 4, max: 1 }
type FeeField = (typeof FEE_FIELDS)[number]
const isRate = (f: FeeField) => f.endsWith('percent')
const isOptional = (f: FeeField) => (OPTIONAL_FEE_FIELDS as readonly FeeField[]).includes(f)
const feeValue = (p: FeeProfile, f: FeeField) => decimalInput(p[f] ?? '', locale.value, isRate(f) ? FEE_RATE : FEE_MONEY)
function feeError(p: FeeProfile, f: FeeField): string | null {
  if ((isOptional(f) && !p[f]?.trim()) || feeValue(p, f) !== null) return null
  return `decimal.${isRate(f) ? 'feeRate' : 'feeMoney'}${isOptional(f) ? 'Optional' : ''}`
}
const taxShare = () => decimalInput(tax.value.freistellungsauftrag_share, locale.value, TAX_SHARE)
const shownTax = (p: TaxProfile): TaxProfile => ({ ...p, freistellungsauftrag_share: shownDecimal(p.freistellungsauftrag_share, locale.value) })
const rules = ref<WatchRules>({
  year_end: { enabled: true },
  concentration: { enabled: true, threshold: '0.20' },
  crisis: { enabled: true, threshold: '0.20' },
  opportunity: { enabled: true, threshold: '0.15' },
})
const watchPercent = ref<Record<ThresholdRule, string>>({ concentration: '20', crisis: '20', opportunity: '15' })
const watchMsg = ref<{ ok: boolean; text: string } | null>(null)
const showWatchErrors = ref(false)
const WATCH_PERCENT = { decimals: 2, digits: 2, max: 95 }
const WATCH_MIN = 5
// Fraction <-> percent by moving the decimal point in the string: decimals never pass through a float.
function fractionToPercent(fraction: string): string {
  const [whole = '0', part = ''] = fraction.split('.')
  const digits = part.padEnd(4, '0')
  const percent = `${whole}${digits.slice(0, 2)}`.replace(/^0+(?=\d)/, '')
  const rest = digits.slice(2).replace(/0+$/, '')
  return rest ? `${percent}.${rest}` : percent
}
function percentToFraction(percent: string): string {
  const [whole = '0', part = ''] = percent.split('.')
  const n = `${whole}${part.padEnd(2, '0')}`.replace(/^0+(?=\d)/, '').padStart(5, '0')
  return `${n.slice(0, -4)}.${n.slice(-4)}`
}
const watchThreshold = (name: ThresholdRule) => {
  const v = decimalInput(watchPercent.value[name], locale.value, WATCH_PERCENT)
  return v !== null && Number(v) >= WATCH_MIN ? v : null
}
function showRules() {
  for (const name of THRESHOLD_RULES) watchPercent.value[name] = shownDecimal(fractionToPercent(rules.value[name].threshold), locale.value)
}
const showTaxErrors = ref(false)
const showFeeErrors = ref(false)
// Typed and stored values keep their meaning when the language changes on this page.
watch(locale, (to, from) => {
  tax.value.freistellungsauftrag_share = reshownDecimal(tax.value.freistellungsauftrag_share, from, to)
  for (const name of THRESHOLD_RULES) watchPercent.value[name] = reshownDecimal(watchPercent.value[name], from, to)
  const e = editing.value
  if (!e) return
  for (const f of FEE_FIELDS) {
    const text = e[f]
    if (text !== null) e[f] = reshownDecimal(text, from, to)
  }
})

onMounted(async () => {
  try {
    ;[tax.value, fees.value, storage.value, notify.value] = await Promise.all([
      apiGet<TaxProfile>('/settings/tax-profile'),
      apiGet<FeeProfile[]>('/settings/fee-profiles'),
      apiGet<Storage>('/settings/storage'),
      apiGet<Notify>('/notifications'),
    ])
    tax.value = shownTax(tax.value)
    try {
      const stored = await apiGet<WatchRules>('/settings/watch-rules')
      if (stored.year_end && stored.concentration) rules.value = { ...rules.value, ...stored }
      showRules()
    } catch { /* optional: the other settings stay usable */ }
    loaded.value = true
    void loadPreview()
  } catch {
    loadError.value = true
  }
  try {
    // Optional feature: a failure here must not block the core settings.
    ;[llm.value, llmStatus.value] = await Promise.all([apiGet<LlmSettings>('/settings/llm'), apiGet<LlmStatus>('/llm/status')])
  } catch {
    llmStatus.value = null
  }
  try {
    const u = await apiGet<{ enabled: boolean; auto_install: boolean }>('/settings/update-check')
    updateCheck.value = u.enabled
    updateAuto.value = u.auto_install
    updateStatus.value = await apiGet<UpdateStatus>('/update/status')
  } catch {
    /* optional feature; stays off */
  }
})

async function chooseTheme(e: Event) {
  const value = (e.target as HTMLSelectElement).value
  if (!isThemeSetting(value)) return
  setThemeSetting(value) // applies at once; the backend copy lets the desktop window match at start
  try {
    await apiSend<{ theme: ThemeSetting }>('PUT', '/settings/theme', { theme: value })
  } catch {
    /* the local choice stays active */
  }
}

async function changeLanguage(e: Event) {
  const lang = (e.target as HTMLSelectElement).value
  langMsg.value = null
  if (!isLanguage(lang)) return
  try {
    await saveLanguage(locale, lang)
    langMsg.value = { ok: true, text: t('settings.saved') }
  } catch {
    ;(e.target as HTMLSelectElement).value = locale.value // keep the select in step with the UI
    langMsg.value = { ok: false, text: t('settings.saveFailed') }
  }
}

async function rollBack() {
  const prev = updateStatus.value?.previous
  if (!prev || !window.confirm(t('update.rollback.confirm', { version: prev.version }))) return
  updateMsg.value = null
  rollingBack.value = true
  try {
    const st = await apiSend<UpdateStatus>('POST', '/update/rollback')
    if ((await waitForRestart(st.running)) === 'timeout') throw new Error('timeout')
    window.location.reload()
  } catch (e) {
    rollingBack.value = false
    const key = e instanceof ApiError ? e.message : 'update.reconnectFailed'
    updateMsg.value = { ok: false, text: te(key) ? t(key) : t('update.error.unexpected') }
  }
}

async function saveUpdateCheck() {
  updateMsg.value = null
  try {
    const u = await apiSend<{ enabled: boolean; auto_install: boolean }>('PUT', '/settings/update-check', {
      enabled: updateCheck.value,
      auto_install: updateAuto.value,
    })
    updateCheck.value = u.enabled
    updateAuto.value = u.auto_install
    updateMsg.value = { ok: true, text: t('settings.saved') }
  } catch {
    updateMsg.value = { ok: false, text: t('settings.saveFailed') }
  }
}

async function saveTax() {
  taxMsg.value = null
  const share = taxShare()
  showTaxErrors.value = share === null
  if (share === null) return
  try {
    tax.value = shownTax(await apiSend<TaxProfile>('PUT', '/settings/tax-profile', { ...tax.value, freistellungsauftrag_share: share }))
    taxMsg.value = { ok: true, text: t('settings.saved') }
  } catch (e) {
    taxMsg.value = { ok: false, text: e instanceof ApiError && e.status === 422 ? t('settings.invalid') : t('settings.saveFailed') }
  }
}

async function saveWatch() {
  watchMsg.value = null
  const values = THRESHOLD_RULES.map((name) => watchThreshold(name))
  showWatchErrors.value = values.some((v) => v === null)
  if (showWatchErrors.value) return
  const body: Record<string, { enabled: boolean; threshold?: string }> = { year_end: { enabled: rules.value.year_end.enabled } }
  THRESHOLD_RULES.forEach((name, i) => { body[name] = { enabled: rules.value[name].enabled, threshold: percentToFraction(values[i] as string) } })
  try {
    rules.value = await apiSend<WatchRules>('PUT', '/settings/watch-rules', body)
    showRules()
    watchMsg.value = { ok: true, text: t('settings.saved') }
  } catch (e) {
    watchMsg.value = { ok: false, text: e instanceof ApiError && e.status === 422 ? t('settings.invalid') : t('settings.saveFailed') }
  }
}

function notifyError(e: unknown): string {
  const key = e instanceof ApiError ? e.message : ''
  const full = `settings.notify.error.${key.replace('notifications.', '')}`
  return te(full) ? t(full) : t('settings.saveFailed')
}
const notifyDepots = computed({
  get: () => notify.value.depots ?? (notify.value.portfolios ?? []).map(p => p.id),
  set: (ids: string[]) => {
    notify.value.depots = ids.length === (notify.value.portfolios ?? []).length ? null : ids
  },
})
async function saveNotify(removeToken = false) {
  notifyMsg.value = null
  const body: Record<string, unknown> = {
    enabled: notify.value.enabled, chat_id: notify.value.chat_id, events: notify.value.events,
    depots: notify.value.depots, weekly_weekday: notify.value.weekly_weekday,
    quiet_pct: String(notify.value.quiet_pct ?? '1').replace(',', '.'),
    stale_days: Number(notify.value.stale_days ?? 3),
  }
  if (removeToken) body.token = ''
  else if (notifyToken.value) body.token = notifyToken.value
  try {
    notify.value = await apiSend<Notify>('PUT', '/notifications', body)
    notifyToken.value = ''
    notifyMsg.value = { ok: true, text: t('settings.saved') }
    return true
  } catch (e) {
    notifyMsg.value = { ok: false, text: e instanceof ApiError && e.status === 422 ? notifyError(e) : t('settings.saveFailed') }
    return false
  }
}
async function loadPreview() {
  try {
    previewText.value = (await apiGet<{ text: string }>(`/notifications/preview?kind=${previewKind.value}`)).text
  } catch {
    previewText.value = ''
  }
}

async function testNotify() {
  if (!(await saveNotify())) return // the test uses the stored values
  try {
    await apiSend('POST', `/notifications/test?kind=${previewKind.value}`)
    notifyMsg.value = { ok: true, text: t('settings.notify.testSent') }
  } catch (e) {
    notifyMsg.value = { ok: false, text: notifyError(e) }
  }
}

function llmError(key: string): string {
  const full = `settings.llm.error.${key.replace('llm.', '')}`
  return te(full) ? t(full) : t('settings.saveFailed')
}
async function saveLlm() {
  llmMsg.value = null
  try {
    llm.value = await apiSend<LlmSettings>('PUT', '/settings/llm', llm.value)
    llmStatus.value = await apiGet<LlmStatus>('/llm/status')
    llmMsg.value = { ok: true, text: t('settings.saved') }
  } catch (e) {
    llmMsg.value = { ok: false, text: e instanceof ApiError && e.status === 422 ? llmError(e.message) : t('settings.saveFailed') }
  }
}

function edit(p: FeeProfile) {
  feeMsg.value = null
  showFeeErrors.value = false
  const shown = { ...p, isNew: false }
  for (const f of FEE_FIELDS) {
    const stored = p[f]
    if (stored !== null) shown[f] = shownDecimal(stored, locale.value)
  }
  editing.value = shown
}
function addProfile() {
  feeMsg.value = null
  showFeeErrors.value = false
  editing.value = {
    id: '', name: '', flat: '0', percent: '0', minimum: '0', maximum: null,
    savings_plan_flat: '0', savings_plan_percent: '0', free_savings_plans: false, is_example: false, isNew: true,
    venue_fee: '0', stock_savings_plan_flat: null, stock_savings_plan_percent: null, stock_reinvest_flat: null, stock_reinvest_percent: null,
  }
}
function slug(name: string): string {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40)
}
async function saveFee() {
  const e = editing.value
  if (!e) return
  const id = e.isNew ? slug(e.name) : e.id
  if (!id) {
    feeMsg.value = { ok: false, text: t('settings.invalid') }
    return
  }
  showFeeErrors.value = FEE_FIELDS.some((f) => feeError(e, f))
  if (showFeeErrors.value) return
  const body: FeeProfile & { isNew: boolean } = { ...e }
  // Only an optional field can be empty here; it is sent as unset.
  for (const f of FEE_FIELDS) (body as Record<FeeField, string | null>)[f] = feeValue(e, f)
  try {
    const saved = await apiSend<FeeProfile>('PUT', `/settings/fee-profiles/${id}`, body)
    const i = fees.value.findIndex((p) => p.id === saved.id)
    if (i >= 0) fees.value[i] = saved
    else fees.value.push(saved)
    editing.value = null
    feeMsg.value = { ok: true, text: t('settings.saved') }
  } catch (err) {
    feeMsg.value = { ok: false, text: err instanceof ApiError && err.status === 422 ? t('settings.invalid') : t('settings.saveFailed') }
  }
}
</script>

<template>
  <div>
    <section class="card">
      <h1>{{ $t('views.settings.title') }}</h1>
      <p
        v-if="loadError"
        class="error"
        role="alert"
      >
        {{ $t('settings.loadFailed') }}
      </p>
      <p class="muted">
        {{ $t('settings.intro') }}
      </p>
    </section>

    <section
      class="card"
      aria-labelledby="theme-h"
    >
      <h2 id="theme-h">
        {{ $t('settings.theme.title') }}
      </h2>
      <label class="field">
        {{ $t('settings.theme.label') }}
        <select
          data-testid="theme-select"
          :value="themeSetting"
          @change="chooseTheme"
        >
          <option
            v-for="name in THEME_SETTINGS"
            :key="name"
            :value="name"
          >{{ $t(`settings.theme.${name}`) }}</option>
        </select>
      </label>
      <p class="muted">
        {{ $t('settings.theme.hint') }}
      </p>
    </section>

    <section
      class="card"
      aria-labelledby="language-h"
    >
      <h2 id="language-h">
        {{ $t('settings.language.title') }}
      </h2>
      <label class="field">
        {{ $t('settings.language.label') }}
        <select
          data-testid="language-select"
          :value="locale"
          @change="changeLanguage"
        >
          <option
            v-for="l in LANGUAGES"
            :key="l"
            :value="l"
          >{{ $t(`settings.language.${l}`) }}</option>
        </select>
        <span class="muted">{{ $t('settings.language.hint') }}</span>
      </label>
      <p
        v-if="langMsg"
        :class="langMsg.ok ? 'ok' : 'error'"
        role="status"
      >
        {{ langMsg.text }}
      </p>
    </section>

    <section
      class="card"
      aria-labelledby="onboarding-h"
    >
      <h2 id="onboarding-h">
        {{ $t('onboarding.settings.title') }}
      </h2>
      <p class="muted">
        {{ $t(`onboarding.settings.status.${onboarding.status}`) }}
      </p>
      <button
        type="button"
        data-testid="onboarding-restart"
        @click="restartOnboarding"
      >
        {{ $t('onboarding.settings.restart') }}
      </button>
    </section>

    <section
      class="card"
      aria-labelledby="tax-h"
    >
      <h2 id="tax-h">
        {{ $t('settings.tax.title') }}
      </h2>
      <form @submit.prevent="saveTax">
        <fieldset :disabled="!loaded">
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
            :error="showTaxErrors && taxShare() === null ? 'decimal.taxShare' : null"
          >
            <span class="muted">{{ $t('settings.tax.shareHint') }}</span>
          </DecimalField>
          <button
            type="submit"
            class="primary"
          >
            {{ $t('settings.save') }}
          </button>
          <p
            v-if="taxMsg"
            :class="taxMsg.ok ? 'ok' : 'error'"
            role="status"
          >
            {{ taxMsg.text }}
          </p>
        </fieldset>
      </form>
    </section>

    <section
      class="card"
      aria-labelledby="watch-h"
      data-testid="watch-rules"
    >
      <h2 id="watch-h">
        {{ $t('watchRules.title') }}
      </h2>
      <p class="muted">
        {{ $t('watchRules.intro') }}
      </p>
      <form @submit.prevent="saveWatch">
        <fieldset :disabled="!loaded">
          <label class="field check">
            <input
              v-model="rules.year_end.enabled"
              type="checkbox"
            >
            {{ $t('watchRules.yearEnd') }}
          </label>
          <label class="field check">
            <input
              v-model="rules.concentration.enabled"
              type="checkbox"
            >
            {{ $t('watchRules.concentration') }}
          </label>
          <DecimalField
            v-model="watchPercent.concentration"
            :label="$t('watchRules.threshold')"
            :error="showWatchErrors && watchThreshold('concentration') === null ? 'watchRules.invalidThreshold' : null"
            :disabled="!rules.concentration.enabled"
          >
            <span class="muted">{{ $t('watchRules.thresholdHint') }}</span>
          </DecimalField>
          <label class="field check">
            <input
              v-model="rules.crisis.enabled"
              type="checkbox"
            >
            {{ $t('watchRules.crisis') }}
          </label>
          <DecimalField
            v-model="watchPercent.crisis"
            :label="$t('watchRules.crisisThreshold')"
            :error="showWatchErrors && watchThreshold('crisis') === null ? 'watchRules.invalidThreshold' : null"
            :disabled="!rules.crisis.enabled"
          >
            <span class="muted">{{ $t('watchRules.crisisHint') }}</span>
          </DecimalField>
          <label class="field check">
            <input
              v-model="rules.opportunity.enabled"
              type="checkbox"
            >
            {{ $t('watchRules.opportunity') }}
          </label>
          <DecimalField
            v-model="watchPercent.opportunity"
            :label="$t('watchRules.opportunityThreshold')"
            :error="showWatchErrors && watchThreshold('opportunity') === null ? 'watchRules.invalidThreshold' : null"
            :disabled="!rules.opportunity.enabled"
          >
            <span class="muted">{{ $t('watchRules.opportunityHint') }}</span>
          </DecimalField>
          <button
            type="submit"
            class="primary"
          >
            {{ $t('settings.save') }}
          </button>
          <p
            v-if="watchMsg"
            :class="watchMsg.ok ? 'ok' : 'error'"
            role="status"
          >
            {{ watchMsg.text }}
          </p>
        </fieldset>
      </form>
    </section>

    <section
      class="card"
      aria-labelledby="fees-h"
    >
      <h2 id="fees-h">
        {{ $t('settings.fees.title') }}
      </h2>
      <p class="muted">
        {{ $t('settings.fees.exampleNote') }}
      </p>
      <div
        class="table-wrap"
        tabindex="0"
      >
        <table>
          <thead>
            <tr>
              <th>{{ $t('settings.fees.name') }}</th>
              <th class="num">
                {{ $t('settings.fees.flat') }}
              </th>
              <th class="num">
                {{ $t('settings.fees.percent') }}
              </th>
              <th class="num">
                {{ $t('settings.fees.minimum') }}
              </th>
              <th class="num">
                {{ $t('settings.fees.maximum') }}
              </th>
              <th />
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="p in fees"
              :key="p.id"
            >
              <td>
                {{ p.name }}
                <span
                  v-if="p.is_example"
                  class="muted"
                >{{ $t('settings.fees.example') }}</span>
              </td>
              <td class="num">
                {{ p.flat }}
              </td>
              <td class="num">
                {{ p.percent }}
              </td>
              <td class="num">
                {{ p.minimum }}
              </td>
              <td class="num">
                {{ p.maximum ?? '–' }}
              </td>
              <td>
                <button
                  type="button"
                  :aria-label="`${$t('settings.fees.edit')}: ${p.name}`"
                  @click="edit(p)"
                >
                  {{ $t('settings.fees.edit') }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p>
        <button
          type="button"
          @click="addProfile"
        >
          {{ $t('settings.fees.add') }}
        </button>
      </p>
      <p
        v-if="feeMsg"
        :class="feeMsg.ok ? 'ok' : 'error'"
        role="status"
      >
        {{ feeMsg.text }}
      </p>
      <form
        v-if="editing"
        aria-labelledby="fee-form-h"
        @submit.prevent="saveFee"
      >
        <h3 id="fee-form-h">
          {{ editing.isNew ? $t('settings.fees.add') : $t('settings.fees.edit') }}
        </h3>
        <label class="field">
          {{ $t('settings.fees.name') }}
          <input
            v-model="editing.name"
            required
            maxlength="80"
          >
        </label>
        <DecimalField
          v-for="f in FEE_FIELDS"
          :key="f"
          v-model="editing[f]"
          :label="$t(`settings.fees.${f}`)"
          :error="showFeeErrors ? feeError(editing, f) : null"
        />
        <label class="field check">
          <input
            v-model="editing.free_savings_plans"
            type="checkbox"
          >
          {{ $t('settings.fees.free_savings_plans') }}
        </label>
        <button
          type="submit"
          class="primary"
        >
          {{ $t('settings.save') }}
        </button>
        <button
          type="button"
          @click="editing = null"
        >
          {{ $t('settings.cancel') }}
        </button>
      </form>
    </section>

    <section
      class="card"
      aria-labelledby="notify-h"
    >
      <h2 id="notify-h">
        {{ $t('settings.notify.title') }}
      </h2>
      <p class="muted">
        {{ $t('settings.notify.intro') }}
      </p>
      <form @submit.prevent="saveNotify()">
        <fieldset :disabled="!loaded">
          <label class="field check">
            <input
              v-model="notify.enabled"
              type="checkbox"
            >
            {{ $t('settings.notify.enabled') }}
          </label>
          <label class="field">
            {{ $t('settings.notify.token') }}
            <input
              v-model="notifyToken"
              type="password"
              autocomplete="off"
              spellcheck="false"
            >
            <span class="muted">{{ notify.token_set ? $t('settings.notify.tokenSet') : $t('settings.notify.tokenNone') }}</span>
          </label>
          <label class="field">
            {{ $t('settings.notify.chatId') }}
            <input
              v-model="notify.chat_id"
              inputmode="numeric"
              autocomplete="off"
            >
          </label>
          <fieldset class="events">
            <legend>{{ $t('settings.notify.events') }}</legend>
            <label
              v-for="ev in NOTIFY_EVENTS"
              :key="ev"
              class="field check"
            >
              <input
                v-model="notify.events"
                type="checkbox"
                :value="ev"
              >
              {{ $t(`settings.notify.event_${ev}`) }}
            </label>
          </fieldset>
          <label class="field">
            {{ $t('settings.notify.weeklyWeekday') }}
            <select v-model.number="notify.weekly_weekday">
              <option
                v-for="d in [0, 1, 2, 3, 4, 5, 6]"
                :key="d"
                :value="d"
              >{{ $t(`settings.notify.weekday_${d}`) }}</option>
            </select>
          </label>
          <fieldset class="events">
            <legend>{{ $t('settings.notify.preview') }}</legend>
            <label
              v-for="k in (['daily', 'weekly'] as const)"
              :key="k"
              class="field check"
            >
              <input
                v-model="previewKind"
                type="radio"
                name="preview-kind"
                :value="k"
                @change="loadPreview"
              >
              {{ $t(`settings.notify.preview_${k}`) }}
            </label>
            <pre
              v-if="previewText"
              class="preview"
              data-testid="notify-preview"
            >{{ previewText }}</pre>
          </fieldset>
          <fieldset
            v-if="(notify.portfolios ?? []).length"
            class="events"
          >
            <legend>{{ $t('settings.notify.depots') }}</legend>
            <label
              v-for="p in notify.portfolios"
              :key="p.id"
              class="field check"
            >
              <input
                v-model="notifyDepots"
                type="checkbox"
                :value="p.id"
              >
              {{ p.name }}
            </label>
          </fieldset>
          <label class="field">
            {{ $t('settings.notify.quietPct') }}
            <input
              v-model="notify.quiet_pct"
              inputmode="decimal"
              autocomplete="off"
            >
          </label>
          <p class="muted">
            {{ $t('settings.notify.quietPctHint') }}
          </p>
          <label class="field">
            {{ $t('settings.notify.staleDays') }}
            <input
              v-model.number="notify.stale_days"
              type="number"
              min="0"
              max="60"
            >
          </label>
          <p class="muted">
            {{ $t('settings.notify.staleDaysHint') }}
          </p>
          <div class="actions">
            <button
              type="submit"
              class="primary"
            >
              {{ $t('settings.save') }}
            </button>
            <button
              type="button"
              @click="testNotify"
            >
              {{ $t('settings.notify.test') }}
            </button>
            <button
              v-if="notify.token_set"
              type="button"
              @click="saveNotify(true)"
            >
              {{ $t('settings.notify.tokenRemove') }}
            </button>
          </div>
          <p
            v-if="notifyMsg"
            :class="notifyMsg.ok ? 'ok' : 'error'"
            role="status"
          >
            {{ notifyMsg.text }}
          </p>
          <p
            v-if="notify.last_result"
            class="muted"
          >
            {{
              notify.last_result.message_key
                ? $t('settings.notify.lastResultError', { status: $t(`settings.notify.result_${notify.last_result.status}`), error: notifyError(new ApiError(0, notify.last_result.message_key)) })
                : $t('settings.notify.lastResult', { status: $t(`settings.notify.result_${notify.last_result.status}`) })
            }}
          </p>
        </fieldset>
      </form>
    </section>

    <section
      class="card"
      aria-labelledby="llm-h"
    >
      <h2 id="llm-h">
        {{ $t('settings.llm.title') }}
      </h2>
      <p class="muted">
        {{ $t('settings.llm.intro') }}
      </p>
      <form @submit.prevent="saveLlm">
        <fieldset :disabled="!loaded">
          <label class="field">
            {{ $t('settings.llm.provider') }}
            <select v-model="llm.provider">
              <option value="none">{{ $t('settings.llm.providerNone') }}</option>
              <option value="ollama">{{ $t('settings.llm.providerOllama') }}</option>
              <option value="llamacpp">{{ $t('settings.llm.providerLlamacpp') }}</option>
            </select>
          </label>
          <label class="field">
            {{ $t('settings.llm.endpoint') }}
            <input
              v-model="llm.endpoint"
              inputmode="url"
              autocomplete="off"
              spellcheck="false"
              :placeholder="llm.provider === 'llamacpp' ? 'http://127.0.0.1:8080' : 'http://127.0.0.1:11434'"
            >
            <span class="muted">{{ $t('settings.llm.endpointHint') }}</span>
          </label>
          <label class="field">
            {{ $t('settings.llm.model') }}
            <select v-model="llm.model">
              <option value="">{{ $t('settings.llm.modelNone') }}</option>
              <option
                v-for="m in llmStatus?.allowed_models ?? []"
                :key="m.id"
                :value="m.id"
              >
                {{ m.id }}
              </option>
            </select>
          </label>
          <button
            type="submit"
            class="primary"
          >
            {{ $t('settings.save') }}
          </button>
          <p
            v-if="llmMsg"
            :class="llmMsg.ok ? 'ok' : 'error'"
            role="status"
          >
            {{ llmMsg.text }}
          </p>
        </fieldset>
      </form>
      <p
        v-if="llmStatus"
        data-testid="llm-status"
      >
        <strong :class="['llm-state', `llm-${llmStatus.status}`]">{{ $t('settings.llm.statusLine', { state: $t(`settings.llm.state.${llmStatus.status}`) }) }}</strong>
        <span
          v-if="llmStatus.reason"
          class="muted"
        >{{ $t('settings.llm.reasonLine', { reason: llmError(llmStatus.reason) }) }}</span>
      </p>
      <h3>{{ $t('settings.llm.allowedTitle') }}</h3>
      <div
        class="table-wrap"
        tabindex="0"
      >
        <table>
          <thead>
            <tr>
              <th>{{ $t('settings.llm.colModel') }}</th>
              <th>{{ $t('settings.llm.colLicense') }}</th>
              <th>{{ $t('settings.llm.colInstalled') }}</th>
              <th>{{ $t('settings.llm.colSource') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="m in llmStatus?.allowed_models ?? []"
              :key="m.id"
            >
              <td><code>{{ m.id }}</code></td>
              <td>{{ m.license }}</td>
              <td>{{ m.installed === null ? $t('settings.llm.installedUnknown') : m.installed ? $t('settings.llm.installedYes') : $t('settings.llm.installedNo') }}</td>
              <td>
                <a
                  :href="m.source_url"
                  rel="noreferrer noopener"
                  target="_blank"
                >{{ m.source_url.replace('https://', '') }}</a>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="muted">
        {{ $t('settings.llm.pullHint') }}
      </p>
    </section>

    <section
      class="card"
      aria-labelledby="lab-h"
    >
      <h2 id="lab-h">
        {{ $t('lab.title') }}
      </h2>
      <p class="muted">
        {{ $t('lab.intro') }}
      </p>
      <label class="field check">
        <input
          type="checkbox"
          :checked="lab.enabled"
          data-testid="lab-toggle"
          @change="setLabEnabled(($event.target as HTMLInputElement).checked)"
        >
        {{ $t('lab.enabled') }}
      </label>
    </section>

    <section
      class="card"
      aria-labelledby="update-h"
    >
      <h2 id="update-h">
        {{ $t('update.title') }}
      </h2>
      <p class="muted">
        {{ $t('update.intro') }}
      </p>
      <form @submit.prevent="saveUpdateCheck">
        <fieldset :disabled="!loaded">
          <label class="field check">
            <input
              v-model="updateCheck"
              type="checkbox"
            >
            {{ $t('update.enabled') }}
          </label>
          <label class="field check">
            <input
              v-model="updateAuto"
              type="checkbox"
              :disabled="!updateCheck"
            >
            {{ $t('update.auto') }}
          </label>
          <button
            type="submit"
            class="primary"
          >
            {{ $t('settings.save') }}
          </button>
          <p
            v-if="updateMsg"
            :class="updateMsg.ok ? 'ok' : 'error'"
            role="status"
          >
            {{ updateMsg.text }}
          </p>
        </fieldset>
      </form>
      <p
        v-if="updateStatus"
        class="muted"
        data-testid="update-running"
      >
        {{ $t('update.running', { version: updateStatus.running }) }}
      </p>
      <div
        v-if="updateStatus?.previous"
        data-testid="update-rollback"
      >
        <h3>{{ $t('update.rollback.title') }}</h3>
        <p class="muted">
          {{ $t('update.rollback.text', { version: updateStatus.previous.version }) }}
        </p>
        <button
          type="button"
          :disabled="rollingBack"
          @click="rollBack"
        >
          {{ $t('update.rollback.button') }}
        </button>
      </div>
    </section>

    <section
      v-if="storage"
      class="card"
      aria-labelledby="storage-h"
    >
      <h2 id="storage-h">
        {{ $t('settings.storage.title') }}
      </h2>
      <dl>
        <dt>{{ $t('settings.storage.dataDir') }}</dt>
        <dd><code>{{ storage.data_dir }}</code></dd>
      </dl>
      <p>
        {{ storage.portable ? $t('settings.storage.portableOn') : $t('settings.storage.portableOff', { flag: storage.portable_flag }) }}
      </p>
    </section>
  </div>
</template>

<style scoped>
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}
.events {
  margin: 0 0 var(--space-3);
}
.preview {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: var(--space-2) 0 0;
  font-family: inherit;
}
.llm-state {
  margin-right: var(--space-2);
}
.llm-ready {
  color: var(--color-positive);
}
.llm-model_missing,
.llm-not_configured {
  color: var(--color-warning);
}
.llm-unreachable {
  color: var(--color-negative);
}
dt {
  font-weight: var(--font-weight-bold);
}
dd {
  margin: 0 0 var(--space-3);
  overflow-wrap: anywhere;
}
</style>
