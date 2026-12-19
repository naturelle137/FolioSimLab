import { describe, expect, it } from 'vitest'
import { planErrors, planOfCause, planPayload, planRow, planState } from './savingsPlans'

const valid = () => planRow({ instrument_id: 'SYN1', amount: '50.00', day: 15, start: '2024-02' })

describe('savings plan rows', () => {
  it('accepts a complete row and sends unset months as null', () => {
    expect(planErrors(valid())).toEqual({})
    expect(planPayload([valid()])[0]).toMatchObject({ id: null, end: null, pause_start: null, pause_end: null })
  })

  it('never treats an empty amount as 0 and reports every bad field', () => {
    const row = { ...planRow(), day: 32 }
    expect(planErrors(row)).toEqual({ instrument_id: 'instrument', amount: 'amount', day: 'day', start: 'month' })
    for (const amount of ['0', '1.005', '-5', '1,50']) expect(planErrors({ ...valid(), amount }).amount).toBe('amount')
  })

  it('checks the order of the months', () => {
    expect(planErrors({ ...valid(), end: '2024-01' }).end).toBe('end')
    expect(planErrors({ ...valid(), pause_end: '2024-05' }).pause_start).toBe('pauseStart')
    expect(planErrors({ ...valid(), pause_start: '2024-05', pause_end: '2024-04' }).pause_end).toBe('pauseEnd')
    expect(planErrors({ ...valid(), end: '2024-13' }).end).toBe('month')
  })

  it('derives the state of a month with inclusive bounds', () => {
    const plan = { ...planPayload([valid()])[0]!, end: '2024-12', pause_start: '2024-05', pause_end: '2024-06' }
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
