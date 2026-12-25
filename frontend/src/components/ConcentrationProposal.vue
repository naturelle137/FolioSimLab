<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiGet, apiSend } from '@/api/client'
import { useFormat } from '@/i18n/format'
import { saleOrder, type BookRequest } from '@/proposalOrders'
import ProposalRow from '@/components/ProposalRow.vue'

interface Move { plan_id: string; instrument_id: string; name: string; old_amount: string; new_amount: string }
interface Sale {
  status?: string; name?: string; quantity?: string; price?: string; price_date?: string; proceeds?: string
  gain?: string; fee?: string; tax?: string; net?: string; estimated?: boolean
}
interface Payload {
  key: string; name: string; as_of: string; weight: string; threshold: string; look_through: string | null
  via: string[]; not_looked_through: string[]
  redirect: { moves: Move[]; months_after?: number | null; months_before?: number | null; reason?: string } | null
  sale: Sale | null
}
interface Item {
  status: string
  proposal: { id: string; payload: Payload }
  response: { payload: { reason: string } } | null
}
interface Result { status: string; items: Item[]; unassessed?: { instrument_id: string; name: string }[] }
const props = defineProps<{ portfolioId: string }>()
const emit = defineEmits<{ book: [request: BookRequest] }>()
const { t } = useI18n()
const { number, day } = useFormat()
const money = (s: string) => number(s, { style: 'currency', currency: 'EUR' })
const percent = (s: string) => number(s, { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 })
const result = ref<Result | null>(null)
const busy = ref(false)
const error = ref(false)
const items = computed(() => result.value?.items ?? [])
const unassessed = computed(() => result.value?.unassessed ?? [])
function taxEffect(p: Payload) {
  const tax = p.sale && p.sale.status !== 'not_modelled' ? t('proposals.saleTax', { tax: money(p.sale.tax ?? '0') }) : t('proposals.saleTaxUnknown')
  return p.redirect?.moves.length ? `${t('proposals.redirectNoTax')} ${tax}` : tax
}
let generation = 0
async function load() {
  const n = ++generation
  const pid = props.portfolioId
  try {
    let next = await apiGet<Result>(`/portfolios/${pid}/concentration`)
    if (next.status === 'none') next = await apiSend<Result>('POST', `/portfolios/${pid}/concentration/evaluate`)
    if (n === generation) result.value = next
  } catch { /* advisory card: a failed load shows nothing */ }
}
async function respond(item: Item, action: 'accepted' | 'dismissed', reason: string) {
  busy.value = true; error.value = false
  try {
    result.value = await apiSend<Result>('POST', `/portfolios/${props.portfolioId}/concentration/${item.proposal.id}/response`, { action, reason })
    // Accepted: a savings-plan redirect is shown as settings to change (no booking); without one the sale opens the form (#393).
    if (action === 'accepted' && !item.proposal.payload.redirect?.moves.length) book(item)
  }
  catch { error.value = true } finally { busy.value = false }
}
function book(item: Item) {
  const p = item.proposal.payload
  const order = saleOrder(p.sale, p.key, p.name)
  if (order) emit('book', { proposalId: item.proposal.id, orders: [order] })
}
watch(() => props.portfolioId, () => { result.value = null; void load() })
onMounted(() => { void load() })
</script>

<template>
  <ProposalRow
    v-for="item in items"
    :key="item.proposal.id"
    data-testid="concentration-proposal"
    :title="$t('concentration.title', { name: item.proposal.payload.name })"
    :trigger="$t('concentration.trigger', { name: item.proposal.payload.name, weight: percent(item.proposal.payload.weight), threshold: percent(item.proposal.payload.threshold) })"
    :tax="taxEffect(item.proposal.payload)"
    :status-text="$t(`concentration.${item.status}`)"
    :answerable="item.status === 'open'"
    :answered="item.status !== 'open'"
    :busy="busy"
    :error="error ? $t('concentration.error') : ''"
    expandable
    @respond="(action, reason) => respond(item, action, reason)"
  >
    <p>{{ $t('concentration.asOf', { day: day(item.proposal.payload.as_of) }) }}</p>
    <p v-if="item.proposal.payload.look_through">
      {{ $t('concentration.lookThrough') }}
    </p>
    <p v-if="item.proposal.payload.not_looked_through.length">
      {{ $t('concentration.notLookedThrough') }}
    </p>
    <h4>{{ $t('concentration.redirectTitle') }}</h4>
    <template v-if="item.proposal.payload.redirect?.moves.length">
      <p>{{ $t('concentration.redirectIntro') }}</p>
      <ul>
        <li
          v-for="m in item.proposal.payload.redirect.moves"
          :key="m.plan_id"
        >
          {{ $t('concentration.move', { name: m.name, old: money(m.old_amount), new: money(m.new_amount) }) }}
        </li>
      </ul>
      <p v-if="item.proposal.payload.redirect.months_after != null">
        {{ $t('concentration.months', { months: item.proposal.payload.redirect.months_after }) }}
      </p>
      <p v-else>
        {{ $t('concentration.monthsNever') }}
      </p>
      <p v-if="item.proposal.payload.redirect.months_before == null">
        {{ $t('concentration.monthsUnchangedNever') }}
      </p>
      <p v-else>
        {{ $t('concentration.monthsUnchanged', { months: item.proposal.payload.redirect.months_before }) }}
      </p>
    </template>
    <p v-else>
      {{ $t('concentration.noRedirect') }}
    </p>
    <h4>{{ $t('concentration.saleTitle') }}</h4>
    <p v-if="!item.proposal.payload.sale || item.proposal.payload.sale.status === 'not_modelled'">
      {{ $t('concentration.saleNotModelled') }}
    </p>
    <template v-else>
      <p>{{ $t('concentration.sale', { quantity: number(item.proposal.payload.sale.quantity ?? '0', { maximumFractionDigits: 12 }), name: item.proposal.payload.sale.name, price: money(item.proposal.payload.sale.price ?? '0'), day: day(item.proposal.payload.sale.price_date ?? '') }) }}</p>
      <p>{{ $t('concentration.saleFigures', { gain: money(item.proposal.payload.sale.gain ?? '0'), fee: money(item.proposal.payload.sale.fee ?? '0'), tax: money(item.proposal.payload.sale.tax ?? '0'), net: money(item.proposal.payload.sale.net ?? '0') }) }}</p>
      <p v-if="item.proposal.payload.sale.estimated">
        {{ $t('concentration.estimateNotice') }}
      </p>
    </template>
    <p>{{ $t('concentration.alternative') }}</p>
    <p>{{ $t('concentration.disclaimer') }}</p>
    <template v-if="item.response">
      <p>{{ $t('concentration.recordedReason', { reason: item.response.payload.reason }) }}</p>
      <p
        v-if="item.status === 'accepted' && item.proposal.payload.redirect?.moves.length"
        data-testid="concentration-redirect-accepted"
      >
        {{ $t('concentration.redirectAccepted') }}
      </p>
      <button
        v-if="item.status === 'accepted' && item.proposal.payload.sale && item.proposal.payload.sale.status !== 'not_modelled'"
        type="button"
        data-testid="concentration-book-sale"
        @click="book(item)"
      >
        {{ $t('concentration.bookSale') }}
      </button>
    </template>
  </ProposalRow>
  <ProposalRow
    v-for="f in unassessed"
    :key="f.instrument_id"
    data-testid="concentration-unassessed"
    :title="f.name"
    :trigger="$t('concentration.unassessed')"
  />
</template>
