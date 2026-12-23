<script setup lang="ts">
// Booked dividends and corporate actions of a real depot, last 30 days (#377); each can be dismissed.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useFormat } from '@/i18n/format'

export interface LotView { acquired_on: string | null; quantity: string; cost: string }
export interface EventNotice {
  kind: 'dividend' | 'split' | 'reverse_split' | 'spin_off' | 'stock_merger' | 'cash_merger' | 'delisting' | 'not_modelled'
  portfolio_id: string; day: string; instrument: string; sequence: number
  gross: string | null; withholding: string | null; creditable: string | null
  kapest: string | null; soli: string | null; church_tax: string | null; net: string | null
  allowance_used_by: string | null; allowance_left: string | null
  payout: string | null; reinvested: string | null; rule: string | null; minimum: string | null
  estimate: boolean; ratio: string | null; cost_share: string | null; cash: string | null
  before: LotView[]; after: LotView[]; new_instrument: string | null; new_lots: LotView[]
  reason: string | null; action: string | null
}

const props = defineProps<{ notices: EventNotice[] }>()
const { t, te } = useI18n()
const { number, day, percent } = useFormat()
const STORAGE_KEY = 'foliosimlab.dismissedEventNotices'
const keyOf = (n: EventNotice) => `${n.portfolio_id}:${n.kind}:${n.sequence}:${n.day}:${n.instrument}`
const read = (): string[] => {
  try { return JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '[]') as string[] } catch { return [] }
}
const dismissed = ref<string[]>(read())
const visible = computed(() => props.notices.filter(n => !dismissed.value.includes(keyOf(n))))
function dismiss(n: EventNotice) {
  dismissed.value = [...dismissed.value, keyOf(n)].slice(-200)
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(dismissed.value)) } catch { /* private mode: dismissed for this view only */ }
}
const eur = (v: string | null) => number(v ?? '0', { style: 'currency', currency: 'EUR' })
const qty = (v: string) => number(v, { maximumFractionDigits: 6 })
const lotText = (l: LotView) => t(l.acquired_on ? 'portfolio.eventNotices.lot' : 'portfolio.eventNotices.lotUnknown', { day: l.acquired_on ? day(l.acquired_on) : '', qty: qty(l.quantity), cost: eur(l.cost) })
const title = (n: EventNotice) => n.kind === 'not_modelled'
  ? t('portfolio.eventNotices.notModelled', { action: te(`portfolio.eventNotices.action.${n.action}`) ? t(`portfolio.eventNotices.action.${n.action}`) : '', name: n.instrument, reason: te(`portfolio.eventNotices.reason.${n.reason}`) ? t(`portfolio.eventNotices.reason.${n.reason}`) : t('portfolio.eventNotices.reason.other') })
  : t(`portfolio.eventNotices.kind.${n.kind}`, { name: n.instrument, ratio: n.ratio && !n.ratio.includes(':') ? number(n.ratio, { maximumFractionDigits: 6 }) : n.ratio ?? '', share: n.cost_share ? percent(n.cost_share) : '' })
</script>

<template>
  <section
    v-if="visible.length"
    class="events"
    data-testid="event-notices"
    :aria-label="$t('portfolio.eventNotices.title')"
  >
    <h2>{{ $t('portfolio.eventNotices.title') }}</h2>
    <article
      v-for="n in visible"
      :key="keyOf(n)"
      class="event"
      data-testid="event-notice"
    >
      <header>
        <strong>{{ day(n.day) }} {{ $t('portfolio.eventNotices.dot') }} {{ title(n) }}</strong>
        <button
          type="button"
          :aria-label="$t('portfolio.eventNotices.dismissLabel', { name: n.instrument })"
          @click="dismiss(n)"
        >
          {{ $t('portfolio.eventNotices.dismiss') }}
        </button>
      </header>
      <template v-if="n.kind === 'dividend'">
        <p>{{ $t('portfolio.eventNotices.gross', { amount: eur(n.gross) }) }}</p>
        <p v-if="n.creditable !== null">
          {{ $t('portfolio.eventNotices.withholding', { amount: eur(n.withholding), credit: eur(n.creditable) }) }}
        </p>
        <p v-else>
          {{ $t('portfolio.eventNotices.withholdingNa', { amount: eur(n.withholding) }) }}
        </p>
        <p>{{ $t('portfolio.eventNotices.taxes', { kapest: eur(n.kapest), soli: eur(n.soli), kist: eur(n.church_tax) }) }}{{ n.estimate ? ` (${$t('portfolio.eventNotices.estimate')})` : '' }}</p>
        <p><strong>{{ $t('portfolio.eventNotices.net', { amount: eur(n.net) }) }}</strong></p>
        <p v-if="n.allowance_used_by !== null">
          {{ $t('portfolio.eventNotices.allowance', { used: eur(n.allowance_used_by), year: n.day.slice(0, 4), left: eur(n.allowance_left) }) }}{{ n.estimate ? ` (${$t('portfolio.eventNotices.estimate')})` : '' }}
        </p>
        <p v-else>
          {{ $t('portfolio.eventNotices.allowanceNa') }}
        </p>
        <p v-if="n.payout && n.payout !== '0.00'">
          {{ $t('portfolio.eventNotices.paidOut', { amount: eur(n.payout) }) }}
        </p>
        <p v-if="n.reinvested && n.reinvested !== '0.00'">
          {{ $t('portfolio.eventNotices.reinvested', { amount: eur(n.reinvested) }) }}
        </p>
        <p v-if="n.rule">
          {{ $t(`portfolio.eventNotices.rule.${n.rule}`, { minimum: eur(n.minimum) }) }}
        </p>
      </template>
      <template v-else-if="n.kind !== 'not_modelled'">
        <p>{{ $t('portfolio.eventNotices.before') }}</p>
        <ul>
          <li
            v-for="(l, i) in n.before"
            :key="i"
          >
            {{ lotText(l) }}
          </li>
          <li v-if="!n.before.length">
            {{ $t('portfolio.eventNotices.none') }}
          </li>
        </ul>
        <p>{{ $t('portfolio.eventNotices.after') }}</p>
        <ul>
          <li
            v-for="(l, i) in n.after"
            :key="i"
          >
            {{ lotText(l) }}
          </li>
          <li v-if="!n.after.length">
            {{ $t('portfolio.eventNotices.none') }}
          </li>
        </ul>
        <template v-if="n.new_instrument">
          <p>{{ $t('portfolio.eventNotices.received', { name: n.new_instrument }) }}</p>
          <ul>
            <li
              v-for="(l, i) in n.new_lots"
              :key="i"
            >
              {{ lotText(l) }}
            </li>
          </ul>
        </template>
        <p v-if="n.cash">
          {{ $t('portfolio.eventNotices.cash', { amount: eur(n.cash) }) }}
        </p>
      </template>
    </article>
    <p class="muted">
      {{ $t('portfolio.eventNotices.disclaimer') }}
    </p>
  </section>
</template>

<style scoped>
.events { margin-bottom: var(--space-4); }
.event { border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: var(--space-3) var(--space-4); margin-bottom: var(--space-3); overflow-wrap: anywhere; min-width: 0; }
.event header { display: flex; flex-wrap: wrap; gap: var(--space-2); justify-content: space-between; align-items: baseline; }
.event p, .event ul { margin: var(--space-1) 0; }
</style>
