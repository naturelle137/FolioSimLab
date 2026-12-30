<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ApiError, apiGet, apiSend } from '@/api/client'
import OnboardingHint from '@/components/OnboardingHint.vue'
import SplitClosedDayNotice from '@/components/SplitClosedDayNotice.vue'
import { useFormat } from '@/i18n/format'

interface Portfolio { portfolio_id: string; name: string }
interface Benchmark { id: string; version: number }
interface Delta { final_value: string | null }
interface Counterfactual { status: string; deltas?: Delta }
interface Entry {
  kind: 'portfolio' | 'benchmark'; id: string; name: string; strategy_kind: string | null; status: string; rank: number | null
  final_value: string | null; metrics: Record<string, string | null> | null
  decisions: { total: number; do_nothing: number; by_type: { kind: string; outcome: string; count: number }[] }
  crisis: { triggers: number; by_level: Record<string, number> }
  variants?: unknown[]; counterfactual?: Counterfactual
  split_closed_day?: { day: string; instruments: { instrument_id: string; name: string }[] }[]
}
interface Report {
  period: { start: string; end: string }
  conditions: { benchmark_opening_as_cash?: boolean; identical: boolean; differences: { portfolio_id: string; field: string }[] }
  agents: Entry[]; benchmarks: Entry[]
  left_out?: { id: string; name: string; first_day: string; last_day: string }[]
}
interface Result { report: Report; files: Record<string, string> | null }

const { t, te } = useI18n()
const portfolios = ref<Portfolio[]>([])
const benchmarks = ref<Benchmark[]>([])
const chosen = ref<string[]>([])
const chosenBench = ref<string[]>([])
const start = ref('')
const end = ref('')
const loaded = ref(false)
const failed = ref(false)
const running = ref(false)
const error = ref('')
const result = ref<Result | null>(null)

const entries = computed(() => (result.value ? [...result.value.report.agents, ...result.value.report.benchmarks] : []))
const dash = '–'
const fmt = useFormat()
const pct = (v: string | null | undefined) => (v == null ? dash : fmt.percent(v, { minimumFractionDigits: 2 }))
const money = (v: string | null | undefined) => (v == null ? dash : fmt.fixed(v))
const signed = (v: string | null | undefined) => (v == null ? dash : fmt.fixed(Number(v) + 0, 2, { signDisplay: 'always' })) // + 0: no "-0"
const label = (group: string, key: string) => (te(`comparison.${group}.${key}`) ? t(`comparison.${group}.${key}`) : key)
const delta = (e: Entry) =>
  e.counterfactual?.status === 'ok' ? signed(e.counterfactual.deltas?.final_value) : e.counterfactual ? t('comparison.notAvailable') : dash

// Portfolios whose stored values are wrong for a split on a closed day; the figures show them as stored.
const splitLines = computed(() => entries.value.flatMap(e => (e.split_closed_day ?? []).map(d =>
  `${e.name}: ${fmt.day(d.day)}: ${d.instruments.map(i => `${i.name} (${i.instrument_id})`).join(', ')}`)))

async function run(exportFiles: boolean) {
  error.value = ''
  if (!chosen.value.length) {
    error.value = t('comparison.form.pickPortfolio')
    return
  }
  running.value = true
  try {
    result.value = await apiSend<Result>('POST', '/comparison', {
      portfolio_ids: chosen.value,
      benchmarks: chosenBench.value.map((b) => ({ id: b.split('@')[0], version: Number(b.split('@')[1]) })),
      start: start.value || null,
      end: end.value || null,
      export: exportFiles,
    })
  } catch (e) {
    const key = e instanceof ApiError ? e.message : ''
    error.value = te(`comparison.errors.${key}`) ? t(`comparison.errors.${key}`) : t('comparison.runFailed')
    result.value = null
  }
  running.value = false
}

onMounted(async () => {
  try {
    const [p, b] = await Promise.all([apiGet<Portfolio[]>('/portfolios'), apiGet<Benchmark[]>('/research/benchmarks')])
    portfolios.value = p
    benchmarks.value = b
  } catch {
    failed.value = true
  }
  loaded.value = true
})
</script>

