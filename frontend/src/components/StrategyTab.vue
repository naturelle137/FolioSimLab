<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiGet, apiSend, ApiError } from '@/api/client'
import DecimalField from '@/components/DecimalField.vue'
import { decimalInput, shownDecimal } from '@/decimal'
import { useFormat } from '@/i18n/format'

interface Version { version: number; effective_from: string; created_at: string; reason: string; strategy: Record<string, unknown>; guardrails: Record<string, string | null> }
interface Change { section: string; key: string; old: unknown; new: unknown }
const GUARDRAILS = ['max_position_weight', 'max_single_stock_weight', 'max_direct_stock_allocation', 'min_cash_weight', 'max_monthly_turnover'] as const

const props = defineProps<{ portfolioId: string; dividendMode?: string }>()
const emit = defineEmits<{ changed: [] }>()
const { t, te, locale } = useI18n()
const versions = ref<Version[]>([])
const changes = ref<Record<number, Change[]>>({})
const strategyText = ref('')
const guards = ref<Record<string, string>>({})
// Versioned with the guardrails; only a portfolio that reinvests dividends has it (empty: none).
const REINVEST_MIN = 'reinvest_min_amount'
const hasReinvestMin = () => props.dividendMode === 'reinvest'
const reinvestMin = ref('')
const reinvestMinRule = { decimals: 2, zero: false, digits: 11 }
const reinvestMinValue = () => decimalInput(reinvestMin.value, locale.value, reinvestMinRule)
const reinvestMinError = () => hasReinvestMin() && reinvestMin.value.trim() && reinvestMinValue() === null ? 'decimal.amountOptional' : null
const reason = ref('')
const failed = ref(false)
const errorKey = ref('')
const errorName = ref('') // the instrument or parameter a rejection is about
const saved = ref(false)
const current = () => versions.value[versions.value.length - 1]
const showErrors = ref(false)
// Guardrails are optional (empty: unset); the backend checks their range. Only the cash floor may be 0.
const guardRule = (g: string) => ({ decimals: 28, zero: g === 'min_cash_weight' })
const guardValue = (g: string) => decimalInput(guards.value[g] ?? '', locale.value, guardRule(g))
const guardError = (g: string) => {
  if (!guards.value[g]?.trim() || guardValue(g) !== null) return null
  return g === 'min_cash_weight' ? 'decimal.floor' : 'decimal.weight'
}
const { day } = useFormat()
const show = (v: unknown) => v == null ? t('strategyConfig.unset') : typeof v === 'object' ? JSON.stringify(v) : String(v)
const keyLabel = (c: Change) => te(`strategyConfig.params.${c.key}`) ? t(`strategyConfig.params.${c.key}`) : c.key
const apiBase = () => `/portfolios/${props.portfolioId}/strategy-versions`
function reset() {
  const v = current()
  if (!v) return
  // the YAML input requires "version"; portfolios created by the forms store none (it means 1)
  strategyText.value = JSON.stringify({ version: 1, ...v.strategy }, null, 2)
  guards.value = Object.fromEntries(GUARDRAILS.map(k => [k, shownDecimal(v.guardrails[k] ?? '', locale.value)]))
  reinvestMin.value = shownDecimal(v.guardrails[REINVEST_MIN] ?? '', locale.value)
}
async function load() {
  failed.value = false
  try {
    versions.value = await apiGet<Version[]>(apiBase())
    const diffs = await Promise.all(versions.value.filter(v => v.version > 1).map(async v => [v.version, await apiGet<Change[]>(`${apiBase()}/diff?to=${v.version}`)] as const))
    changes.value = Object.fromEntries(diffs)
    reset()
  } catch { failed.value = true }
}
/** `sim.<key>[:<detail>]` → message key and the name it mentions. */
function reject(message: string) {
  const [key = '', ...rest] = message.split(':')
  const detail = rest.join(':')
  const parameter = /unknown (?:strategy|crisis) parameter '([^']*)'/.exec(detail)?.[1]
  errorKey.value = parameter === undefined ? key.replace('sim.', '') : 'unknown_parameter'
  errorName.value = parameter ?? detail.trim()
}
async function submit() {
  failed.value = false
  errorKey.value = ''
  saved.value = false
  showErrors.value = true
  if (GUARDRAILS.some(guardError) || reinvestMinError()) return
  try {
    await apiSend('POST', apiBase(), {
      reason: reason.value,
      strategy_yaml: strategyText.value,
      guardrails: {
        ...Object.fromEntries(GUARDRAILS.map(k => [k, guards.value[k]?.trim() ? guardValue(k) : null])),
        ...(hasReinvestMin() ? { [REINVEST_MIN]: reinvestMin.value.trim() ? reinvestMinValue() : null } : {}),
      },
    })
    reason.value = ''
    showErrors.value = false
    saved.value = true
    await load()
    emit('changed')
  } catch (e) {
    if (e instanceof ApiError) reject(e.message)
    else failed.value = true
  }
}
watch(() => props.portfolioId, load)
onMounted(load)
</script>

