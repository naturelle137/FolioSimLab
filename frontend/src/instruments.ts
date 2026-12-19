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

/**
 * A typed price as a decimal string for the API, or null. A comma or a point separates the
 * decimals; there are no thousands separators, and in German "1.234" is refused as ambiguous.
 */
export function priceInput(text: string, locale: string): string | null {
  const value = text.trim()
  if (!/^\d+([.,]\d{1,8})?$/.test(value)) return null
  if (locale.startsWith('de') && /^\d{1,3}\.\d{3}$/.test(value)) return null
  const normal = value.replace(',', '.')
  return /[1-9]/.test(normal) ? normal : null
}
