/** The order an accepted proposal proposes (#393): what the real-booking form is pre-filled with. */
export interface ProposalOrder {
  kind: 'buy' | 'sell'
  instrumentId: string
  name: string
  /** Decimal strings with a point, as the proposal stored them. */
  quantity: string
  price: string
  priceDate: string
  fee: string
}
/** Opens the form: the accepted proposal and its orders in booking order. */
export interface BookRequest { proposalId: string; orders: ProposalOrder[] }

interface SaleFigures { quantity?: string; price?: string; price_date?: string; fee?: string; name?: string; status?: string }

/** A sale of a proposal; null when the proposal flags it as not modelled. */
export function saleOrder(sale: SaleFigures | null | undefined, instrumentId: string, name: string): ProposalOrder | null {
  if (!sale || sale.status === 'not_modelled' || !sale.quantity || !sale.price) return null
  return { kind: 'sell', instrumentId, name: sale.name ?? name, quantity: sale.quantity, price: sale.price, priceDate: sale.price_date ?? '', fee: sale.fee ?? '0' }
}

/** `a / b` rounded down to `decimals` places, exact (no floats); null if b is 0 or not a decimal. */
export function divideDown(a: string, b: string, decimals: number): string | null {
  const parse = (s: string): { n: bigint; scale: number } | null => {
    const m = /^(\d+)(?:\.(\d+))?$/.exec(s)
    return m ? { n: BigInt(m[1]! + (m[2] ?? '')), scale: (m[2] ?? '').length } : null
  }
  const x = parse(a), y = parse(b)
  if (!x || !y || y.n === 0n) return null
  const q = (x.n * 10n ** BigInt(decimals + y.scale)) / (y.n * 10n ** BigInt(x.scale))
  const s = q.toString().padStart(decimals + 1, '0')
  const whole = s.slice(0, s.length - decimals), frac = s.slice(s.length - decimals)
  return decimals ? `${whole}.${frac}` : whole
}

/** One instalment of the top-up proposal as a purchase: amount / last close, rounded down. */
export function topUpOrder(p: { key: string; name: string; amount?: string; price?: string; price_day?: string; fee_single?: string }): ProposalOrder | null {
  if (!p.amount || !p.price) return null
  const quantity = divideDown(p.amount, p.price, 6)
  return quantity && /[1-9]/.test(quantity) ? { kind: 'buy', instrumentId: p.key, name: p.name, quantity, price: p.price, priceDate: p.price_day ?? '', fee: p.fee_single ?? '0' } : null
}

/** Year end: each sale and the purchase of the same quantity afterwards (the allowance is used by the realised gain). */
export function yearEndOrders(sales: { instrument_id: string; name: string; quantity: string; price: string; price_date: string; sell_fee: string; buy_fee: string }[]): ProposalOrder[] {
  return sales.flatMap((s) => [
    { kind: 'sell' as const, instrumentId: s.instrument_id, name: s.name, quantity: s.quantity, price: s.price, priceDate: s.price_date, fee: s.sell_fee },
    { kind: 'buy' as const, instrumentId: s.instrument_id, name: s.name, quantity: s.quantity, price: s.price, priceDate: s.price_date, fee: s.buy_fee },
  ])
}
