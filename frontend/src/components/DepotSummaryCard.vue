<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useFormat } from '@/i18n/format'
import { openItemsText } from '@/openItems'

/** Start screen figures of one real depot (`GET /api/portfolios/{id}/summary`, #363). */
export interface DepotSummary {
  portfolio_id: string
  name: string
  day: string | null
  previous_day: string | null
  value: string | null
  change: string | null
  change_pct: string | null
  week_change: string | null
  week_change_pct: string | null
  ytd_change: string | null
  ytd_change_pct: string | null
  unrealised: string | null
  unrealised_pct: string | null
  stale: { instrument_id: string; name: string; bar_date: string; age_days: number }[]
  unpriced: string[]
  next_savings: { status: string; date: string | null; amount: string | null; paused_until: string | null }
  kind: 'real' | 'simulation'
  expected_savings?: { key: string }[]
  expected_dividends?: { key: string }[]
  expected_vorab?: number[]
  tax_if_sold: { status: string; fees: string | null; tax: string | null; net_value: string | null; estimate: boolean; notices: string[]; not_sold: string[] } | null
  allowance: { year: number; total: string; used: string; left: string; estimate: boolean } | null
  dividends: { year: number; received_net: string; expected_12m: string | null; not_modelled: string[] } | null
}

const props = defineProps<{ summary: DepotSummary }>()
const { t, te } = useI18n()
const { number, day: formatDay } = useFormat()
const dash = '–'
const s = computed(() => props.summary)
const money = (v: string | null | undefined) => (v == null ? '–' : number(v, { style: 'currency', currency: 'EUR' }))
const signed = (v: string | null | undefined) => (v == null ? '–' : number(v, { style: 'currency', currency: 'EUR', signDisplay: 'exceptZero' }))
const signedPct = (v: string | null | undefined) => (v == null ? '' : number(v, { style: 'percent', signDisplay: 'exceptZero' }))
const date = (v: string | null) => (v ? formatDay(v) : '–')
/** Gain or loss as "+12,00 € (+1,20 %)"; the colour follows the sign. */
const delta = (amount: string | null, pct: string | null) => (amount == null ? '–' : pct == null ? signed(amount) : `${signed(amount)} (${signedPct(pct)})`)
const tone = (v: string | null) => (v == null || Number(v) === 0 ? '' : Number(v) > 0 ? 'ok' : 'error')
const openItems = computed(() => openItemsText(t, s.value.expected_savings?.length ?? 0, s.value.expected_dividends?.length ?? 0, s.value.expected_vorab?.length ?? 0))
const tax = computed(() => s.value.tax_if_sold)
const savings = computed(() => {
  const n = s.value.next_savings
  if (n.status === 'scheduled') return t('portfolio.depot.savingsNext', { date: date(n.date), amount: money(n.amount) })
  if (n.status === 'paused') return n.paused_until ? t('portfolio.depot.savingsPausedUntil', { month: n.paused_until }) : t('portfolio.depot.savingsPaused')
  return t('portfolio.depot.savingsNone')
})
const notice = (code: string) => (te(`portfolio.flags.${code}`) ? t(`portfolio.flags.${code}`) : t('portfolio.unknown'))
const warnings = computed(() => {
  const w: string[] = []
  if (s.value.unpriced.length) w.push(t('portfolio.depot.unpriced', { names: s.value.unpriced.join(', ') }))
  for (const p of s.value.stale) w.push(t('portfolio.depot.stale', { name: p.name, date: date(p.bar_date), age: p.age_days }))
  if (tax.value?.status === 'not_modelled') w.push(t('portfolio.depot.taxNotModelled'))
  if (tax.value?.not_sold.length) w.push(t('portfolio.depot.notSold', { names: tax.value.not_sold.join(', ') }))
  for (const code of tax.value?.notices ?? []) w.push(notice(code))
  if (s.value.dividends?.not_modelled.length) w.push(t('portfolio.depot.dividendsForeign', { names: s.value.dividends.not_modelled.join(', ') }))
  return w
})
</script>

