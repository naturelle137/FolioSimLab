<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiGet, apiSend, ApiError } from '@/api/client'
import SavingsPlanEditor from '@/components/SavingsPlanEditor.vue'
import { useFormat } from '@/i18n/format'
import { currencyRejected, type Instrument } from '@/instruments'
import { monthText, planPayload, planRow, plansValid, planState, type PlanRow, type SavingsPlan } from '@/savingsPlans'

interface Version { version: number; effective_from: string; reason: string; plans: (SavingsPlan & { id: string })[] }
interface Plans { savings_amount: string; savings_day: number; versions: Version[] }

/** `lastDay`: the last simulated day; the states refer to its month. */
const props = defineProps<{ portfolioId: string; lastDay: string | null; startDate: string }>()
const emit = defineEmits<{ changed: [] }>()
const { t, locale } = useI18n()
const { number, day } = useFormat()
const data = ref<Plans | null>(null)
const instruments = ref<Instrument[]>([])
const rows = ref<PlanRow[] | null>(null) // null: not editing
const reason = ref('')
const showErrors = ref(false)
const failed = ref(false)
const errorText = ref('')
const saved = ref(false)
const saving = ref(false)
const url = () => `/portfolios/${props.portfolioId}/savings-plans`
const current = computed(() => data.value?.versions.at(-1))
const month = computed(() => (props.lastDay ?? props.startDate).slice(0, 7))
const money = (v: string) => number(v, { style: 'currency', currency: 'EUR' })
const period = (p: SavingsPlan) => p.end
  ? t('savingsPlans.period', { start: monthText(p.start), end: monthText(p.end) })
  : t('savingsPlans.periodOpen', { start: monthText(p.start) })
const pause = (p: SavingsPlan) => {
  if (!p.pause_start) return ''
  return p.pause_end
    ? t('savingsPlans.pause', { start: monthText(p.pause_start), end: monthText(p.pause_end) })
    : t('savingsPlans.pauseOpen', { start: monthText(p.pause_start) })
}
const summary = (p: SavingsPlan) => [
  t('savingsPlans.summary', { instrument: p.instrument_id, amount: money(p.amount), day: p.day }), period(p), pause(p),
].filter(Boolean).join('; ')

async function load() {
  failed.value = false
  try { data.value = await apiGet<Plans>(url()) } catch { failed.value = true }
}
async function edit() {
  errorText.value = ''
  saved.value = false
  showErrors.value = false
  reason.value = ''
  try {
    const status = await apiGet<{ instruments: Instrument[] }>('/data/status')
    instruments.value = status.instruments.filter((i) => i.bar_count > 0)
    rows.value = (current.value?.plans ?? []).map((p) => planRow(p, locale.value))
  } catch { failed.value = true }
}
function rejection(e: unknown): string {
  const id = currencyRejected(e)
  if (id) return t('instrument.rejected', { id })
  const [key, iid] = e instanceof ApiError ? e.message.split(':') : ['']
  if (key === 'sim.savings_plan_legacy_currency') return t('savingsPlans.legacyCurrency', { id: iid })
  if (key === 'sim.config_unchanged') return t('savingsPlans.unchanged')
  return key === 'sim.job_running' ? t('savingsPlans.running') : t('savingsPlans.saveFailed')
}
async function submit() {
  if (!rows.value) return
  showErrors.value = true
  errorText.value = ''
  if (!plansValid(rows.value, locale.value) || !reason.value) return
  saving.value = true
  try {
    await apiSend('POST', url(), { reason: reason.value, plans: planPayload(rows.value, locale.value) })
    rows.value = null
    saved.value = true
    await load()
    emit('changed')
  } catch (e) { errorText.value = rejection(e) }
  saving.value = false
}
watch(() => props.portfolioId, () => { rows.value = null; saved.value = false; void load() })
onMounted(load)
</script>

<template>
  <section
    class="card"
    data-testid="savings-plans"
  >
    <h2>{{ $t('savingsPlans.title') }}</h2>
    <p
      v-if="failed"
      class="error"
    >
      {{ $t('savingsPlans.loadFailed') }}
    </p>
    <template v-if="data">
      <p v-if="!current">
        {{ Number(data.savings_amount) > 0 ? $t('savingsPlans.undivided', { amount: money(data.savings_amount), day: data.savings_day }) : $t('savingsPlans.none') }}
      </p>
      <p v-else-if="!current.plans.length">
        {{ $t('savingsPlans.none') }}
      </p>
      <ul
        v-else
        class="plan-list"
      >
        <li
          v-for="p in current.plans"
          :key="p.id"
          data-testid="plan"
        >
          <strong>{{ $t('savingsPlans.number', { id: p.id }) }}</strong>{{ ' ' }}<span class="state">{{ $t(`savingsPlans.states.${planState(p, month)}`) }}</span>
          <br>{{ summary(p) }}
        </li>
      </ul>
      <p
        v-if="current"
        class="muted"
      >
        {{ $t('savingsPlans.since', { version: current.version, date: day(current.effective_from) }) }}
      </p>
      <details v-if="data.versions.length > 1">
        <summary>{{ $t('savingsPlans.history') }}</summary>
        <ol class="plan-list">
          <li
            v-for="v in data.versions"
            :key="v.version"
          >
            {{ $t('savingsPlans.versionLine', { version: v.version, date: day(v.effective_from), reason: v.version === 1 && v.reason === 'initial' ? $t('savingsPlans.initial') : v.reason }) }}
            <ul>
              <li
                v-for="p in v.plans"
                :key="p.id"
              >
                {{ $t('savingsPlans.number', { id: p.id }) }} {{ summary(p) }}
              </li>
              <li v-if="!v.plans.length">
                {{ $t('savingsPlans.none') }}
              </li>
            </ul>
          </li>
        </ol>
      </details>
      <p
        v-if="saved"
        class="ok"
        role="status"
      >
        {{ $t('savingsPlans.saved') }}
      </p>
      <button
        v-if="!rows"
        type="button"
        @click="edit"
      >
        {{ $t('savingsPlans.edit') }}
      </button>
      <form
        v-else
        novalidate
        @submit.prevent="submit"
      >
        <p>{{ $t(current ? 'savingsPlans.versionNote' : 'savingsPlans.replaceNote') }}</p>
        <SavingsPlanEditor
          v-model="rows"
          :instruments="instruments"
          :show-errors="showErrors"
          :start-month="month"
        />
        <label class="field">{{ $t('savingsPlans.reason') }}<input
          v-model.trim="reason"
          maxlength="200"
          required
          :aria-invalid="showErrors && !reason"
        ><span
          v-if="showErrors && !reason"
          class="error"
          role="alert"
        >{{ $t('savingsPlans.errors.reason') }}</span></label>
        <p
          v-if="errorText"
          class="error"
          role="alert"
        >
          {{ errorText }}
        </p>
        <button
          type="submit"
          class="primary"
          :disabled="saving"
        >
          {{ $t('savingsPlans.save') }}
        </button>
        <button
          type="button"
          @click="rows = null"
        >
          {{ $t('settings.cancel') }}
        </button>
      </form>
    </template>
  </section>
</template>

<style scoped>
.plan-list { padding-left: var(--space-6); overflow-wrap: anywhere; }
.plan-list > li { margin-bottom: var(--space-2); }
.state { border: 1px solid var(--color-border); border-radius: var(--radius-sm); padding: 0 var(--space-1); white-space: nowrap; }
</style>
