<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiGet, apiSend } from '@/api/client'
import { decimalInput } from '@/decimal'
import { useFormat } from '@/i18n/format'
import { yearEndOrders, type BookRequest } from '@/proposalOrders'

interface Sale {
  instrument_id: string; name: string; quantity: string; price: string; price_date: string
  lots: { id: number; quantity: string; estimated: boolean }[]
  gain: string; taxable_gain: string; allowance_used: string; sell_fee: string
  buy_fee: string; later_tax_saved: string
}
interface Result {
  status: string
  proposal?: { id: string; payload: { as_of: string; allowance_before: string; estimated: boolean; sales: Sale[] } } | null
  response?: { payload: { reason: string } } | null
}
const props = defineProps<{ portfolioId: string }>()
const emit = defineEmits<{ book: [request: BookRequest] }>()
const { locale } = useI18n()
const { number, day } = useFormat()
const punctuation = { dot: '·', open: '(', close: ')' }
const money = (s: string) => number(s, { style: 'currency', currency: 'EUR' })
const result = ref<Result | null>(null)
const used = ref('')
const reason = ref('')
const busy = ref(false)
const error = ref(false)
const amount = computed(() => decimalInput(used.value, locale.value, { decimals: 2, digits: 10 }))
const visible = computed(() => result.value && !['not_real', 'out_of_season', 'none', 'disabled'].includes(result.value.status))
let generation = 0
async function load() {
  const n = ++generation
  const pid = props.portfolioId
  try {
    let next = await apiGet<Result>(`/portfolios/${pid}/year-end`)
    if (next.status === 'none') next = await apiSend<Result>('POST', `/portfolios/${pid}/year-end/evaluate`)
    if (n === generation) result.value = next
  } catch { /* advisory card: a failed load shows nothing */ }
}
async function save() {
  if (amount.value === null) return
  busy.value = true; error.value = false
  try { result.value = await apiSend<Result>('POST', `/portfolios/${props.portfolioId}/year-end/allowance`, { amount: amount.value }) }
  catch { error.value = true } finally { busy.value = false }
}
async function respond(action: 'accepted' | 'dismissed') {
  if (!result.value?.proposal || !reason.value.trim()) return
  busy.value = true; error.value = false
  try {
    const id = result.value.proposal.id
    result.value = await apiSend<Result>('POST', `/portfolios/${props.portfolioId}/year-end/${id}/response`, { action, reason: reason.value.trim() })
    // Accepted: the real-booking form opens with the proposed sale and re-buy (#393); cancelling keeps the answer.
    const orders = action === 'accepted' ? yearEndOrders(result.value.proposal?.payload.sales ?? []) : []
    if (orders.length) emit('book', { proposalId: id, orders })
  }
  catch { error.value = true } finally { busy.value = false }
}
watch(() => props.portfolioId, () => { result.value = null; void load() })
onMounted(() => { void load() })
</script>

<template>
  <section
    v-if="visible"
    class="year-end"
    data-testid="year-end-proposal"
  >
    <h2>{{ $t('yearEnd.title') }}</h2>
    <p
      v-if="error"
      role="alert"
    >
      {{ $t('yearEnd.error') }}
    </p>
    <template v-if="result?.status === 'needs_allowance'">
      <p>{{ $t('yearEnd.ask') }}</p>
      <form @submit.prevent="save">
        <label for="year-end-used">{{ $t('yearEnd.usedElsewhere') }}</label>
        <input
          id="year-end-used"
          v-model="used"
          inputmode="decimal"
          required
        >
        <button
          type="submit"
          :disabled="busy || amount === null"
        >
          {{ $t('yearEnd.calculate') }}
        </button>
      </form>
    </template>
    <p v-else-if="result?.status === 'missing_data'">
      {{ $t('yearEnd.missingData') }}
    </p>
    <p v-else-if="result?.status === 'not_modelled'">
      {{ $t('yearEnd.notModelled') }}
    </p>
    <template v-else-if="result?.proposal">
      <p><strong>{{ $t(`yearEnd.${result.status}`) }}</strong> {{ punctuation.dot }} {{ $t('yearEnd.trigger', { amount: money(result.proposal.payload.allowance_before) }) }}</p>
      <p>{{ $t('yearEnd.asOf', { day: day(result.proposal.payload.as_of) }) }}</p>
      <article
        v-for="sale in result.proposal.payload.sales"
        :key="sale.instrument_id"
        class="sale"
      >
        <h3>{{ sale.name }} {{ punctuation.open }}{{ sale.instrument_id }}{{ punctuation.close }}</h3>
        <p>{{ $t('yearEnd.trade', { quantity: number(sale.quantity, { maximumFractionDigits: 12 }), price: money(sale.price), day: day(sale.price_date) }) }}</p>
        <ul>
          <li
            v-for="lot in sale.lots"
            :key="lot.id"
          >
            {{ $t('yearEnd.lot', { id: lot.id, quantity: number(lot.quantity, { maximumFractionDigits: 12 }) }) }} <span v-if="lot.estimated">{{ $t('yearEnd.estimated') }}</span>
          </li>
        </ul>
        <p>{{ $t('yearEnd.figures', { gain: money(sale.gain), taxable: money(sale.taxable_gain), allowance: money(sale.allowance_used) }) }}</p>
        <p>{{ $t('yearEnd.costs', { sell: money(sale.sell_fee), buy: money(sale.buy_fee), saved: money(sale.later_tax_saved) }) }}</p>
      </article>
      <p v-if="result.proposal.payload.estimated">
        {{ $t('yearEnd.estimateNotice') }}
      </p>
      <p>{{ $t('yearEnd.lossNotice') }}</p>
      <p>{{ $t('yearEnd.savingAssumption') }}</p>
      <p>{{ $t('yearEnd.alternative') }}</p>
      <p>{{ $t('yearEnd.disclaimer') }}</p>
      <form
        v-if="result.status === 'open'"
        @submit.prevent
      >
        <label for="year-end-reason">{{ $t('yearEnd.reason') }}</label>
        <textarea
          id="year-end-reason"
          v-model="reason"
          maxlength="2000"
          required
        />
        <div class="actions">
          <button
            type="button"
            :disabled="busy || !reason.trim()"
            @click="respond('accepted')"
          >
            {{ $t('yearEnd.accept') }}
          </button>
          <button
            type="button"
            :disabled="busy || !reason.trim()"
            @click="respond('dismissed')"
          >
            {{ $t('yearEnd.dismiss') }}
          </button>
        </div>
      </form>
      <p v-else-if="result.response">
        {{ $t('yearEnd.recordedReason', { reason: result.response.payload.reason }) }}
      </p>
    </template>
  </section>
</template>

<style scoped>
.year-end { border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: 1rem; margin-block: 1rem; overflow-wrap: anywhere; }
.year-end h2 { margin-top: 0; }
.sale + .sale { border-top: 1px solid var(--color-border); }
form { display: grid; gap: .5rem; justify-items: start; }
input, textarea { max-width: 100%; }
textarea { width: min(100%, 32rem); }
.actions { display: flex; flex-wrap: wrap; gap: .5rem; }
</style>
