<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { apiGet, apiSend } from '@/api/client'
import { useFormat } from '@/i18n/format'
import { saleOrder, type BookRequest } from '@/proposalOrders'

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
interface Result { status: string; items: Item[] }
const props = defineProps<{ portfolioId: string }>()
const emit = defineEmits<{ book: [request: BookRequest] }>()
const { number, day } = useFormat()
const money = (s: string) => number(s, { style: 'currency', currency: 'EUR' })
const percent = (s: string) => number(s, { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 })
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
    let next = await apiGet<Result>(`/portfolios/${pid}/concentration`)
    if (next.status === 'none') next = await apiSend<Result>('POST', `/portfolios/${pid}/concentration/evaluate`)
    if (n === generation) result.value = next
  } catch { /* advisory card: a failed load shows nothing */ }
}
async function respond(item: Item, action: 'accepted' | 'dismissed') {
  const reason = (reasons.value[item.proposal.id] ?? '').trim()
  if (!reason) return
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
  <section
    v-for="item in items"
    :key="item.proposal.id"
    class="concentration"
    data-testid="concentration-proposal"
  >
    <h2>{{ $t('concentration.title', { name: item.proposal.payload.name }) }}</h2>
    <p
      v-if="error"
      role="alert"
    >
      {{ $t('concentration.error') }}
    </p>
    <p><strong>{{ $t(`concentration.${item.status}`) }}</strong></p>
    <p>{{ $t('concentration.trigger', { name: item.proposal.payload.name, weight: percent(item.proposal.payload.weight), threshold: percent(item.proposal.payload.threshold) }) }}</p>
    <p>{{ $t('concentration.asOf', { day: day(item.proposal.payload.as_of) }) }}</p>
    <p v-if="item.proposal.payload.look_through">
      {{ $t('concentration.lookThrough') }}
    </p>
    <p v-if="item.proposal.payload.not_looked_through.length">
      {{ $t('concentration.notLookedThrough') }}
    </p>
    <h3>{{ $t('concentration.redirectTitle') }}</h3>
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
    <h3>{{ $t('concentration.saleTitle') }}</h3>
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
    <form
      v-if="item.status === 'open'"
      @submit.prevent
    >
      <label :for="`conc-reason-${item.proposal.id}`">{{ $t('concentration.reason') }}</label>
      <textarea
        :id="`conc-reason-${item.proposal.id}`"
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
          {{ $t('concentration.accept') }}
        </button>
        <button
          type="button"
          :disabled="busy || !(reasons[item.proposal.id] ?? '').trim()"
          @click="respond(item, 'dismissed')"
        >
          {{ $t('concentration.dismiss') }}
        </button>
      </div>
    </form>
    <template v-else-if="item.response">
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
  </section>
</template>

<style scoped>
.concentration { border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: 1rem; margin-block: 1rem; overflow-wrap: anywhere; }
.concentration h2 { margin-top: 0; }
form { display: grid; gap: .5rem; justify-items: start; }
textarea { width: min(100%, 32rem); max-width: 100%; }
.actions { display: flex; flex-wrap: wrap; gap: .5rem; }
</style>