<template>
  <article
    class="depot"
    data-testid="real-depot"
  >
    <h3>
      <RouterLink :to="`/depots/${s.portfolio_id}`">{{ s.name }}</RouterLink>
      <span class="badge">{{ $t('portfolio.depot.real') }}</span>
    </h3>
    <p
      class="value"
      data-testid="depot-value"
    >
      {{ money(s.value) }}
      <span
        v-if="s.day"
        class="muted asof"
      >{{ $t('portfolio.depot.asOf', { date: date(s.day) }) }}</span>
    </p>
    <dl class="figures">
      <div>
        <dt>{{ $t('portfolio.depot.today') }}</dt>
        <dd :class="tone(s.change)">
          {{ delta(s.change, s.change_pct) }}
        </dd>
      </div>
      <div>
        <dt>{{ $t('portfolio.depot.week') }}</dt>
        <dd :class="tone(s.week_change)">
          {{ delta(s.week_change, s.week_change_pct) }}
        </dd>
      </div>
      <div>
        <dt>{{ $t('portfolio.depot.ytd') }}</dt>
        <dd :class="tone(s.ytd_change)">
          {{ delta(s.ytd_change, s.ytd_change_pct) }}
        </dd>
      </div>
      <div>
        <dt>{{ $t('portfolio.depot.sincePurchase') }}</dt>
        <dd :class="tone(s.unrealised)">
          {{ delta(s.unrealised, s.unrealised_pct) }}
        </dd>
      </div>
      <div>
        <dt>{{ $t('portfolio.depot.taxIfSold') }}</dt>
        <dd data-testid="tax-if-sold">
          <template v-if="tax?.status === 'ok'">
            {{ money(tax.tax) }} <span class="muted">{{ tax.estimate ? $t('portfolio.depot.estimate') : '' }}</span>
          </template>
          <template v-else>
            {{ dash }}
          </template>
        </dd>
      </div>
      <div>
        <dt>{{ $t('portfolio.depot.netValue') }}</dt>
        <dd data-testid="net-value">
          {{ tax?.status === 'ok' ? money(tax.net_value) : dash }}
        </dd>
      </div>
      <div>
        <dt>{{ $t('portfolio.depot.allowance', { year: s.allowance?.year ?? '' }) }}</dt>
        <dd data-testid="allowance">
          <template v-if="s.allowance">
            {{ $t('portfolio.depot.allowanceUsed', { used: money(s.allowance.used), total: money(s.allowance.total), left: money(s.allowance.left) }) }}
            <span class="muted">{{ s.allowance.estimate ? $t('portfolio.depot.estimate') : '' }}</span>
          </template>
          <template v-else>
            {{ dash }}
          </template>
        </dd>
      </div>
      <div>
        <dt>{{ $t('portfolio.depot.dividendsYear', { year: s.dividends?.year ?? '' }) }}</dt>
        <dd>{{ money(s.dividends?.received_net) }}</dd>
      </div>
      <div>
        <dt>{{ $t('portfolio.depot.dividendsExpected') }}</dt>
        <dd data-testid="dividends-expected">
          {{ money(s.dividends?.expected_12m) }} <span class="muted">{{ $t('portfolio.depot.estimateLabel') }}</span>
        </dd>
      </div>
      <div>
        <dt>{{ $t('portfolio.depot.savings') }}</dt>
        <dd>
          {{ savings }}
        </dd>
      </div>
    </dl>
    <p
      v-if="openItems"
      class="open-items"
    >
      <RouterLink
        :to="{ path: `/depots/${s.portfolio_id}`, query: { open: 'items' } }"
        data-testid="open-items-line"
      >
        {{ openItems }}
      </RouterLink>
    </p>
    <ul
      v-if="warnings.length"
      class="warnings"
      data-testid="depot-warnings"
    >
      <li
        v-for="w in warnings"
        :key="w"
      >
        {{ w }}
      </li>
    </ul>
  </article>
</template>

<style scoped>
.depot { border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: var(--space-4); min-width: 0; overflow-wrap: anywhere; }
.depot h3 { margin: 0 0 var(--space-2); font-size: var(--font-size-lg); display: flex; flex-wrap: wrap; gap: var(--space-2); align-items: baseline; }
.depot h3 a { display: inline-block; min-height: 1.5rem; }
.badge { font-size: var(--font-size-sm, 0.875rem); font-weight: normal; color: var(--color-text-muted); border: 1px solid var(--color-border); border-radius: var(--radius-sm, 2px); padding: 0 var(--space-2); }
.value { margin: 0 0 var(--space-3); font-size: var(--font-size-xl); font-weight: var(--font-weight-bold); font-variant-numeric: tabular-nums; }
.asof { font-size: var(--font-size-sm, 0.875rem); font-weight: normal; }
.figures { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 15rem), 1fr)); gap: var(--space-2) var(--space-4); margin: 0; }
.figures dt { color: var(--color-text-muted); font-size: var(--font-size-sm, 0.875rem); }
.figures dd { margin: 0; font-variant-numeric: tabular-nums; }
.open-items { margin: var(--space-3) 0 0; }
.open-items a { display: inline-block; min-height: 1.5rem; }
.warnings { margin: var(--space-3) 0 0; padding-left: var(--space-4); color: var(--color-text-muted); font-size: var(--font-size-sm, 0.875rem); }
</style>
