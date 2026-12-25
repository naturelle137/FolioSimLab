<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import * as echarts from 'echarts'
import { activeTheme, chartBase } from '@/theme'
import { apiGet, apiSend } from '@/api/client'
import { tabKeydown } from '@/a11y'
import { decisionReason } from '@/decisionReason'
import BrandLogo from '@/components/BrandLogo.vue'
import OnboardingHint from '@/components/OnboardingHint.vue'
import KindBadge from '@/components/KindBadge.vue'
import PortfolioActions from '@/components/PortfolioActions.vue'
import CrisisPanel from '@/components/CrisisPanel.vue'
import ExplanationPanel from '@/components/ExplanationPanel.vue'
import ProjectionPanel from '@/components/ProjectionPanel.vue'
import WithdrawalReport from '@/components/WithdrawalReport.vue'
import RealBookingDialog from '@/components/RealBookingDialog.vue'
import ReconcileDialog from '@/components/ReconcileDialog.vue'
import VorabpauschaleCard, { type VorabItem } from '@/components/VorabpauschaleCard.vue'
import OpenItems from '@/components/OpenItems.vue'
import TaxYearCard, { type TaxYear } from '@/components/TaxYearCard.vue'
import type { Expected, ExpectedDividend } from '@/openItems'
import SplitClosedDayNotice from '@/components/SplitClosedDayNotice.vue'
import EventNotices, { type EventNotice } from '@/components/EventNotices.vue'
import StrategyTab from '@/components/StrategyTab.vue'
import SavingsPlansCard from '@/components/SavingsPlansCard.vue'
import AlternativesPanel from '@/components/AlternativesPanel.vue'
import DepotSummaryCard, { type DepotSummary } from '@/components/DepotSummaryCard.vue'
import ConcentrationProposal from '@/components/ConcentrationProposal.vue'
import MarketWatchProposal from '@/components/MarketWatchProposal.vue'
import YearEndProposal from '@/components/YearEndProposal.vue'
import type { BookRequest } from '@/proposalOrders'
import { monthText, planOfCause } from '@/savingsPlans'
import type { Instrument } from '@/instruments'
import { useFormat } from '@/i18n/format'

interface WithdrawalPlan { mode: 'fixed' | 'percent' | 'indexed'; amount: string; rate: string | null; indexation: string | null; day: number; start: string; end: string | null }
interface FeeProfile { name: string; flat: string; percent: string; minimum: string; maximum: string | null; savings_plan_flat: string; savings_plan_percent: string; free_savings_plans: boolean; is_example: boolean; venue_fee?: string; stock_savings_plan_flat?: string; stock_savings_plan_percent?: string; stock_reinvest_flat?: string; stock_reinvest_percent?: string }
interface Portfolio { portfolio_id: string; name: string; kind: 'real' | 'simulation'; archived: boolean; auto_confirm_savings?: boolean; expected_savings?: Expected[]; expected_dividends?: ExpectedDividend[]; vorabpauschale?: VorabItem[]; tax_year?: TaxYear | null; config: { start_date?: string; instruments?: string[]; dividend_mode?: string; strategy: { kind: string }; broker_profile?: string; fee_profile?: FeeProfile | null; withdrawal?: WithdrawalPlan | null }; withdrawal_status?: string | null; not_simulatable?: { instrument_id: string; name: string; currency: string }[]; last_day: string | null; total_value: string | null; unpriced_positions: number }
interface Point { day: string; value: string }
/** A tax flag that names its instrument and year. */
interface TaxNotice { code: string; instrument_id: string; name: string; year: number }
interface Performance { metrics: Record<string, string | null>; valuations: { day: string; value: string | null; flags: string[]; split_closed_day_instruments?: { instrument_id: string; name: string }[] }[]; series: Point[]; tax_notices?: TaxNotice[]; event_notices?: EventNotice[] }
interface Compared { portfolio_id: string; series: Point[]; metrics: Performance['metrics']; split_closed_day_valuations: Performance['valuations'] }
interface Decision { id: string; config_version: number; day: string; kind: string; outcome: string; reason_key: string | null; payload: Record<string, unknown> }
interface Holding { name?: string; isin?: string | null; price?: string | null; price_date?: string | null; price_age?: number | null; day_change?: string | null; gain_percent?: string | null; instrument_id: string; quantity: string; cost: string; value: string | null; pnl: string | null; weight: string | null; price_status: string; price_manual?: boolean; price_derived?: boolean; tradable?: boolean; cost_basis_averaged?: boolean; lots: { id: number; acquired_unknown?: boolean; acquired_at: string; quantity: string; cost: string; currency: string }[] }
interface Risk { status: 'ok' | 'empty' | 'incomplete' | 'price_changed'; as_of: string | null; unpriced: string[]; top_n?: Record<string, string>; herfindahl?: string; currency?: Record<string, string>; asset_type?: Record<string, string>; sector?: Record<string, string>; not_looked_through?: string[]; look_through?: boolean; country?: Record<string, string>; holdings?: { instrument_id: string; as_of: string; source: string; unknown: string }[]; inconsistent_holdings?: string[] }
interface Event { sequence: number; event_time: string; type: string; payload: Record<string, unknown>; causation_id?: string | null; origin?: 'real' | 'estimate' | null; reversed_by?: number | null; reversible?: boolean; savings_plan_execution?: boolean; unverified?: boolean }
interface Job { job_id: string; state: string; done_days: number; total_days: number; error: string | null; error_params?: Record<string, string> | null }
defineProps<{ section?: string }>()
const { t, te } = useI18n()
const label = (key: string) => te(key) ? t(key) : t('portfolio.unknown')
const CORPORATE_ACTIONS = ['spin_off', 'stock_merger', 'cash_merger', 'delisting']
const rationale = (d: Decision) => {
  const r = decisionReason(d.reason_key, d.payload.rationale, te)
  if (r) return r.weight ? t(r.key, { weight: percent(r.weight) }) : t(r.key)
  // Corporate actions come from the market data, so no strategy rationale exists for them.
  return CORPORATE_ACTIONS.includes(d.kind) && d.outcome === 'executed' ? t('portfolio.corporateAction') : ''
}
// Buys record whether they ran under savings-plan conditions (older records do not).
const execution = (d: Decision) => d.payload.execution === 'savings_plan' || d.payload.execution === 'order'
  ? t(`portfolio.execution.${d.payload.execution}`, { amount: money(String(d.payload.amount)) })
  : ''
/** "Savings plan 2 · SYN1 · 03.2024" for what a per-instrument plan booked. */
const planText = (id: string, month: string, instrument?: unknown) => [
  t('savingsPlans.number', { id }), instrument ? String(instrument) : '', monthText(month),
].filter(Boolean).join(' · ')
const eventPlan = (e: Event) => {
  const p = planOfCause(e.causation_id)
  return p ? planText(p.id, p.month) : ''
}
const decisionPlan = (d: Decision) => d.payload.savings_plan_id
  ? planText(String(d.payload.savings_plan_id), String(d.payload.month), d.payload.instrument_id)
  : ''
