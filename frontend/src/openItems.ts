/** Open items of a real depot: expected savings-plan executions (#381) and dividends (#401). */
export interface Expected { key: string; instrument_id: string; name: string; due: string; amount: string }
export interface ExpectedDividend {
  key: string; instrument_id: string; name: string; due: string
  gross: string; withholding: string; kapest: string; soli: string; kist: string; net: string
}

type Translate = (key: string, plural: number) => string

/** "N Ausführungen offen · M Dividenden offen"; a kind without open items is left out. */
export function openItemsText(t: Translate, executions: number, dividends: number, vorab = 0): string {
  return [
    executions ? t('portfolio.openItems.executions', executions) : '',
    dividends ? t('portfolio.openItems.dividends', dividends) : '',
    vorab ? t('portfolio.openItems.vorab', vorab) : '',
  ].filter(Boolean).join(' · ')
}
