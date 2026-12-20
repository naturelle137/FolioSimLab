import { describe, expect, it } from 'vitest'
import { decimalInput, reshownDecimal, shownDecimal } from './decimal'

const money = { decimals: 2 }
const fine = { decimals: 8 }

describe('typed decimals', () => {
  it.each(['de', 'en'])('accepts a comma or a point and returns a point (%s)', (locale) => {
    expect(decimalInput('1000,50', locale, money)).toBe('1000.50')
    expect(decimalInput(' 1000.50 ', locale, money)).toBe('1000.50')
  })

  it('refuses 1.234 in German as ambiguous, reads it as a decimal in English', () => {
    expect(decimalInput('1.234', 'de', fine)).toBeNull()
    expect(decimalInput('1.234', 'en', fine)).toBe('1.234')
    expect(decimalInput('1,234', 'de', fine)).toBe('1.234')
    expect(decimalInput('1.234', 'en', money)).toBeNull()
  })

  it.each(['', '  ', '1.000,50', '1,000.50', '-5', '+5', '1,', ',5', '1e3', 'abc', '1,005'])('refuses %j', (text) => {
    for (const locale of ['de', 'en']) expect(decimalInput(text, locale, money)).toBeNull()
  })

  it('applies zero, the upper bound and the digit limit of the field', () => {
    expect(decimalInput('0', 'de', money)).toBe('0')
    expect(decimalInput('0,00', 'de', { ...money, zero: false })).toBeNull()
    expect(decimalInput('1', 'de', { ...money, max: 1 })).toBe('1')
    expect(decimalInput('1,01', 'de', { ...money, max: 1 })).toBeNull()
    expect(decimalInput('1234', 'de', { ...money, digits: 3 })).toBeNull()
  })

  it('shows stored values with a comma in German and reads them back unchanged', () => {
    for (const stored of ['0.125', '1.234', '150.00', '10']) {
      for (const locale of ['de', 'en']) expect(decimalInput(shownDecimal(stored, locale), locale, fine)).toBe(stored)
    }
  })

  it('keeps the meaning of a valid number when the language changes', () => {
    expect(reshownDecimal('0.125', 'en', 'de')).toBe('0,125')
    expect(reshownDecimal('0,125', 'de', 'en')).toBe('0.125')
    expect(reshownDecimal('1.000,5', 'de', 'en')).toBe('1.000,5')
  })
})