<template>
  <div>
    <section class="card">
      <h2>{{ $t('strategyConfig.current') }}</h2>
      <p
        v-if="failed"
        class="error"
        role="alert"
      >
        {{ $t('strategyConfig.failed') }}
      </p>
      <template v-if="current()">
        <p class="muted">
          {{ $t('strategyConfig.versionInfo', { version: current()!.version, date: day(current()!.effective_from) }) }}
        </p>
        <div
          class="table-wrap"
          tabindex="0"
        >
          <table>
            <tbody>
              <tr
                v-for="(v, k) in current()!.strategy"
                :key="k"
              >
                <th scope="row">
                  {{ te(`strategyConfig.params.${k}`) ? $t(`strategyConfig.params.${k}`) : k }}
                </th><td>{{ show(v) }}</td>
              </tr>
              <tr
                v-for="g in GUARDRAILS"
                :key="g"
              >
                <th scope="row">
                  {{ $t(`strategyConfig.params.${g}`) }}
                </th><td>{{ show(current()!.guardrails[g]) }}</td>
              </tr>
              <tr v-if="hasReinvestMin()">
                <th scope="row">
                  {{ $t(`strategyConfig.params.${REINVEST_MIN}`) }}
                </th><td>{{ show(current()!.guardrails[REINVEST_MIN]) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </section>
    <section class="card">
      <h2>{{ $t('strategyConfig.history') }}</h2>
      <ol class="history">
        <li
          v-for="v in [...versions].reverse()"
          :key="v.version"
        >
          <h3>{{ $t('strategyConfig.version', { version: v.version }) }}</h3>
          <p class="muted">
            {{ $t('strategyConfig.effective', { date: day(v.effective_from) }) }} {{ $t('strategyConfig.sep') }} {{ v.version === 1 ? $t('strategyConfig.initial') : v.reason }}
          </p>
          <div
            v-if="changes[v.version]?.length"
            class="table-wrap"
            tabindex="0"
          >
            <table>
              <thead><tr><th>{{ $t('strategyConfig.parameter') }}</th><th>{{ $t('strategyConfig.before') }}</th><th>{{ $t('strategyConfig.after') }}</th></tr></thead>
              <tbody>
                <tr
                  v-for="c in changes[v.version]"
                  :key="`${c.section}.${c.key}`"
                >
                  <td>{{ keyLabel(c) }}</td><td class="old">
                    {{ show(c.old) }}
                  </td><td class="new">
                    {{ show(c.new) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </li>
      </ol>
    </section>
    <section class="card">
      <h2>{{ $t('strategyConfig.edit') }}</h2>
      <p class="muted">
        {{ $t('strategyConfig.editHint') }}
      </p>
      <form @submit.prevent="submit">
        <label class="field wide">{{ $t('strategyConfig.config') }}
          <textarea
            v-model="strategyText"
            rows="10"
            spellcheck="false"
            required
          /></label>
        <DecimalField
          v-for="g in GUARDRAILS"
          :key="g"
          v-model="guards[g]!"
          :label="$t(`strategyConfig.params.${g}`)"
          :error="showErrors ? guardError(g) : null"
        />
        <DecimalField
          v-if="hasReinvestMin()"
          v-model="reinvestMin"
          :label="$t(`strategyConfig.params.${REINVEST_MIN}`)"
          :error="showErrors ? reinvestMinError() : null"
        />
        <label class="field wide">{{ $t('strategyConfig.reason') }}
          <input
            v-model="reason"
            required
          ></label>
        <p
          v-if="errorKey"
          class="error"
          role="alert"
        >
          {{ te(`strategyConfig.errors.${errorKey}`) ? $t(`strategyConfig.errors.${errorKey}`, { name: errorName }) : $t('strategyConfig.errors.generic') }}
        </p>
        <p
          v-if="saved"
          class="ok"
          role="status"
        >
          {{ $t('strategyConfig.saved') }}
        </p>
        <button class="primary">
          {{ $t('strategyConfig.save') }}
        </button>
      </form>
    </section>
  </div>
</template>

<style scoped>
.history { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--space-4); }
.history h3 { margin: 0; }
.history p { margin: var(--space-1) 0 var(--space-2); }
.old { color: var(--color-negative); }
.new { color: var(--color-positive); }
.field.wide { max-width: 40rem; }
.error { overflow-wrap: anywhere; } /* a rejection names an instrument id without break points */
textarea { font-family: var(--font-family-mono); font-size: var(--font-size-sm); padding: var(--space-2) var(--space-3); border: 1px solid var(--color-border); border-radius: var(--radius-sm); background: var(--color-surface); color: var(--color-text); width: 100%; box-sizing: border-box; }
</style>
