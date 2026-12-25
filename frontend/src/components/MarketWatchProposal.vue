<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiGet, apiSend } from '@/api/client'
import { useFormat } from '@/i18n/format'
import { saleOrder, topUpOrder, type BookRequest } from '@/proposalOrders'
import ProposalRow from '@/components/ProposalRow.vue'

interface Sale {
  status?: string; name?: string; quantity?: string; price?: string; price_date?: string; proceeds?: string
  gain?: string; fee?: string; tax?: string; net?: string; estimated?: boolean
}
interface Episode { peak_day: string; trough_day: string; recovered_day: string; depth: string; months_to_recover: number }
interface Payload {
  key: string; name: string; as_of: string; threshold: string
  // crisis
  level?: string; drawdown?: string; peak?: string; peak_day?: string; price?: string; price_day?: string
  history?: Episode[]; sale?: Sale | null
  // opportunity
  triggers?: string[]; high_52w?: string; high_52w_day?: string; below_high?: string; mean_200d?: string; below_mean?: string
  amount?: string; fee_single?: string; fee_plan?: string; fee_extra?: string
}
interface Item {
  status: string
  proposal: { id: string; kind: string; payload: Payload }
  response: { payload: { reason: string } } | null
}
interface Result { status: string; items: Item[] }
const props = defineProps<{ portfolioId: string }>()
const emit = defineEmits<{ book: [request: BookRequest] }>()
const { t } = useI18n()
const { number, day } = useFormat()
const money = (s: string | undefined) => number(s ?? '0', { style: 'currency', currency: 'EUR' })
const percent = (s: string | undefined) => number(s ?? '0', { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 })
const result = ref<Result | null>(null)
const busy = ref(false)
const error = ref(false)
const items = computed(() => result.value?.items ?? [])
function trigger(item: Item) {
  const p = item.proposal.payload
  return item.proposal.kind === 'crisis_proposal'
    ? t('marketWatch.crisis_proposal.trigger', { name: p.name, drawdown: percent(p.drawdown), peak: money(p.peak), peakDay: day(p.peak_day ?? ''), price: money(p.price), level: t(`marketWatch.level.${p.level}`) })
    : t('marketWatch.opportunity_proposal.trigger', { name: p.name, high: percent(p.below_high), highDay: day(p.high_52w_day ?? ''), mean: percent(p.below_mean) })
}
function taxEffect(item: Item) {
  const p = item.proposal.payload
  if (item.proposal.kind !== 'crisis_proposal') return t('proposals.buyNoTax', { extra: money(p.fee_extra) })
  return p.sale && p.sale.status !== 'not_modelled' ? t('proposals.saleTax', { tax: money(p.sale.tax) }) : t('proposals.saleTaxUnknown')
}
let generation = 0
async function load() {
  const n = ++generation
  const pid = props.portfolioId
  try {
    let next = await apiGet<Result>(`/portfolios/${pid}/market-watch`)
    if (next.status === 'none') next = await apiSend<Result>('POST', `/portfolios/${pid}/market-watch/evaluate`)
    if (n === generation) result.value = next
  } catch { /* advisory card: a failed load shows nothing */ }
}
async function respond(item: Item, action: 'accepted' | 'dismissed', reason: string) {
  busy.value = true; error.value = false
  try {
    result.value = await apiSend<Result>('POST', `/portfolios/${props.portfolioId}/market-watch/${item.proposal.id}/response`, { action, reason })
    // Accepted: the real-booking form opens with the sale (crisis) or one instalment (top-up), #393.
    const p = item.proposal.payload
    const order = action !== 'accepted' ? null : item.proposal.kind === 'crisis_proposal' ? saleOrder(p.sale, p.key, p.name) : topUpOrder(p)
    if (order) emit('book', { proposalId: item.proposal.id, orders: [order] })
  }
  catch { error.value = true } finally { busy.value = false }
}
watch(() => props.portfolioId, () => { result.value = null; void load() })
onMounted(() => { void load() })
</script>

<template>
  <ProposalRow
    v-for="item in items"
    :key="item.proposal.id"
    :data-testid="`market-watch-${item.proposal.kind}`"
    :title="$t(`marketWatch.${item.proposal.kind}.title`, { name: item.proposal.payload.name })"
    :trigger="trigger(item)"
    :tax="taxEffect(item)"
    :status-text="$t(`marketWatch.${item.status}`)"
    :answerable="item.status === 'open'"
    :answered="item.status !== 'open'"
    :busy="busy"
    :error="error ? $t('marketWatch.error') : ''"
    expandable
    @respond="(action, reason) => respond(item, action, reason)"
  >
    <p>{{ $t('marketWatch.asOf', { day: day(item.proposal.payload.as_of) }) }}</p>
    <template v-if="item.proposal.kind === 'crisis_proposal'">
      <h4>{{ $t('marketWatch.historyTitle') }}</h4>
      <ul v-if="item.proposal.payload.history?.length">
        <li
          v-for="e in item.proposal.payload.history"
          :key="e.peak_day"
        >
          {{ $t('marketWatch.episode', { depth: percent(e.depth), peakDay: day(e.peak_day), troughDay: day(e.trough_day), months: e.months_to_recover }) }}
        </li>
      </ul>
      <p v-else>
        {{ $t('marketWatch.noHistory') }}
      </p>
      <h4>{{ $t('marketWatch.saleTitle') }}</h4>
      <p v-if="!item.proposal.payload.sale || item.proposal.payload.sale.status === 'not_modelled'">
        {{ $t('marketWatch.saleNotModelled') }}
      </p>
      <template v-else>
        <p>{{ $t('marketWatch.sale', { quantity: number(item.proposal.payload.sale.quantity ?? '0', { maximumFractionDigits: 12 }), name: item.proposal.payload.sale.name, price: money(item.proposal.payload.sale.price), day: day(item.proposal.payload.sale.price_date ?? '') }) }}</p>
        <p>{{ $t('marketWatch.saleFigures', { gain: money(item.proposal.payload.sale.gain), fee: money(item.proposal.payload.sale.fee), tax: money(item.proposal.payload.sale.tax), net: money(item.proposal.payload.sale.net) }) }}</p>
        <p v-if="item.proposal.payload.sale.estimated">
          {{ $t('marketWatch.estimateNotice') }}
        </p>
      </template>
    </template>
    <template v-else>
      <h4>{{ $t('marketWatch.topUpTitle') }}</h4>
      <p>{{ $t('marketWatch.topUp', { amount: money(item.proposal.payload.amount) }) }}</p>
      <p>{{ $t('marketWatch.fees', { single: money(item.proposal.payload.fee_single), plan: money(item.proposal.payload.fee_plan), extra: money(item.proposal.payload.fee_extra) }) }}</p>
    </template>
    <p>{{ $t('marketWatch.alternative') }}</p>
    <p>{{ $t('marketWatch.disclaimer') }}</p>
    <p v-if="item.response">
      {{ $t('marketWatch.recordedReason', { reason: item.response.payload.reason }) }}
    </p>
  </ProposalRow>
</template>