const fieldLabel = (key: string) => te(`portfolio.fields.${key}`) ? t(`portfolio.fields.${key}`) : key
const fieldValue = (key: string, v: unknown): string => {
  if (v == null) return '–'
  if (key === 'reason_key' && typeof v === 'string') return label(`portfolio.reasons.${v}`)
  if (key === 'reason' && v === 'dividend_now_expected') return t('portfolio.origin.dividendNowExpected')
  if (key === 'action' && typeof v === 'string') return label(`portfolio.actions.${v}`)
  if (key === 'kind' && typeof v === 'string') return label(`portfolio.taxKinds.${v}`)
  // Identifiers stay verbatim, also all-digit ones such as a WKN.
  if (key.endsWith('instrument_id')) return String(v)
  // A calendar year takes no thousands separator.
  if (key === 'year' || key === 'vorab_year') return String(v)
  // Ratios and shares of cost must not be rounded to two places.
  if (key === 'ratio' && typeof v === 'string') return number(v, { maximumFractionDigits: 10 })
  if (key === 'cost_share' && typeof v === 'string') return number(v, { style: 'percent', maximumFractionDigits: 8 })
  if (typeof v === 'string' && /^-?\d+(\.\d+)?$/.test(v)) return number(v)
  if (typeof v === 'string' && /^\d{4}-\d{2}-\d{2}/.test(v)) return day(v)
  if (typeof v === 'number') return number(v)
  if (typeof v === 'boolean') return t(v ? 'portfolio.yes' : 'portfolio.no')
  // Ledger money (`{ amount, currency }`) is shown as an amount, not as JSON.
  if (typeof v === 'object' && v !== null && 'amount' in v && typeof (v as { amount: unknown }).amount === 'string') return money((v as { amount: string }).amount)
  return typeof v === 'object' ? JSON.stringify(v) : String(v)
}
const fields = (o: Record<string, unknown>) => Object.entries(o).map(([k, v]) => ({ key: k, name: fieldLabel(k), text: fieldValue(k, v) }))
const splits = (r: Risk) => [
  { key: 'currency', title: t('portfolio.risk.currency'), rows: Object.entries(r.currency ?? {}).map(([k, v]) => ({ k, name: k === 'unknown' ? t('portfolio.risk.unknown') : k, v })) },
  { key: 'assetType', title: t('portfolio.risk.assetType'), rows: Object.entries(r.asset_type ?? {}).map(([k, v]) => ({ k, name: t(`portfolio.risk.${k}`), v })) },
  { key: 'sector', title: t('portfolio.risk.sector'), rows: Object.entries(r.sector ?? {}).map(([k, v]) => ({ k, name: k === 'unknown' ? t('portfolio.risk.unknown') : k, v })) },
  ...(r.country ? [{ key: 'country', title: t('portfolio.risk.country'), rows: Object.entries(r.country).map(([k, v]) => ({ k, name: k === 'unknown' ? t('portfolio.risk.unknown') : k, v })) }] : []),
]
// Dividends a late booking could not correct (#241): flagged on the card, not only in the explanation.
const uncorrected = (d: Decision) => String(d.payload.unadjusted_dividends ?? d.payload.received_share_dividends ?? '')
// Positions a withdrawal did not sell, because the sale would bring no more than its fee (#292).
const leftOut = (d: Decision) => (Array.isArray(d.payload.left_out) ? d.payload.left_out : []).join(', ')
// The booking a proposal led to (#393): which entries, for which proposal.
const proposalBooked = (d: Decision) => {
  if (d.kind !== 'proposal_booking') return ''
  const proposal = decisions.value.find(x => x.id === d.payload.proposal_id)
  const sequences = (Array.isArray(d.payload.sequences) ? d.payload.sequences : []).join(', ')
  return t('portfolio.proposalBooked', { sequences, proposal: proposal ? day(proposal.day) : '' })
}
const alternatives = (d: Decision) => (Array.isArray(d.payload.alternatives) ? d.payload.alternatives : []) as Record<string, unknown>[]
const punctuation = { colon: ':', dot: '·', dash: '–', open: '(', close: ')' }
const route = useRoute()
const router = useRouter()
const portfolios = ref<Portfolio[]>([])
const performance = ref<Record<string, Performance>>({})
const decisions = ref<Decision[]>([])
const indexedDecisions = computed(() => decisions.value.map((d, n) => ({ d, n })))
const routineKind = (d: Decision) => (d.outcome === 'expected' && d.kind === 'dividend') || d.outcome === 'executed' && (d.kind === 'opening' || d.kind === 'savings_plan' || d.kind === 'dividend_reinvest' || (d.kind === 'dividend' && Number(d.payload.reinvest) > 0))
const importantDecisions = computed(() => indexedDecisions.value.filter(({ d }) => !routineKind(d)).sort((a, b) => Number(!['proposal', 'strategy'].includes(a.d.kind)) - Number(!['proposal', 'strategy'].includes(b.d.kind))))
const routineGroups = computed(() => [...new Set(indexedDecisions.value.filter(({ d }) => routineKind(d)).map(({ d }) => d.kind))].map(kind => ({ kind, items: indexedDecisions.value.filter(({ d }) => routineKind(d) && d.kind === kind) })))
const latestDecisions = ref<Record<string, Decision | undefined>>({})
/** Start screen figures per depot; a depot whose summary failed counts as a simulation. */
const summaries = ref<Record<string, DepotSummary | undefined>>({})
const realDepots = computed(() => portfolios.value.map(p => summaries.value[p.portfolio_id]).filter((x): x is DepotSummary => x?.kind === 'real'))
const simulations = computed(() => portfolios.value.filter(p => summaries.value[p.portfolio_id]?.kind !== 'real'))
const holdings = ref<Holding[]>([])
const journal = ref<Event[]>([])
const statusInstruments = ref<Instrument[]>([])
const booking = ref(false)
const reconciling = ref(false)
const bookRequest = ref<BookRequest | null>(null)
// An accepted proposal opens the real-booking form (journal tab) with its order (#393).
function openBooking(request: BookRequest) {
  bookRequest.value = request
  booking.value = true
  tab.value = 'journal'
}
/** The instruments a real booking can name: those of the depot. */
const depotInstruments = computed(() => {
  const ids = new Set([...(selected.value?.config.instruments ?? []), ...holdings.value.map(h => h.instrument_id)])
  return statusInstruments.value.filter(i => ids.has(i.instrument_id))
})
// The open-items list leads to the form on the Vorabpauschale card above the tabs (#404).
function showDebit(year: number) {
  const card = document.querySelector(`[data-testid="vorab-${year}"]`)
  card?.scrollIntoView({ block: 'start' })
  card?.querySelector('input')?.focus({ preventScroll: true })
}
async function reverseBooking(e: Event) {
  await apiSend('POST', `/portfolios/${id.value}/real-bookings/${e.sequence}/reverse`, {})
  await load()
}
const risk = ref<Risk | null>(null)
/** Value, change and gain of a real depot: the first line of its page (#403). */
const headline = ref<DepotSummary | null>(null)
const lookThrough = ref(false)
async function loadRisk() {
  risk.value = await apiGet<Risk>(`/portfolios/${id.value}/risk${lookThrough.value ? '?look_through=true' : ''}`).catch(() => null)
}
const comparison = ref<{ portfolio_id: string; series: Point[] }[]>([])
const freshness = ref(false)
const failed = ref(false)
const loading = ref(true)
const filter = ref('')
const TABS = ['overview', 'positions', 'journal', 'decisions', 'analysis', 'strategy'] as const
const tab = ref<(typeof TABS)[number]>('overview')
const date = ref('')
const job = ref<Job | null>(null)
const chart = ref<HTMLElement>()
let plot: echarts.ECharts | undefined
let timer: ReturnType<typeof setTimeout> | undefined
const id = computed(() => typeof route.params.id === 'string' ? route.params.id : '')
const selected = computed(() => portfolios.value.find(p => p.portfolio_id === id.value))
const metrics = computed(() => performance.value[id.value]?.metrics ?? {})
// The stored split error gets its own notice with days and instruments (#273).
const SPLIT_FLAG = 'performance.split_closed_day_value'
// Flags shown with their instrument and year instead of as a general note (#302).
const START_PRICE_FLAG = 'vorabpauschale_start_price_late'
const startPriceNotices = computed(() => performance.value[id.value]?.tax_notices?.filter(n => n.code === START_PRICE_FLAG) ?? [])
const flags = computed(() => [...new Set(performance.value[id.value]?.valuations.flatMap(v => v.flags) ?? [])].filter(f => f !== SPLIT_FLAG && f !== START_PRICE_FLAG))
const types = computed(() => [...new Set(journal.value.map(e => e.type))])
const filtered = computed(() => journal.value.filter(e => !filter.value || e.type === filter.value))
const { number, day: formatDay } = useFormat()
const feePercent = (v: string) => number(v, { style: 'percent', maximumFractionDigits: 4 })
/** Fee values the simulation used; portfolios created before snapshots existed use the example profile. */
const feeSummary = computed(() => {
  const f = selected.value?.config.fee_profile
  if (!f) return t('portfolio.fees.legacy', { id: selected.value?.config.broker_profile ?? '' })
  const order = t('portfolio.fees.order', { flat: money(f.flat), percent: feePercent(f.percent), minimum: money(f.minimum) })
  const max = f.maximum == null ? '' : t('portfolio.fees.maximum', { maximum: money(f.maximum) })
  const plan = f.free_savings_plans ? t('portfolio.fees.savingsFree') : t('portfolio.fees.savings', { flat: money(f.savings_plan_flat), percent: feePercent(f.savings_plan_percent) })
  // Separate prices of equities and the venue fee are stored only when the profile sets them.
  const extra: string[] = []
  const price = (flat?: string, percent?: string) => ({ flat: money(flat ?? '0'), percent: feePercent(percent ?? '0') })
  if (f.stock_savings_plan_flat != null || f.stock_savings_plan_percent != null) extra.push(t('portfolio.fees.stockSavings', price(f.stock_savings_plan_flat, f.stock_savings_plan_percent)))
  if (f.stock_reinvest_flat != null || f.stock_reinvest_percent != null) extra.push(t('portfolio.fees.reinvest', price(f.stock_reinvest_flat, f.stock_reinvest_percent)))
  if (f.venue_fee) extra.push(t('portfolio.fees.venue', { fee: money(f.venue_fee) }))
  return [t('portfolio.fees.summary', { name: f.name, order, max, plan }), ...extra].join('; ')
})
const plan = computed(() => selected.value?.config.withdrawal ?? null)
const planSummary = computed(() => {
  const w = plan.value
  if (!w) return ''
  const text = t(`portfolio.withdrawalPlan.${w.mode}`, { amount: money(w.amount), rate: number(w.rate), indexation: number(w.indexation), day: w.day })
  const period = w.end ? t('portfolio.withdrawalPlan.period', { start: monthText(w.start), end: monthText(w.end) }) : t('portfolio.withdrawalPlan.periodOpen', { start: monthText(w.start) })
  return `${text}; ${period}`
})
/** Status of the plan at the simulation's last day; a shortfall comes from the decision log. */
const planStatus = computed(() => {
  const w = plan.value
  if (!w) return ''
  const shortfall = decisions.value.find(d => d.kind === 'withdrawal' && d.outcome === 'shortfall')
  if (selected.value?.withdrawal_status === 'shortfall' || shortfall) return t('portfolio.withdrawalPlan.shortfall', { month: shortfall ? monthText(shortfall.day) : '–' })
  const last = selected.value?.last_day?.slice(0, 7)
  if (!last || last < w.start) return t('portfolio.withdrawalPlan.notStarted')
  return t(w.end && last > w.end ? 'portfolio.withdrawalPlan.ended' : 'portfolio.withdrawalPlan.active')
})
/** Payments the investor added because cash did not cover the tax on the Vorabpauschale. */
const taxShortfalls = computed(() => decisions.value.filter(d => d.kind === 'tax_shortfall').map(d => ({
  id: d.id,
  text: t('portfolio.taxShortfall', { year: String(d.payload.year), tax: money(String(d.payload.tax)), cash: money(String(d.payload.cash_before)), amount: money(String(d.payload.amount)) }),
})))
/** Affected days of one portfolio, each with its instruments. */
const splitLines = (pid: string) => (performance.value[pid]?.valuations ?? []).filter(v => v.flags.includes(SPLIT_FLAG)).map(v =>
  `${day(v.day)}${punctuation.colon} ${(v.split_closed_day_instruments ?? []).map(i => `${i.name} (${i.instrument_id})`).join(', ')}`)
