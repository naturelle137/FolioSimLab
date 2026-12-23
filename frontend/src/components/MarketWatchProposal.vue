<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { apiGet, apiSend } from '@/api/client'
import { useFormat } from '@/i18n/format'
import { saleOrder, topUpOrder, type BookRequest } from '@/proposalOrders'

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
const { number, day } = useFormat()
const money = (s: string | undefined) => number(s ?? '0', { style: 'currency', currency: 'EUR' })
const percent = (s: string | undefined) => number(s ?? '0', { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 })
const result = ref<Result | null>(null)
const reasons = ref<Record<string, string>>({})
const busy = ref(false)
const error = ref(false)
const items = computed(() => result.value?.items ?? [])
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
async function respond(item: Item, action: 'accepted' | 'dismissed') {
  const reason = (reasons.value[item.proposal.id] ?? '').trim()
  if (!reason) return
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
  <section
    v-for="item in items"
    :key="item.proposal.id"
    class="market-watch"
    :data-testid="`market-watch-${item.proposal.kind}`"
  >
    <h2>{{ $t(`marketWatch.${item.proposal.kind}.title`, { name: item.proposal.payload.name }) }}</h2>
    <p
      v-if="error"
      role="alert"
    >
      {{ $t('marketWatch.error') }}
    </p>
    <p><strong>{{ $t(`marketWatch.${item.status}`) }}</strong></p>
    <p>{{ $t('marketWatch.asOf', { day: day(item.proposal.payload.as_of) }) }}</p>
    <template v-if="item.proposal.kind === 'crisis_proposal'">
      <p>{{ $t('marketWatch.crisis_proposal.trigger', { name: item.proposal.payload.name, drawdown: percent(item.proposal.payload.drawdown), peak: money(item.proposal.payload.peak), peakDay: day(item.proposal.payload.peak_day ?? ''), price: money(item.proposal.payload.price), level: $t(`marketWatch.level.${item.proposal.payload.level}`) }) }}</p>
      <h3>{{ $t('marketWatch.historyTitle') }}</h3>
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
      <h3>{{ $t('marketWatch.saleTitle') }}</h3>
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
      <p>{{ $t('marketWatch.opportunity_proposal.trigger', { name: item.proposal.payload.name, high: percent(item.proposal.payload.below_high), highDay: day(item.proposal.payload.high_52w_day ?? ''), mean: percent(item.proposal.payload.below_mean) }) }}</p>
      <h3>{{ $t('marketWatch.topUpTitle') }}</h3>
      <p>{{ $t('marketWatch.topUp', { amount: money(item.proposal.payload.amount) }) }}</p>
      <p>{{ $t('marketWatch.fees', { single: money(item.proposal.payload.fee_single), plan: money(item.proposal.payload.fee_plan), extra: money(item.proposal.payload.fee_extra) }) }}</p>
    </template>
    <p>{{ $t('marketWatch.alternative') }}</p>
    <p>{{ $t('marketWatch.disclaimer') }}</p>
    <form
      v-if="item.status === 'open'"
      @submit.prevent
    >
      <label :for="`mw-reason-${item.proposal.id}`">{{ $t('marketWatch.reason') }}</label>
      <textarea
        :id="`mw-reason-${item.proposal.id}`"
        v-model="reasons[item.proposal.id]"
        maxlength="2000"
        required
      />
      <div class="actions">
        <button
          type="button"
          :disabled="busy || !(reasons[item.proposal.id] ?? '').trim()"
          @click="respond(item, 'accepted')"
        >
          {{ $t('marketWatch.accept') }}
        </button>
        <button
          type="button"
          :disabled="busy || !(reasons[item.proposal.id] ?? '').trim()"
          @click="respond(item, 'dismissed')"
        >
          {{ $t('marketWatch.dismiss') }}
        </button>
      </div>
    </form>
    <p v-else-if="item.response">
      {{ $t('marketWatch.recordedReason', { reason: item.response.payload.reason }) }}
    </p>
  </section>
</template>

<style scoped>
.market-watch { border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: 1rem; margin-block: 1rem; overflow-wrap: anywhere; }
.market-watch h2 { margin-top: 0; }
form { display: grid; gap: .5rem; justify-items: start; }
textarea { width: min(100%, 32rem); max-width: 100%; }
.actions { display: flex; flex-wrap: wrap; gap: .5rem; }
</style>
