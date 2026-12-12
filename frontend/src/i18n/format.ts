import { useI18n } from 'vue-i18n'

/** BCP 47 tags for `Intl`: German formats for `de`, British English (dd/mm/yyyy, euro-style) for `en`. */
const TAGS: Record<string, string> = { de: 'de-DE', en: 'en-GB' }

/**
 * Locale-aware formatting of numbers, percentages and dates for the active UI language.
 * Values arrive as strings (Decimal in the backend) and are only formatted for display.
 */
export function useFormat() {
  const { locale } = useI18n()
  const tag = () => TAGS[locale.value] ?? TAGS.de
  return {
    number: (v: string | number | null | undefined, options: Intl.NumberFormatOptions = {}) =>
      v == null ? '–' : new Intl.NumberFormat(tag(), { maximumFractionDigits: 2, ...options }).format(Number(v)),
    percent: (v: string | number, options: Intl.NumberFormatOptions = {}) =>
      new Intl.NumberFormat(tag(), { style: 'percent', maximumFractionDigits: 2, ...options }).format(Number(v)),
    fixed: (v: string | number, digits = 2, options: Intl.NumberFormatOptions = {}) =>
      new Intl.NumberFormat(tag(), { minimumFractionDigits: digits, maximumFractionDigits: digits, ...options }).format(Number(v)),
    day: (v: string) =>
      new Intl.DateTimeFormat(tag(), { timeZone: 'UTC', day: '2-digit', month: '2-digit', year: 'numeric' }).format(
        new Date(v.length === 10 ? `${v}T00:00:00Z` : v),
      ),
  }
}
