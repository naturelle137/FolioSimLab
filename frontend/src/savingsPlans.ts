/** Savings plans per instrument: form rows, validation and state; mirrors `SavingsPlan` (sim/config.py). */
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

const MONEY = /^[0-9]+([.][0-9]{1,2})?$/
const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/
let lastKey = 0

export function planRow(plan: Partial<SavingsPlan> = {}): PlanRow {
  lastKey += 1
  return {
    key: lastKey, id: plan.id ?? null, instrument_id: plan.instrument_id ?? '', amount: plan.amount ?? '', day: plan.day ?? 1,
    start: plan.start ?? '', end: plan.end ?? '', pause_start: plan.pause_start ?? '', pause_end: plan.pause_end ?? '',
  }
}

/** Message key (below `savingsPlans.errors`) per invalid field. */
export function planErrors(row: PlanRow): Partial<Record<PlanField, string>> {
  const e: Partial<Record<PlanField, string>> = {}
  if (!row.instrument_id) e.instrument_id = 'instrument'
  if (!MONEY.test(row.amount) || !(Number(row.amount) > 0)) e.amount = 'amount'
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

export const plansValid = (rows: PlanRow[]) => rows.every((r) => Object.keys(planErrors(r)).length === 0)

export const planPayload = (rows: PlanRow[]): SavingsPlan[] => rows.map((r) => ({
  id: r.id, instrument_id: r.instrument_id, amount: r.amount, day: r.day, start: r.start,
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
