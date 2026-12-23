/** Savings plans per instrument: form rows, validation and state; mirrors `SavingsPlan` (sim/config.py). */
import { decimalInput, shownDecimal } from '@/decimal'

export interface SavingsPlan {
  id: string | null
  instrument_id: string
  amount: string
  day: number
  start: string
  end: string | null
  pause_start: string | null
  pause_end: string | null
}
/** A form row: optional months are empty strings while unset. */
export interface PlanRow {
  key: number
  id: string | null
  instrument_id: string
  amount: string
  day: number
  start: string
  end: string
  pause_start: string
  pause_end: string
}
export type PlanField = 'instrument_id' | 'amount' | 'day' | 'start' | 'end' | 'pause_start' | 'pause_end'

const AMOUNT = { decimals: 2, zero: false }
const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/
let lastKey = 0

/** A row of a stored plan (or a new one), its amount as shown in `locale`. */
export function planRow(plan: Partial<SavingsPlan> = {}, locale = 'de'): PlanRow {
  lastKey += 1
  return {
    key: lastKey, id: plan.id ?? null, instrument_id: plan.instrument_id ?? '', amount: shownDecimal(plan.amount ?? '', locale), day: plan.day ?? 1,
    start: plan.start ?? '', end: plan.end ?? '', pause_start: plan.pause_start ?? '', pause_end: plan.pause_end ?? '',
  }
}

/** Message key (below `savingsPlans.errors`) per invalid field. */
export function planErrors(row: PlanRow, locale: string): Partial<Record<PlanField, string>> {
  const e: Partial<Record<PlanField, string>> = {}
  if (!row.instrument_id) e.instrument_id = 'instrument'
  if (decimalInput(row.amount, locale, AMOUNT) === null) e.amount = 'amount'
  if (!Number.isInteger(row.day) || row.day < 1 || row.day > 31) e.day = 'day'
  if (!MONTH.test(row.start)) e.start = 'month'
  if (row.end && !MONTH.test(row.end)) e.end = 'month'
  else if (row.end && !e.start && row.end < row.start) e.end = 'end'
  if (row.pause_start && !MONTH.test(row.pause_start)) e.pause_start = 'month'
  if (row.pause_end && !MONTH.test(row.pause_end)) e.pause_end = 'month'
  else if (row.pause_end && !row.pause_start) e.pause_start = 'pauseStart'
  else if (row.pause_end && !e.pause_start && row.pause_end < row.pause_start) e.pause_end = 'pauseEnd'
  return e
}

export const plansValid = (rows: PlanRow[], locale: string) => rows.every((r) => Object.keys(planErrors(r, locale)).length === 0)

/** The rows as sent to the API; call only for valid rows. */
export const planPayload = (rows: PlanRow[], locale: string): SavingsPlan[] => rows.map((r) => ({
  id: r.id, instrument_id: r.instrument_id, amount: decimalInput(r.amount, locale, AMOUNT) ?? '', day: r.day, start: r.start,
  end: r.end || null, pause_start: r.pause_start || null, pause_end: r.pause_end || null,
}))

export type PlanState = 'upcoming' | 'active' | 'paused' | 'ended'

/** State of a plan in `month` (YYYY-MM). */
export function planState(plan: SavingsPlan, month: string): PlanState {
  if (plan.end && month > plan.end) return 'ended'
  if (month < plan.start) return 'upcoming'
  if (plan.pause_start && month >= plan.pause_start && (!plan.pause_end || month <= plan.pause_end)) return 'paused'
  return 'active'
}

/** `YYYY-MM` as `MM.YYYY`. */
export const monthText = (month: string) => `${month.slice(5, 7)}.${month.slice(0, 4)}`

/** Plan number and month of a ledger event booked by a per-instrument plan, else `null`. */
export function planOfCause(cause: unknown): { id: string; month: string } | null {
  const m = /^savings:(\d+):(\d{4}-\d{2})$/.exec(typeof cause === 'string' ? cause : '')
  return m ? { id: m[1]!, month: m[2]! } : null
}

/**
 * Monthly total of the plans that run in `month` (YYYY-MM): started, not ended, not paused.
 * Decimal arithmetic on cents; amounts are validated EUR values with at most 2 decimals.
 */
export function activeMonthlyAmount(plans: SavingsPlan[], month: string): string {
  const paused = (p: SavingsPlan) => !!p.pause_start && p.pause_start <= month && (!p.pause_end || p.pause_end >= month)
  const cents = plans
    .filter((p) => p.start <= month && (!p.end || p.end >= month) && !paused(p))
    .reduce((sum, p) => sum + Math.round(Number(p.amount) * 100), 0)
  return (cents / 100).toString()
}
