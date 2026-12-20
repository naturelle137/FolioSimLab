import { ApiError } from '@/api/client'

/** An instrument of `/data/status`. `simulatable` is the backend's rule; never derive it here. */
export interface Instrument { instrument_id: string; name: string; currency: string; simulatable: boolean; bar_count: number; isin?: string | null }

export const canSimulate = (i: Instrument) => i.simulatable !== false

/** Option text; the currency precedes the (long) id so it stays visible in narrow lists. */
export function instrumentLabel(i: Instrument): string {
  return `${[i.name, i.currency].filter(Boolean).join(' · ')} (${i.instrument_id})`
}

const CURRENCY_REJECTED = 'sim.currency_not_modelled:'

/** Instrument id of a 422 rejection for a foreign currency, else null. */
export function currencyRejected(e: unknown): string | null {
  return e instanceof ApiError && e.status === 422 && e.message.startsWith(CURRENCY_REJECTED) ? e.message.slice(CURRENCY_REJECTED.length) : null
}