/** The overview shows every portfolio's values and the comparison chart. */
const overviewSplitLines = computed(() => portfolios.value.flatMap(p => splitLines(p.portfolio_id).map(line => `${p.name}${punctuation.colon} ${line}`)))
const money = (v: string | number | null | undefined) => number(v, { style: 'currency', currency: 'EUR' })
const percent = (v: string | number | null | undefined) => number(v, { style: 'percent' })
const day = (v: string | null) => v ? formatDay(v) : '–'
const signed = (v: string | null) => v == null ? '–' : number(v, { style: 'currency', currency: 'EUR', signDisplay: 'exceptZero' })
const signedPercent = (v: string | null) => v == null ? '' : number(v, { style: 'percent', signDisplay: 'exceptZero' })
const tone = (v: string | null) => v == null || Number(v) === 0 ? '' : Number(v) > 0 ? 'ok' : 'error'
const headlineChanges = computed(() => headline.value ? [
  { key: 'today', label: t('portfolio.depot.today'), amount: headline.value.change, pct: headline.value.change_pct },
  { key: 'gain', label: t('portfolio.depot.sincePurchase'), amount: headline.value.unrealised, pct: headline.value.unrealised_pct },
] : [])
// A slower, older load must not overwrite the page the user has moved on to.
let generation = 0
async function load() {
  const current = ++generation
  const pid = id.value
  loading.value = true
  failed.value = false
  try {
    const list = await apiGet<Portfolio[]>('/portfolios')
    if (current !== generation) return
    // An archived portfolio is not listed, but its page still opens (to restore or delete it).
    if (pid && !list.some(p => p.portfolio_id === pid)) {
      const one = await apiGet<Portfolio>(`/portfolios/${pid}`).catch(() => undefined)
      if (one) list.push(one)
    }
    // The overview sorts real depots from simulations by their summary, so it waits for those.
    const sums = pid ? [] : await Promise.all(list.map(p => apiGet<DepotSummary>(`/portfolios/${p.portfolio_id}/summary`).catch(() => undefined)))
    if (current !== generation) return
    summaries.value = Object.fromEntries(list.map((p, i) => [p.portfolio_id, sums[i]]))
    portfolios.value = list
    // The portfolio page needs its own portfolio only; on the overview one comparison
    // request computes each portfolio once. Neither needs the daily net liquidation values.
    const [stats, status] = await Promise.all([
      pid
        ? apiGet<Performance>(`/portfolios/${pid}/performance?net_values=false`).then(own => ({ own: { [pid]: own }, series: [] }))
        : overview(list),
      apiGet<{ instruments: (Instrument & { state: string })[] }>('/data/status'),
    ])
    if (current !== generation) return
    performance.value = stats.own
    comparison.value = stats.series
    freshness.value = status.instruments.some(i => i.state !== 'ok')
    statusInstruments.value = status.instruments
    if (!pid) {
      const logs = await Promise.all(list.map(p => apiGet<Decision[]>(`/portfolios/${p.portfolio_id}/decisions`)))
      if (current !== generation) return
      latestDecisions.value = Object.fromEntries(list.map((p, i) => [p.portfolio_id, logs[i]?.filter(d => d.kind === 'strategy').at(-1)]))
    } else {
      const own = list.find(p => p.portfolio_id === pid)
      const figures = own?.kind === 'real' ? await apiGet<DepotSummary>(`/portfolios/${pid}/summary`).catch(() => null) : null
      if (current !== generation) return
      headline.value = figures?.value === undefined ? null : figures
      await loadRisk()
      const details = await Promise.all([
        apiGet<Holding[]>(`/portfolios/${pid}/holdings`), apiGet<Event[]>(`/portfolios/${pid}/journal`), apiGet<Decision[]>(`/portfolios/${pid}/decisions`),
      ])
      if (current !== generation) return
      ;[holdings.value, journal.value, decisions.value] = details
    }
  } catch { if (current === generation) failed.value = true } finally { if (current === generation) loading.value = false }
}
async function overview(list: Portfolio[]) {
  if (!list.length) return { own: {}, series: [] }
  const result = await apiGet<{ portfolios: Compared[] }>(`/compare?ids=${list.map(p => p.portfolio_id).join(',')}&details=true`)
  return {
    own: Object.fromEntries(result.portfolios.map(p => [p.portfolio_id, { metrics: p.metrics, valuations: p.split_closed_day_valuations, series: [] }])),
    series: result.portfolios.map(p => ({ portfolio_id: p.portfolio_id, series: p.series })),
  }
}
/** The price date a take-over was valued with; a manual price has neither date nor bar. */
const openingPrice = (d: Decision) => {
  if (d.kind !== 'opening') return ''
  const date = d.payload.price_date ?? String(d.payload.data_ref ?? '').split(':').at(-1)
  const values = { id: String(d.payload.instrument_id), value: money(String(d.payload.value)) }
  return date ? t('portfolio.openingValued', { ...values, date: day(String(date)) }) : t('portfolio.openingValuedManual', values)
}
// A missing price names the instrument and the day or year, a sub-cent amount the way out;
// other failures stay generic.
const jobError = computed(() => {
  if (job.value?.error?.startsWith('sim.amount_not_cent_exact:')) return t('portfolio.amountNotCentExact')
  if (job.value?.error?.startsWith('sim.vorab_price_missing:') && job.value.error_params) return t('portfolio.vorabPriceMissing', job.value.error_params)
  const missing = /sim\.opening_price_missing:(.+):(\d{4}-\d{2}-\d{2})/.exec(job.value?.error ?? '')
  if (missing) return t('portfolio.openingPriceMissing', { id: missing[1], date: day(missing[2]!) })
  const noDay = /sim\.opening_no_trading_day:(\d{4}-\d{2}-\d{2})/.exec(job.value?.error ?? '')
  return noDay ? t('portfolio.openingNoTradingDay', { date: day(noDay[1]!) }) : t('portfolio.failed')
})
// Overview rows are indices around 1, where first-day costs show only beyond two decimals.
const chartNumber = (v: string | number) => number(v, { maximumFractionDigits: id.value ? 2 : 4 })
const cell = (v: unknown) => v === null || v === undefined ? '–' : chartNumber(v as string | number)
const chartData = computed(() => {
  const series = id.value ? [{ name: selected.value?.name, data: performance.value[id.value]?.valuations.map(v => [v.day, v.value]) ?? [] }] : comparison.value.map(p => ({ name: `${portfolios.value.find(x => x.portfolio_id === p.portfolio_id)?.name ?? ''}${portfolios.value.find(x => x.portfolio_id === p.portfolio_id)?.config.strategy.kind === 'passive' ? ` (${t('portfolio.benchmark')})` : ''}`, data: p.series.map(x => [x.day, x.value]), benchmark: portfolios.value.find(x => x.portfolio_id === p.portfolio_id)?.config.strategy.kind === 'passive' }))
  const days = [...new Set(series.flatMap(s => s.data.map(point => point[0] as string)))].sort()
  return { series, days }
})
/** Text alternative of the chart (WCAG 1.1.1): the same points as a table. */
const chartRows = computed(() => chartData.value.days.map(d => ({ day: d, values: chartData.value.series.map(s => s.data.find(point => point[0] === d)?.[1] ?? null) })))
function draw() {
  plot?.dispose()
  if (!chart.value) return
  plot = echarts.init(chart.value)
  plot.setOption(chartBase())
  const styles = getComputedStyle(document.documentElement)
  const { series, days } = chartData.value
  plot.setOption({ animation: false, color: Array.from({ length: 6 }, (_, i) => styles.getPropertyValue(`--chart-${i + 1}`)), tooltip: { trigger: 'axis' }, legend: { type: 'scroll', top: 0, textStyle: { color: styles.getPropertyValue('--color-text') } }, grid: { left: 10, right: 15, bottom: 20, top: 50, containLabel: true }, xAxis: { type: 'category', data: days, axisLabel: { hideOverlap: true, formatter: (value: string) => day(value) } }, yAxis: { type: 'value', scale: true, axisLabel: { formatter: (value: number) => chartNumber(value) } }, series: series.map(s => ({ name: s.name, data: days.map(d => s.data.find(point => point[0] === d)?.[1] ?? null), type: 'line', showSymbol: true, itemStyle: { borderWidth: 0 }, showAllSymbol: true, symbolSize: 7, connectNulls: false, lineStyle: { width: 'benchmark' in s && s.benchmark ? 4 : 2 } })) })
}
async function poll() {
  if (!job.value) return
  try { job.value = await apiGet<Job>(`/jobs/${job.value.job_id}`); if (job.value.state === 'running') timer = setTimeout(poll, 500); else if (job.value.state === 'done') await load() } catch { failed.value = true }
}
async function advance(to: string | null) {
  try { job.value = await apiSend<Job>('POST', `/portfolios/${id.value}/advance`, { to }); await poll() } catch { failed.value = true }
}
const resize = () => plot?.resize()
watch(id, () => { tab.value = 'overview'; headline.value = null; void load() })
watch([loading, chart, activeTheme], draw, { flush: 'post' })
onMounted(() => { window.addEventListener('resize', resize); void load() })
onUnmounted(() => { window.removeEventListener('resize', resize); clearTimeout(timer); plot?.dispose() })
</script>

