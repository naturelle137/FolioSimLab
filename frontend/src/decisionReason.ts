// The reason line of a stored decision. Orders record an internal English `rationale` string
// (immutable records), so the UI maps it to an i18n key; dividends and most other bookings
// record no reason at all and therefore get no line.
const ORDER_RATIONALES: Record<string, string> = {
  'cashflow rebalancing': 'cashflow_rebalancing',
  'band rebalancing': 'band_rebalancing',
  'invest cashflow': 'invest_cashflow',
  'switch to higher score': 'switch_higher_score',
  'crisis rebalance': 'crisis_rebalance',
  'dividend reinvestment': 'dividend_reinvestment',
  'savings plan': 'savings_plan',
  'switch to target': 'switch_to_target',
  'rebalance to target': 'rebalance_to_target',
}
const TARGET_WEIGHT = /^target weight (\d+(?:\.\d+)?)$/

export interface Reason { key: string; weight?: string }

/**
 * Message key (and parameters) for a decision's reason: the rationale key, else the reason code,
 * else the order rationale. `null` when nothing was recorded; `portfolio.unknown` when something
 * was recorded that has no message.
 */
export function decisionReason(
  reasonKey: string | null,
  rationale: unknown,
  te: (key: string) => boolean,
): Reason | null {
  const key = (rationale as { key?: unknown } | null | undefined)?.key
  if (typeof key === 'string' && te(key)) return { key }
  if (reasonKey) {
    const known = [`portfolio.reasons.${reasonKey}`, reasonKey].find(te)
    return { key: known ?? 'portfolio.unknown' }
  }
  if (typeof rationale === 'string' && rationale) {
    const weight = TARGET_WEIGHT.exec(rationale)?.[1]
    if (weight) return { key: 'portfolio.rationales.target_weight', weight }
    const name = ORDER_RATIONALES[rationale]
    return { key: name ? `portfolio.rationales.${name}` : 'portfolio.unknown' }
  }
  return key ? { key: 'portfolio.unknown' } : null
}
