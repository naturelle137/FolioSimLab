/** Typed decimals: the one rule for every number field that takes decimals. The API gets a point. */
export interface DecimalRule {
  /** Maximum number of decimals. */
  decimals: number
  /** Whether 0 is accepted (default: yes). */
  zero?: boolean
  /** Upper bound, inclusive. */
  max?: number
  /** Maximum number of digits before the decimals. */
  digits?: number
}

/**
 * The text as a decimal string for the API, or null. A comma or a point separates the decimals;
 * there are no thousands separators and no sign, and in German "1.234" is refused as ambiguous.
 * An empty field is null too, never 0.
 */
export function decimalInput(text: string, locale: string, rule: DecimalRule): string | null {
  const value = text.trim()
  const match = /^(\d+)(?:[.,](\d+))?$/.exec(value)
  if (!match || (match[2]?.length ?? 0) > rule.decimals || (rule.digits && match[1]!.length > rule.digits)) return null
  if (locale.startsWith('de') && /^\d{1,3}\.\d{3}$/.test(value)) return null
  const normal = value.replace(',', '.')
  if (rule.zero === false && !/[1-9]/.test(normal)) return null
  return rule.max !== undefined && Number(normal) > rule.max ? null : normal
}

/** A stored decimal (with a point) as shown in an editable field: with a comma in German. */
export const shownDecimal = (value: string, locale: string) => (locale.startsWith('de') ? value.replace('.', ',') : value)

/** A field's text after a language change: a number valid before keeps its meaning. */
export function reshownDecimal(text: string, from: string, to: string): string {
  const value = decimalInput(text, from, { decimals: Infinity })
  return value === null ? text : shownDecimal(value, to)
}
