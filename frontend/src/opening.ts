/** Form rows of an existing depot; the checks mirror `OpeningPosition` (sim/config.py). */
import { decimalInput, shownDecimal } from '@/decimal'
import type { Instrument } from '@/instruments'

export interface OpeningRow { key: number; isin: string; quantity: string; avg_cost: string; acquired: string; locked: boolean; manual_price: string }
export type OpeningErrors = Partial<Record<'isin' | 'quantity' | 'avg_cost' | 'acquired' | 'manual_price', string>>

let next = 0
export const openingRow = (): OpeningRow => ({ key: next++, isin: '', quantity: '', avg_cost: '', acquired: '', locked: false, manual_price: '' })

const QUANTITY = { decimals: 6, digits: 12, zero: false }
const PRICE = { decimals: 8, digits: 12 }
const isinOf = (row: OpeningRow) => row.isin.trim().toUpperCase()

export function openingErrors(rows: OpeningRow[], known: Instrument[], startDate: string, locale: string): OpeningErrors[] {
  return rows.map((row, n) => {
    const e: OpeningErrors = {}
    if (!known.some((i) => i.isin === isinOf(row))) e.isin = 'isin'
    else if (rows.findIndex((other) => isinOf(other) === isinOf(row)) !== n) e.isin = 'duplicate'
    if (decimalInput(row.quantity, locale, QUANTITY) === null) e.quantity = 'quantity'
    if (decimalInput(row.avg_cost, locale, PRICE) === null) e.avg_cost = 'price'
    if (row.acquired && startDate && row.acquired >= startDate) e.acquired = 'acquired'
    if (row.locked && row.manual_price && decimalInput(row.manual_price, locale, PRICE) === null) e.manual_price = 'price'
    return e
  })
}

/** A row of an imported CSV position, its numbers as shown in `locale`. */
export const importedRow = (p: { isin: string; quantity: string; avg_cost: string; acquired: string | null }, locale: string): OpeningRow => ({
  ...openingRow(), isin: p.isin, quantity: shownDecimal(p.quantity, locale), avg_cost: shownDecimal(p.avg_cost, locale), acquired: p.acquired ?? '',
})

/** The rows as sent to the API; call only for rows without errors. */
export const openingConfig = (rows: OpeningRow[], locale: string) => rows.map((row) => ({
  isin: isinOf(row), quantity: decimalInput(row.quantity, locale, QUANTITY), avg_cost: decimalInput(row.avg_cost, locale, PRICE),
  acquired: row.acquired || null, tradable: !row.locked,
  manual_price: row.locked && row.manual_price ? decimalInput(row.manual_price, locale, PRICE) : null,
}))