<template>
  <div>
    <section class="card">
      <h1>{{ $t('views.comparison.title') }}</h1>
      <p class="muted">
        {{ $t('comparison.intro') }}
      </p>
      <p
        v-if="failed"
        class="error"
        role="alert"
      >
        {{ $t('comparison.loadFailed') }}
      </p>
    </section>

    <section
      v-if="loaded && !failed"
      class="card"
      aria-labelledby="cmp-form-h"
    >
      <h2 id="cmp-form-h">
        {{ $t('comparison.form.portfolios') }}
      </h2>
      <form
        class="form"
        @submit.prevent="run(false)"
      >
        <fieldset>
          <legend class="sr-only">
            {{ $t('comparison.form.portfolios') }}
          </legend>
          <template v-if="!portfolios.length">
            <p class="muted">
              {{ $t('comparison.form.noPortfolios') }}
            </p>
            <OnboardingHint step="portfolio" />
          </template>
          <label
            v-for="p in portfolios"
            :key="p.portfolio_id"
            class="check"
          >
            <input
              v-model="chosen"
              type="checkbox"
              :value="p.portfolio_id"
            >
            {{ p.name }}
          </label>
        </fieldset>
        <fieldset>
          <legend>{{ $t('comparison.form.benchmarks') }}</legend>
          <p
            v-if="!benchmarks.length"
            class="muted"
          >
            {{ $t('comparison.form.noBenchmarks') }}
          </p>
          <label
            v-for="b in benchmarks"
            :key="`${b.id}@${b.version}`"
            class="check"
          >
            <input
              v-model="chosenBench"
              type="checkbox"
              :value="`${b.id}@${b.version}`"
            >
            {{ `${b.id} v${b.version}` }}
          </label>
          <p class="muted">
            {{ $t('comparison.form.alternativesHint') }}
          </p>
        </fieldset>
        <div class="dates">
          <label>
            {{ $t('comparison.form.start') }}
            <input
              v-model="start"
              type="date"
            >
          </label>
          <label>
            {{ $t('comparison.form.end') }}
            <input
              v-model="end"
              type="date"
            >
          </label>
        </div>
        <p class="muted">
          {{ $t('comparison.form.startHint') }}
        </p>
        <div class="actions">
          <button
            type="submit"
            :disabled="running"
          >
            {{ $t('comparison.form.run') }}
          </button>
          <button
            type="button"
            :disabled="running"
            @click="run(true)"
          >
            {{ $t('comparison.form.export') }}
          </button>
        </div>
      </form>
      <p
        v-if="error"
        class="error"
        role="alert"
      >
        {{ error }}
      </p>
    </section>

    <template v-if="result">
      <section
        class="card"
        aria-labelledby="cmp-metrics-h"
      >
        <h2 id="cmp-metrics-h">
          {{ $t('comparison.metrics') }}
        </h2>
        <p class="muted">
          {{ `${$t('comparison.period')}: ${result.report.period.start} – ${result.report.period.end}` }}
        </p>
        <p
          v-if="result.files"
          class="ok"
          role="status"
        >
          {{ $t('comparison.exported', { path: result.files.html }) }}
        </p>
        <div
          v-if="result.report.left_out"
          class="left-out"
          role="note"
        >
          <p>{{ $t('comparison.leftOut') }}</p>
          <ul>
            <li
              v-for="a in result.report.left_out"
              :key="a.id"
            >
              {{ `${a.name}: ${fmt.day(a.first_day)} – ${fmt.day(a.last_day)}` }}
            </li>
          </ul>
        </div>
        <SplitClosedDayNotice
          :title="$t('comparison.splitClosedDay.title')"
          :lines="splitLines"
          :effect="$t('comparison.splitClosedDay.effect')"
        />
        <div
          class="table-wrap"
          tabindex="0"
        >
          <table>
            <thead>
              <tr>
                <th class="num">
                  {{ $t('comparison.rank') }}
                </th>
                <th>{{ $t('comparison.name') }}</th>
                <th>{{ $t('comparison.kind') }}</th>
                <th>{{ $t('comparison.strategy') }}</th>
                <th>{{ $t('comparison.status') }}</th>
                <th class="num">
                  {{ $t('comparison.twr') }}
                </th>
                <th class="num">
                  {{ $t('comparison.xirr') }}
                </th>
                <th class="num">
                  {{ $t('comparison.maxDrawdown') }}
                </th>
                <th class="num">
                  {{ $t('comparison.fees') }}
                </th>
                <th class="num">
                  {{ $t('comparison.taxes') }}
                </th>
                <th class="num">
                  {{ $t('comparison.finalValue') }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="e in entries"
                :key="`${e.kind}:${e.id}`"
              >
                <td class="num">
                  {{ e.rank ?? dash }}
                </td>
                <td>{{ e.name }}</td>
                <td>{{ $t(`comparison.${e.kind}`) }}</td>
                <td>{{ e.strategy_kind }}</td>
                <td :class="e.status === 'ok' ? 'ok' : 'error'">
                  {{ label('statuses', e.status) }}
                </td>
                <td class="num">
                  {{ pct(e.metrics?.twr) }}
                </td>
                <td class="num">
                  {{ pct(e.metrics?.xirr) }}
                </td>
                <td class="num">
                  {{ pct(e.metrics?.max_drawdown) }}
                </td>
                <td class="num">
                  {{ money(e.metrics?.fees) }}
                </td>
                <td class="num">
                  {{ money(e.metrics?.taxes) }}
                </td>
                <td class="num">
                  {{ money(e.final_value) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section
        class="card"
        aria-labelledby="cmp-dec-h"
      >
        <h2 id="cmp-dec-h">
          {{ $t('comparison.decisions') }}
        </h2>
        <div
          class="table-wrap"
          tabindex="0"
        >
          <table>
            <thead>
              <tr>
                <th>{{ $t('comparison.name') }}</th>
                <th class="num">
                  {{ $t('comparison.decisionsTotal') }}
                </th>
                <th class="num">
                  {{ $t('comparison.doNothing') }}
                </th>
                <th class="num">
                  {{ $t('comparison.crisisTriggers') }}
                </th>
                <th class="num">
                  {{ $t('comparison.adoptedVariants') }}
                </th>
                <th class="num">
                  {{ $t('comparison.doNothingDelta') }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="e in entries"
                :key="`${e.kind}:${e.id}`"
              >
                <td>{{ e.name }}</td>
                <td class="num">
                  {{ e.decisions.total }}
                </td>
                <td class="num">
                  {{ e.decisions.do_nothing }}
                </td>
                <td class="num">
                  {{ e.crisis.triggers }}
                </td>
                <td class="num">
                  {{ e.variants ? e.variants.length : dash }}
                </td>
                <td class="num">
                  {{ delta(e) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section
        class="card"
        aria-labelledby="cmp-types-h"
      >
        <h2 id="cmp-types-h">
          {{ $t('comparison.decisionTypes') }}
        </h2>
        <div
          class="table-wrap"
          tabindex="0"
        >
          <table>
            <thead>
              <tr>
                <th>{{ $t('comparison.name') }}</th>
                <th>{{ $t('comparison.decisionType') }}</th>
                <th>{{ $t('comparison.decisionOutcome') }}</th>
                <th class="num">
                  {{ $t('comparison.count') }}
                </th>
              </tr>
            </thead>
            <tbody>
              <template
                v-for="e in entries"
                :key="`${e.kind}:${e.id}`"
              >
                <tr
                  v-for="d in e.decisions.by_type"
                  :key="`${d.kind}:${d.outcome}`"
                >
                  <td>{{ e.name }}</td>
                  <td>{{ label('kinds', d.kind) }}</td>
                  <td>{{ label('outcomes', d.outcome) }}</td>
                  <td class="num">
                    {{ d.count }}
                  </td>
                </tr>
              </template>
            </tbody>
          </table>
        </div>
      </section>

      <section
        class="card"
        aria-labelledby="cmp-cond-h"
      >
        <h2 id="cmp-cond-h">
          {{ $t('comparison.conditions') }}
        </h2>
        <p :class="result.report.conditions.identical ? 'ok' : 'error'">
          {{ result.report.conditions.identical ? $t('comparison.identical') : $t('comparison.differing') }}
        </p>
        <ul v-if="!result.report.conditions.identical">
          <li
            v-for="d in result.report.conditions.differences"
            :key="`${d.portfolio_id}:${d.field}`"
          >
            {{ `${d.portfolio_id}: ${d.field}` }}
          </li>
        </ul>
        <p v-if="result.report.conditions.benchmark_opening_as_cash">
          {{ $t('comparison.openingAsCash') }}
        </p>
        <p class="muted">
          {{ $t('comparison.disclaimer') }}
        </p>
      </section>
    </template>
  </div>
</template>

<style scoped>
.form {
  display: grid;
  gap: var(--space-4);
}
.check {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding-block: var(--space-1);
}
.dates {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-4);
}
.dates label {
  display: grid;
  gap: var(--space-1);
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-3);
}
.left-out {
  overflow-wrap: anywhere;
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
</style>