<template>
  <div>
    <section class="card">
      <BrandLogo v-if="!id" />
      <h1>
        {{ id ? selected?.name ?? $t('portfolio.detail') : $t('views.overview.title') }}
        <KindBadge
          v-if="id && selected"
          :kind="selected.kind"
        />
      </h1>
      <template v-if="id && selected && headline">
        <dl
          class="headline"
          data-testid="depot-headline"
        >
          <div>
            <dt>{{ $t('portfolio.value') }}</dt>
            <dd class="value">
              {{ headline.value == null ? punctuation.dash : money(headline.value) }}
            </dd>
            <dd class="muted">
              {{ headline.day ? $t('portfolio.depot.asOf', { date: day(headline.day) }) : punctuation.dash }}
            </dd>
          </div>
          <div
            v-for="c in headlineChanges"
            :key="c.key"
          >
            <dt>{{ c.label }}</dt>
            <dd :class="tone(c.amount)">
              {{ signed(c.amount) }}
            </dd>
            <dd :class="tone(c.amount)">
              {{ signedPercent(c.pct) }}
            </dd>
          </div>
        </dl>
        <p
          v-for="p in headline.stale"
          :key="p.instrument_id"
          class="muted"
        >
          {{ $t('portfolio.depot.stale', { name: p.name, date: day(p.bar_date), age: p.age_days }) }}
        </p>
        <p
          v-if="headline.unpriced.length"
          class="error"
        >
          {{ $t('portfolio.depot.unpriced', { names: headline.unpriced.join(', ') }) }}
        </p>
      </template>
      <PortfolioActions
        v-if="id && selected"
        :portfolio="selected"
        @changed="load"
        @deleted="router.push('/depots')"
      />
      <p v-if="loading">
        {{ $t('portfolio.loading') }}
      </p>
      <p
        v-if="failed"
        class="error"
        role="alert"
      >
        {{ $t('portfolio.failed') }}
      </p>
      <p
        v-if="freshness"
        class="error"
      >
        {{ $t('portfolio.freshness') }} <RouterLink to="/daten">{{ $t('nav.data') }}</RouterLink>
      </p>
      <template v-if="!loading && !portfolios.length">
        <p>{{ $t('portfolio.empty') }}</p>
        <OnboardingHint />
      </template>
      <SplitClosedDayNotice
        v-if="!id && !loading"
        :title="$t('portfolio.splitClosedDay.title')"
        :lines="overviewSplitLines"
        :effect="$t('portfolio.splitClosedDay.overviewEffect')"
      />
      <template v-if="!id">
        <section
          v-if="realDepots.length"
          data-testid="real-depots"
        >
          <h2>{{ $t('portfolio.depot.realTitle') }}</h2>
          <div class="cards real">
            <DepotSummaryCard
              v-for="d in realDepots"
              :key="d.portfolio_id"
              :summary="d"
            />
          </div>
          <p class="muted">
            {{ $t('portfolio.depot.disclaimer') }}
          </p>
        </section>
        <section
          v-if="simulations.length"
          data-testid="simulations"
        >
          <h2>{{ $t('portfolio.depot.simulationsTitle') }}</h2>
          <p class="muted">
            {{ $t('portfolio.depot.simulationsNote') }}
          </p>
          <div class="cards">
            <article
              v-for="p in simulations"
              :key="p.portfolio_id"
              class="summary"
            >
              <h3><RouterLink :to="`/depots/${p.portfolio_id}`">{{ p.name }}</RouterLink> <KindBadge :kind="p.kind" /></h3>
              <p>{{ $t('portfolio.value') }}{{ punctuation.colon }} {{ p.unpriced_positions ? punctuation.dash : money(p.total_value) }}</p>
              <p>{{ $t('portfolio.twr') }} {{ percent(performance[p.portfolio_id]?.metrics.twr) }} {{ punctuation.dot }} {{ $t('portfolio.xirr') }} {{ percent(performance[p.portfolio_id]?.metrics.xirr) }}</p>
              <p>{{ $t('portfolio.drawdown') }}{{ punctuation.colon }} {{ percent(performance[p.portfolio_id]?.metrics.max_drawdown) }}</p>
              <p>{{ $t('portfolio.strategy') }}{{ punctuation.colon }} {{ label(`portfolio.strategies.${p.config.strategy.kind}`) }}</p>
              <p>{{ $t('portfolio.lastDecision') }}{{ punctuation.colon }} {{ day(latestDecisions[p.portfolio_id]?.day ?? null) }} {{ latestDecisions[p.portfolio_id] ? rationale(latestDecisions[p.portfolio_id]!) : '' }}</p>
            </article>
          </div>
        </section>
      </template>
      <div v-if="id && selected">
        <div
          class="proposals"
          role="region"
          data-testid="proposals"
          aria-labelledby="proposals-title"
        >
          <h2 id="proposals-title">
            {{ $t('proposals.title') }}
          </h2>
          <MarketWatchProposal
            :portfolio-id="id"
            @book="openBooking"
          />
          <ConcentrationProposal
            :portfolio-id="id"
            @book="openBooking"
          />
          <YearEndProposal
            :portfolio-id="id"
            @book="openBooking"
          />
        </div>
        <TaxYearCard
          v-if="selected.kind === 'real' && selected.tax_year"
          :key="id"
          :portfolio-id="id"
          :report="selected.tax_year"
          @changed="load"
        />
        <VorabpauschaleCard
          v-if="selected.kind === 'real'"
          :portfolio-id="id"
          :items="selected.vorabpauschale ?? []"
          :last-day="selected.last_day"
          @changed="load"
        />
        <p
          v-if="selected.archived"
          class="muted"
          data-testid="archived-note"
        >
          {{ $t('portfolio.archive.detail') }}
        </p>
        <p>
          <template v-if="!headline">
            {{ $t('portfolio.value') }}{{ punctuation.colon }} {{ selected.unpriced_positions ? punctuation.dash : money(selected.total_value) }} {{ punctuation.dot }}
          </template>{{ $t('portfolio.twr') }} {{ percent(metrics.twr) }} {{ punctuation.dot }} {{ $t('portfolio.xirr') }} {{ percent(metrics.xirr) }} {{ punctuation.dot }} {{ $t('portfolio.drawdown') }}{{ punctuation.colon }} {{ percent(metrics.max_drawdown) }}
        </p>
        <button
          type="button"
          :disabled="job?.state === 'running' || selected.archived"
          @click="advance(null)"
        >
          {{ $t('portfolio.advance') }}
        </button>
        <form @submit.prevent="advance(date)">
          <label>{{ $t('portfolio.until') }} <input
            v-model="date"
            type="date"
            required
          ></label> <button :disabled="job?.state === 'running' || selected.archived">
            {{ $t('portfolio.run') }}
          </button>
        </form>
        <p
          v-if="job"
          role="status"
        >
          {{ $t('portfolio.progress', { done: job.done_days, total: job.total_days, state: label(`portfolio.states.${job.state}`) }) }} <span v-if="job.state === 'failed'">{{ jobError }}</span>
        </p>
        <p
          v-if="selected.not_simulatable?.length"
          class="error"
          data-testid="not-simulatable"
        >
          {{ $t('instrument.held', { names: selected.not_simulatable.map((i) => `${i.name} (${i.instrument_id}, ${i.currency})`).join(', ') }) }}
        </p>
        <p data-testid="fee-profile">
          <strong>{{ $t('portfolio.fees.title') }}</strong>{{ punctuation.colon }} {{ feeSummary }}
        </p>
        <div
          v-if="plan"
          data-testid="withdrawal-plan"
        >
          <h2>{{ $t('portfolio.withdrawalPlan.title') }}</h2>
          <p>{{ planSummary }}</p>
          <p>{{ $t('portfolio.withdrawalPlan.status') }}{{ punctuation.colon }} <strong data-testid="withdrawal-status">{{ planStatus }}</strong></p>
          <p>{{ $t('portfolio.withdrawalPlan.hint') }}</p>
        </div>
        <p
          v-for="s in taxShortfalls"
          :key="s.id"
          data-testid="tax-shortfall"
        >
          {{ s.text }}
        </p>
        <SplitClosedDayNotice
          :title="$t('portfolio.splitClosedDay.title')"
          :lines="splitLines(id)"
          :effect="$t('portfolio.splitClosedDay.effect')"
        />
        <details
          v-if="flags.length || startPriceNotices.length"
          data-testid="data-notices"
        >
          <summary>{{ $t('portfolio.notices', { count: flags.length + startPriceNotices.length }) }}</summary>
          <p
            v-for="flag in flags"
            :key="flag"
            class="error"
          >
            {{ label(`portfolio.flags.${flag.replaceAll('.', '_')}`) }}
          </p>
          <p
            v-for="n in startPriceNotices"
            :key="`${n.instrument_id}-${n.year}`"
            class="error"
            data-testid="vorab-start-price"
          >
            {{ $t('portfolio.vorabStartPrice', { name: n.name, id: n.instrument_id, year: String(n.year) }) }}
          </p>
        </details>
      </div>
    </section>
    <EventNotices
      v-if="id && selected && !loading"
      :key="id"
      :notices="performance[id]?.event_notices ?? []"
    />
    <div
      v-if="id && selected"
      class="tabs"
      role="tablist"
      :aria-label="$t('portfolio.tabs')"
    >
      <button
        v-for="name in TABS"
        :id="`tab-${name}`"
        :key="name"
        type="button"
        role="tab"
        :aria-selected="tab === name"
        :tabindex="tab === name ? 0 : -1"
        :class="{ active: tab === name }"
        @click="tab = name"
        @keydown="tabKeydown($event, TABS, tab, (n) => (tab = n as typeof tab))"
      >
        {{ $t(`portfolio.tab.${name}`) }}
      </button>
    </div>
    <div
      v-if="id && selected && tab === 'strategy'"
      role="tabpanel"
      aria-labelledby="tab-strategy"
    >
      <StrategyTab
        :portfolio-id="id"
        :dividend-mode="selected.config.dividend_mode"
        @changed="load"
      />
    </div>
    <section
      v-if="!loading && portfolios.length && (!id || tab === 'overview')"
      class="card"
    >
      <h2>{{ id ? $t('portfolio.valueChart') : $t('portfolio.compare') }}</h2><div
        ref="chart"
        class="chart"
        role="img"
        :aria-label="id ? $t('portfolio.valueChart') : $t('portfolio.compare')"
      />
      <details
        v-if="chartRows.length"
        class="chart-data"
        data-testid="chart-data"
      >
        <summary>{{ $t('portfolio.chartData') }}</summary>
        <div
          class="table-wrap"
          tabindex="0"
        >
          <table>
            <caption>{{ id ? $t('portfolio.valueChart') : $t('portfolio.compare') }}</caption>
            <thead>
              <tr>
                <th scope="col">
                  {{ $t('portfolio.day') }}
                </th>
                <th
                  v-for="s in chartData.series"
                  :key="s.name"
                  scope="col"
                  class="num"
                >
                  {{ s.name }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="r in chartRows"
                :key="r.day"
              >
                <th scope="row">
                  {{ day(r.day) }}
                </th>
                <td
                  v-for="(v, i) in r.values"
                  :key="i"
                  class="num"
                >
                  {{ cell(v) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </details>
    </section>
    <template v-if="id && selected && tab === 'overview'">
      <OpenItems
        v-if="selected.kind === 'real'"
        :key="id"
        :portfolio-id="id"
        :items="selected.expected_savings ?? []"
        :dividends="selected.expected_dividends ?? []"
        :vorab="selected.vorabpauschale"
        :instruments="depotInstruments"
        :start-open="route.query.open === 'items'"
        :auto="selected.auto_confirm_savings ?? false"
        :start-date="selected.config.start_date ?? ''"
        :last-day="selected.last_day"
        @record="showDebit"
        @changed="load"
      />
      <SavingsPlansCard
        :portfolio-id="id"
        :last-day="selected.last_day"
        :start-date="selected.config.start_date ?? ''"
        @changed="load"
      />
      <AlternativesPanel
        v-if="selected.kind === 'real'"
        :portfolio-id="id"
        :name="selected.name"
        :last-day="selected.last_day"
      />
    </template>
    <template v-if="id && selected && tab === 'positions'">
      <section class="card">
        <h2>{{ $t('portfolio.positions') }}</h2>
        <p
          v-if="holdings.some(h => h.price_status === 'changed')"
          data-testid="holdings-price-changed"
        >
          {{ $t('portfolio.pricesChanged') }}
        </p>
        <div
          class="table-wrap"
          tabindex="0"
        >
          <table class="positions-table">
            <thead><tr><th>{{ $t('portfolio.instrument') }}</th><th>{{ $t('portfolio.quantity') }}</th><th>{{ $t('portfolio.lastPrice') }}</th><th>{{ $t('portfolio.dayChange') }}</th><th>{{ $t('portfolio.value') }}</th><th>{{ $t('portfolio.weight') }}</th><th>{{ $t('portfolio.pnl') }}</th><th>{{ $t('portfolio.lots') }}</th></tr></thead><tbody>
              <tr
                v-for="h in holdings"
                :key="h.instrument_id"
              >
                <td>
                  <strong>{{ h.name || h.instrument_id }}</strong><br><small>{{ h.isin || h.instrument_id }}</small>
                  <strong
                    v-if="h.tradable === false"
                    class="badge"
                    data-testid="not-tradable"
                  >{{ $t('portfolio.notTradable') }}</strong>
                  <span
                    v-if="h.cost_basis_averaged"
                    class="badge"
                    data-testid="cost-averaged"
                  >{{ $t('portfolio.costAveraged') }}</span>
                </td><td :data-label="$t('portfolio.quantity')">
                  {{ number(h.quantity) }}
                </td><td :data-label="$t('portfolio.lastPrice')">
                  {{ money(h.price) }}<br>{{ day(h.price_date ?? null) }} <span v-if="h.price_age != null">{{ $t('portfolio.priceAge', { count: h.price_age }) }}</span>
                </td><td :data-label="$t('portfolio.dayChange')">
                  {{ percent(h.day_change) }}
                </td><td :data-label="$t('portfolio.value')">
                  {{ money(h.value) }}
                </td><td :data-label="$t('portfolio.weight')">
                  {{ percent(h.weight) }}
                </td><td :data-label="$t('portfolio.pnl')">
                  {{ money(h.pnl) }} {{ punctuation.open }}{{ percent(h.gain_percent) }}{{ punctuation.close }} <span v-if="h.price_status !== 'ok'">{{ punctuation.open }}{{ label(`portfolio.prices.${h.price_status}`) }}{{ punctuation.close }}</span><span v-if="h.price_manual">{{ punctuation.open }}{{ $t('instruments.manualPrice') }}{{ punctuation.close }}</span><span
                    v-if="h.price_derived"
                    data-testid="price-derived"
                  >{{ punctuation.open }}{{ $t('instruments.derivedPrice') }}{{ punctuation.close }}</span>
                </td><td>
                  <details>
                    <summary>{{ $t('portfolio.lots') }}</summary><ul>
                      <li
                        v-for="lot in h.lots"
                        :key="lot.id"
                      >
                        {{ lot.acquired_unknown ? $t('portfolio.acquiredUnknown') : day(lot.acquired_at) }} {{ punctuation.dot }} {{ number(lot.quantity) }} {{ punctuation.dot }} {{ money(lot.cost) }}
                      </li>
                    </ul>
                  </details>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
    <template v-if="id && selected && tab === 'analysis'">
      <section
        class="card"
        data-testid="risk"
      >
        <h2>{{ $t('portfolio.risk.title') }}</h2>
        <label class="toggle">
          <input
            v-model="lookThrough"
            type="checkbox"
            data-testid="look-through"
            @change="loadRisk"
          > {{ $t('portfolio.risk.lookThroughToggle') }}
        </label>
        <p v-if="!risk">
          {{ $t('portfolio.risk.unavailable') }}
        </p>
        <p v-else-if="risk.status === 'empty'">
          {{ $t('portfolio.risk.empty') }}
        </p>
        <p
          v-else-if="risk.status === 'price_changed'"
          data-testid="risk-price-changed"
        >
          {{ $t('portfolio.risk.priceChanged') }}
        </p>
        <p
          v-else-if="risk.status === 'incomplete'"
          class="error"
        >
          {{ $t('portfolio.risk.incomplete', { ids: risk.unpriced.join(', ') }) }}
        </p>
        <template v-else>
          <p>{{ $t('portfolio.risk.asOf', { date: day(risk.as_of) }) }}</p>
          <dl class="fields">
            <template
              v-for="(share, n) in risk.top_n"
              :key="n"
            >
              <dt>{{ $t('portfolio.risk.top', { n }) }}</dt><dd>{{ percent(share) }}</dd>
            </template>
            <dt>{{ $t('portfolio.risk.herfindahl') }}</dt><dd>{{ number(risk.herfindahl, { maximumFractionDigits: 3 }) }}</dd>
          </dl>
          <div class="splits">
            <div
              v-for="s in splits(risk)"
              :key="s.key"
              class="table-wrap"
              tabindex="0"
            >
              <table>
                <caption>{{ s.title }}</caption>
                <thead><tr><th>{{ $t('portfolio.risk.category') }}</th><th>{{ $t('portfolio.risk.share') }}</th></tr></thead><tbody>
                  <tr
                    v-for="r in s.rows"
                    :key="r.k"
                  >
                    <td>{{ r.name }}</td><td>
                      <span
                        class="bar"
                        :style="{ width: `${Number(r.v) * 100}%` }"
                        aria-hidden="true"
                      /> {{ percent(r.v) }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
          <p
            v-for="h in risk.holdings"
            :key="h.instrument_id"
          >
            {{ $t('portfolio.risk.holdingsInfo', { id: h.instrument_id, date: day(h.as_of), source: h.source, unknown: percent(h.unknown) }) }}
          </p>
          <p v-if="risk.inconsistent_holdings?.length">
            {{ $t('portfolio.risk.holdingsInconsistent', { ids: risk.inconsistent_holdings.join(', ') }) }}
          </p>
          <p v-if="risk.not_looked_through?.length">
            {{ $t(risk.look_through ? 'portfolio.risk.holdingsMissing' : 'portfolio.risk.lookThroughNote', { ids: risk.not_looked_through.join(', ') }) }}
          </p>
          <p>{{ $t('portfolio.risk.sectorNote') }}</p>
        </template>
      </section>
      <CrisisPanel
        :key="`${id}-${selected.last_day}`"
        :portfolio-id="id"
      />
      <WithdrawalReport
        :portfolio-id="id"
        :refresh="selected.last_day"
      />
      <ProjectionPanel
        v-if="id"
        :portfolio-id="id"
      />
    </template>
    <template v-if="id && selected && tab === 'journal'">
      <OpenItems
        v-if="selected.kind === 'real' && (selected.expected_savings?.length || selected.expected_dividends?.length || selected.vorabpauschale?.some(v => v.state === 'expected' && !v.estimate_booked))"
        :key="id"
        :portfolio-id="id"
        :items="selected.expected_savings ?? []"
        :dividends="selected.expected_dividends ?? []"
        :vorab="selected.vorabpauschale"
        :instruments="depotInstruments"
        :auto="selected.auto_confirm_savings ?? false"
        :start-date="selected.config.start_date ?? ''"
        :last-day="selected.last_day"
        @record="showDebit"
        @changed="load"
      />
      <section class="card">
        <h2>{{ $t('portfolio.journal') }}</h2><p v-if="selected.kind === 'real'">
          <button
            type="button"
            class="primary"
            data-testid="real-booking-open"
            :aria-expanded="booking"
            @click="booking = !booking; bookRequest = null"
          >
            {{ $t('portfolio.real.open') }}
          </button> <button
            type="button"
            data-testid="reconcile-open"
            :aria-expanded="reconciling"
            @click="reconciling = !reconciling"
          >
            {{ $t('portfolio.reconcile.open') }}
          </button>
        </p><ReconcileDialog
          v-if="reconciling && selected.kind === 'real'"
          :portfolio-id="id"
          :start-date="selected.config.start_date ?? ''"
          :last-day="selected.last_day"
          @booked="load"
          @close="reconciling = false"
        /><RealBookingDialog
          v-if="booking && selected.kind === 'real'"
          :portfolio-id="id"
          :instruments="depotInstruments"
          :start-date="selected.config.start_date ?? ''"
          :last-day="selected.last_day"
          :request="bookRequest"
          @booked="load"
          @close="booking = false; bookRequest = null"
        /><label>{{ $t('portfolio.filter') }} <select v-model="filter"><option value="">{{ $t('portfolio.all') }}</option><option
          v-for="type in types"
          :key="type"
          :value="type"
        >{{ label(`portfolio.events.${type}`) }}</option></select></label><div
          class="table-wrap"
          tabindex="0"
        >
          <table class="journal">
            <thead><tr><th>{{ $t('portfolio.date') }}</th><th>{{ $t('portfolio.type') }}</th><th>{{ $t('portfolio.details') }}</th></tr></thead><tbody>
              <tr
                v-for="e in filtered"
                :key="e.sequence"
                :class="{ reversed: e.reversed_by }"
                :data-origin="e.origin ?? undefined"
                data-testid="journal-row"
              >
                <td>{{ day(e.event_time) }}</td><td>
                  {{ label(`portfolio.events.${e.type}`) }}<span
                    v-if="e.origin"
                    class="origin"
                    :data-testid="`origin-${e.origin}`"
                  >{{ $t(`portfolio.origin.${e.origin}`) }}</span><span
                    v-if="e.savings_plan_execution"
                    class="origin"
                  >{{ $t('portfolio.origin.savingsPlan') }}</span><span
                    v-if="e.unverified"
                    class="origin"
                    data-testid="journal-unverified"
                  >{{ $t('portfolio.origin.unverified') }}</span>
                </td><td>
                  <p
                    v-if="e.reversed_by"
                    class="plan-ref"
                    data-testid="journal-reversed"
                  >
                    {{ $t('portfolio.origin.reversedBy', { n: e.reversed_by }) }}
                  </p><p
                    v-if="eventPlan(e)"
                    class="plan-ref"
                    data-testid="journal-plan"
                  >
                    {{ eventPlan(e) }}
                  </p>
                  <dl class="fields">
                    <template
                      v-for="f in fields(e.payload)"
                      :key="f.key"
                    >
                      <dt>{{ f.name }}</dt><dd>{{ f.text }}</dd>
                    </template>
                  </dl><button
                    v-if="e.reversible"
                    type="button"
                    data-testid="journal-reverse"
                    @click="reverseBooking(e)"
                  >
                    {{ $t('portfolio.real.reverse') }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
    <template v-if="id && selected && tab === 'decisions'">
      <section class="card">
        <h2>{{ $t('portfolio.decisions') }}</h2><article
          v-for="{ d, n } in importantDecisions"
          :key="d.id"
        >
          <h3>{{ day(d.day) }} {{ punctuation.dot }} {{ label(`portfolio.kinds.${d.kind}`) }} {{ punctuation.dot }} {{ label(`portfolio.outcomes.${d.outcome}`) }} {{ punctuation.dot }} {{ $t('portfolio.configVersion', { version: d.config_version }) }}</h3><p v-if="rationale(d)">
            {{ rationale(d) }}
          </p><p
            v-if="openingPrice(d)"
            data-testid="opening-price"
          >
            {{ openingPrice(d) }}
          </p><p v-if="d.payload.booking === 'late'">
            {{ $t(d.outcome === 'executed' ? 'portfolio.lateBooking' : 'portfolio.lateKnown', { date: day(String(d.payload.ex_date)) }) }}
          </p><p
            v-if="uncorrected(d)"
            data-testid="uncorrected"
          >
            {{ $t('portfolio.lateUncorrected', { dates: uncorrected(d).split(', ').map(day).join(', ') }) }}
          </p><p
            v-if="leftOut(d)"
            data-testid="left-out"
          >
            {{ $t('portfolio.leftOut', { instruments: leftOut(d) }) }}
          </p><p
            v-if="proposalBooked(d)"
            data-testid="proposal-booked"
          >
            {{ proposalBooked(d) }}
          </p><p
            v-if="decisionPlan(d)"
            data-testid="decision-plan"
          >
            {{ decisionPlan(d) }}
          </p><p
            v-if="execution(d)"
            data-testid="execution"
          >
            {{ execution(d) }}
          </p><h4>{{ $t('portfolio.alternatives') }}</h4><p v-if="!alternatives(d).length">
            {{ $t('portfolio.noAlternatives') }}
          </p><ul v-else>
            <li
              v-for="(a, i) in alternatives(d)"
              :key="i"
            >
              <dl class="fields">
                <template
                  v-for="f in fields(a)"
                  :key="f.key"
                >
                  <dt>{{ f.name }}</dt><dd>{{ f.text }}</dd>
                </template>
              </dl>
            </li>
          </ul>
          <ExplanationPanel
            :portfolio-id="id"
            :seq="n + 1"
          />
        </article>
        <details
          v-for="group in routineGroups"
          :key="group.kind"
        >
          <summary>{{ $t('portfolio.routineCount', { kind: label(`portfolio.kinds.${group.kind}`), count: group.items.length }) }}</summary>
          <article
            v-for="{ d, n } in group.items"
            :key="d.id"
          >
            <h3>{{ day(d.day) }} {{ punctuation.dot }} {{ label(`portfolio.kinds.${d.kind}`) }} {{ punctuation.dot }} {{ label(`portfolio.outcomes.${d.outcome}`) }} {{ punctuation.dot }} {{ $t('portfolio.configVersion', { version: d.config_version }) }}</h3><p v-if="rationale(d)">
              {{ rationale(d) }}
            </p><p
              v-if="openingPrice(d)"
              data-testid="opening-price"
            >
              {{ openingPrice(d) }}
            </p><p v-if="d.payload.booking === 'late'">
              {{ $t(d.outcome === 'executed' ? 'portfolio.lateBooking' : 'portfolio.lateKnown', { date: day(String(d.payload.ex_date)) }) }}
            </p><p
              v-if="uncorrected(d)"
              data-testid="uncorrected"
            >
              {{ $t('portfolio.lateUncorrected', { dates: uncorrected(d).split(', ').map(day).join(', ') }) }}
            </p><p
              v-if="leftOut(d)"
              data-testid="left-out"
            >
              {{ $t('portfolio.leftOut', { instruments: leftOut(d) }) }}
            </p><p
              v-if="decisionPlan(d)"
              data-testid="decision-plan"
            >
              {{ decisionPlan(d) }}
            </p><p
              v-if="execution(d)"
              data-testid="execution"
            >
              {{ execution(d) }}
            </p><h4>{{ $t('portfolio.alternatives') }}</h4><p v-if="!alternatives(d).length">
              {{ $t('portfolio.noAlternatives') }}
            </p><ul v-else>
              <li
                v-for="(a, i) in alternatives(d)"
                :key="i"
              >
                <dl class="fields">
                  <template
                    v-for="f in fields(a)"
                    :key="f.key"
                  >
                    <dt>{{ f.name }}</dt><dd>{{ f.text }}</dd>
                  </template>
                </dl>
              </li>
            </ul>
            <ExplanationPanel
              :portfolio-id="id"
              :seq="n + 1"
            />
          </article>
        </details>
      </section>
    </template>
  </div>
</template>
<style scoped>
.headline { display: grid; grid-template-columns: repeat(3, minmax(0, max-content)); gap: var(--space-1) var(--space-6); margin: 0 0 var(--space-3); }
.headline dt { color: var(--color-text-muted); font-size: var(--font-size-sm, 0.875rem); }
.headline dd { margin: 0; font-variant-numeric: tabular-nums; }
.headline .value { font-size: var(--font-size-lg); font-weight: var(--font-weight-bold); }
.proposals { margin-block: var(--space-4); }
.proposals:not(:has(.proposal-row)) { display: none; }
@media (max-width: 30rem) { .headline { gap: var(--space-1) var(--space-3); } }
.tabs { display: flex; flex-wrap: wrap; gap: var(--space-2); margin-bottom: var(--space-4); }
.tabs button[aria-selected='true'] { background: var(--color-primary); border-color: var(--color-primary); color: var(--color-on-primary); font-weight: var(--font-weight-bold); }
.cards.real { grid-template-columns: repeat(auto-fit, minmax(min(100%, 26rem), 1fr)); }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 18rem), 1fr)); gap: var(--space-3); }
.summary { border: 1px solid var(--color-border); border-radius: var(--radius-md); padding: var(--space-4); min-width: 0; overflow-wrap: anywhere; }
.summary h3 a { display: inline-block; min-height: 1.5rem; } /* WCAG 2.5.8 target size */
.splits { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr)); gap: var(--space-3); }
.badge { display: block; font-size: var(--font-size-sm, 0.875rem); }
.bar { display: block; height: 0.5rem; max-width: 100%; background: var(--color-primary); border-radius: var(--radius-sm, 2px); }
caption { text-align: left; font-weight: var(--font-weight-bold); }
.chart { width: 100%; height: 20rem; }
form { margin-top: var(--space-3); }
.plan-ref { margin: 0; font-weight: var(--font-weight-bold); }
.origin { margin-left: var(--space-2); padding: 0 var(--space-2); border: 1px solid var(--color-border); border-radius: var(--radius-lg); font-size: var(--font-size-sm, 0.875rem); }
.journal tr[data-origin='real'] .origin:first-of-type { border-color: var(--color-positive); }
.journal tr.reversed td { text-decoration: line-through; }
.journal tr.reversed td .plan-ref { text-decoration: none; display: inline-block; }
dl.fields { display: grid; grid-template-columns: max-content 1fr; gap: 0 var(--space-3); margin: 0; overflow-wrap: anywhere; }
dl.fields dt { color: var(--color-text-muted, inherit); }
dl.fields dd { margin: 0; }
/* Narrow screens: the details get their own full-width line below date and type. */
@media (max-width: 40rem) {
  .positions-table, .positions-table tbody, .positions-table tr, .positions-table td { display: block; width: 100%; }
  .positions-table thead { display: none; }
  .positions-table tr { border-bottom: 1px solid var(--color-border); padding: var(--space-2) 0; }
  .positions-table td { border: 0; padding: var(--space-2); overflow-wrap: anywhere; }
  .positions-table td[data-label]::before { content: attr(data-label) ': '; font-weight: var(--font-weight-bold); }
  .journal tr { display: flex; flex-wrap: wrap; border-bottom: 1px solid var(--color-border); }
  .journal th, .journal td { border-bottom: 0; }
  .journal th:last-child, .journal td:last-child { flex-basis: 100%; min-width: 0; }
  .journal thead tr { background: var(--color-surface-alt); }
  .journal dl.fields { grid-template-columns: fit-content(60%) 1fr; }
}
</style>
