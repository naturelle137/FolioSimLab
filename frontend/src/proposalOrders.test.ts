import { describe, expect, it } from 'vitest'
import { divideDown, saleOrder, topUpOrder, yearEndOrders } from '@/proposalOrders'

describe('proposal orders (#393)', () => {
  it('divides exactly and rounds down', () => {
    expect(divideDown('100.00', '40', 6)).toBe('2.500000')
    expect(divideDown('100.00', '30', 6)).toBe('3.333333') // 3.3333333… rounded down
    expect(divideDown('50', '3', 0)).toBe('16')
    expect(divideDown('1', '0', 6)).toBeNull()
    expect(divideDown('0.01', '30', 6)).toBe('0.000333')
  })
  it('top-up: one instalment of 150.00 at 48.50 buys 3.092783 units', () => {
    // 150 / 48.5 = 3.09278350…
    const o = topUpOrder({ key: 'X', name: 'X', amount: '150.00', price: '48.50', price_day: '2026-12-22', fee_single: '1.50' })
    expect(o).toMatchObject({ kind: 'buy', quantity: '3.092783', price: '48.50', priceDate: '2026-12-22', fee: '1.50' })
  })
  it('a sale not modelled gives no order', () => {
    expect(saleOrder({ status: 'not_modelled' }, 'X', 'X')).toBeNull()
    expect(saleOrder({ quantity: '2', price: '10', price_date: '2026-12-22', fee: '1.00' }, 'X', 'Name')).toMatchObject({ kind: 'sell', quantity: '2', name: 'Name' })
  })
  it('year end: sale, then re-buy of the same quantity', () => {
    const o = yearEndOrders([{ instrument_id: 'X', name: 'X', quantity: '4', price: '25', price_date: '2026-12-22', sell_fee: '1.00', buy_fee: '2.00' }])
    expect(o.map((x) => [x.kind, x.quantity, x.fee])).toEqual([['sell', '4', '1.00'], ['buy', '4', '2.00']])
  })
})
