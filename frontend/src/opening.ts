/** Form rows of an existing depot; the checks mirror `OpeningPosition` (sim/config.py). */
import type { Instrument } from '@/instruments'

export interface OpeningRow { key: number; isin: string; quantity: string; avg_cost: string; acquired: string; locked: boolean; manual_price: string }
export type OpeningErrors = Partial<Record<'isin' | 'quantity' | 'avg_cost' | 'acquired' | 'manual_price', string>>

let next = 0
export const openingRow = (): OpeningRow => ({ key: next++, isin: '', quantity: '', avg_cost: '', acquired: '', locked: false, manual_price: '' })

const QUANTITY = /^\d{1,12}(\.\d{1,6})?$/
const PRICE = /^\d{1,12}(\.\d{1,8})?$/
const isinOf = (row: OpeningRow) => row.isin.trim().toUpperCase()

export function openingErrors(rows: OpeningRow[], known: Instrument[], startDate: string): OpeningErrors[] {
  return rows.map((row, n) => {
    const e: OpeningErrors = {}
    if (!known.some((i) => i.isin === isinOf(row))) e.isin = 'isin'
    else if (rows.findIndex((other) => isinOf(other) === isinOf(row)) !== n) e.isin = 'duplicate'
    if (!QUANTITY.test(row.quantity) || !(Number(row.quantity) > 0)) e.quantity = 'quantity'
    if (!PRICE.test(row.avg_cost)) e.avg_cost = 'price'
    if (row.acquired && startDate && row.acquired >= startDate) e.acquired = 'acquired'
    if (row.locked && row.manual_price && !PRICE.test(row.manual_price)) e.manual_price = 'price'
    return e
  })
}

export const openingConfig = (rows: OpeningRow[]) => rows.map((row) => ({
  isin: isinOf(row), quantity: row.quantity, avg_cost: row.avg_cost, acquired: row.acquired || null,
  tradable: !row.locked, manual_price: row.locked && row.manual_price ? row.manual_price : null,
}))
