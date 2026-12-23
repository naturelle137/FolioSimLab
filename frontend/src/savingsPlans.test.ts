import { describe, expect, it } from 'vitest'
import { activeMonthlyAmount, planErrors, planOfCause, planPayload, planRow, planState } from './savingsPlans'

const valid = () => planRow({ instrument_id: 'SYN1', amount: '50.00', day: 15, start: '2024-02' })

describe('savings plan rows', () => {
  it('accepts a complete row and sends unset months as null', () => {
    expect(planErrors(valid(), 'de')).toEqual({})
    expect(planPayload([valid()], 'de')[0]).toMatchObject({ id: null, end: null, pause_start: null, pause_end: null })
  })

  it('never treats an empty amount as 0 and reports every bad field', () => {
    const row = { ...planRow(), day: 32 }
    expect(planErrors(row, 'de')).toEqual({ instrument_id: 'instrument', amount: 'amount', day: 'day', start: 'month' })
    for (const amount of ['0', '1.005', '-5', '1.000,50']) expect(planErrors({ ...valid(), amount }, 'de').amount).toBe('amount')
  })

  it('accepts a decimal comma and sends a point; a stored amount shows the comma in German', () => {
    expect(planPayload([{ ...valid(), amount: '33,33' }], 'de')[0]!.amount).toBe('33.33')
    const stored = planRow({ amount: '150.00' }, 'de')
    expect(stored.amount).toBe('150,00')
    expect(planPayload([stored], 'de')[0]!.amount).toBe('150.00')
  })

  it('checks the order of the months', () => {
    expect(planErrors({ ...valid(), end: '2024-01' }, 'de').end).toBe('end')
    expect(planErrors({ ...valid(), pause_end: '2024-05' }, 'de').pause_start).toBe('pauseStart')
    expect(planErrors({ ...valid(), pause_start: '2024-05', pause_end: '2024-04' }, 'de').pause_end).toBe('pauseEnd')
    expect(planErrors({ ...valid(), end: '2024-13' }, 'de').end).toBe('month')
  })

  it('derives the state of a month with inclusive bounds', () => {
    const plan = { ...planPayload([valid()], 'de')[0]!, end: '2024-12', pause_start: '2024-05', pause_end: '2024-06' }
    const states = ['2024-01', '2024-02', '2024-05', '2024-06', '2024-07', '2024-12', '2025-01']
      .map((m) => planState(plan, m))
    expect(states).toEqual(['upcoming', 'active', 'paused', 'paused', 'active', 'active', 'ended'])
  })

  it('reads the plan from a ledger cause', () => {
    expect(planOfCause('savings:2:2024-03')).toEqual({ id: '2', month: '2024-03' })
    expect(planOfCause('savings:2024-03')).toBeNull() // the undivided savings amount
    expect(planOfCause(null)).toBeNull()
  })
})

describe('activeMonthlyAmount', () => {
  const plan = (over: object) => ({ id: null, instrument_id: 'SYN1', amount: '50.10', day: 1, start: '2024-01', end: null, pause_start: null, pause_end: null, ...over })
  it('sums plans running in the month; ended, future and paused plans do not count', () => {
    const plans = [plan({}), plan({ amount: '25.20' }), plan({ amount: '99', end: '2024-05' }), plan({ amount: '98', start: '2025-01' }), plan({ amount: '97', pause_start: '2024-06' }), plan({ amount: '10', pause_start: '2024-06', pause_end: '2024-06' })]
    expect(activeMonthlyAmount(plans, '2024-07')).toBe('85.3')
    expect(activeMonthlyAmount(plans, '2024-06')).toBe('75.3')
    expect(activeMonthlyAmount(plans, '2024-12')).toBe('85.3')
  })
  it('is 0 without active plans', () => expect(activeMonthlyAmount([], '2024-07')).toBe('0'))
})
