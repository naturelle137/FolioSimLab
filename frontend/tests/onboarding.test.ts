import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { finishOnboarding, goToStep, loadOnboarding, onboarding, restartOnboarding, skipOnboarding } from '@/onboarding'

let stored: { status: string; step: string }
const puts: unknown[] = []

beforeEach(() => {
  stored = { status: 'pending', step: 'welcome' }
  puts.length = 0
  vi.stubGlobal('fetch', vi.fn(async (url: string, init?: RequestInit) => {
    if (!String(url).endsWith('/api/settings/onboarding')) return new Response('{}', { status: 404 })
    if (init?.method === 'PUT') {
      stored = JSON.parse(init.body as string)
      puts.push(stored)
    }
    return new Response(JSON.stringify(stored), { status: 200 })
  }))
})
afterEach(() => vi.unstubAllGlobals())

describe('onboarding state', () => {
  it('opens a fresh first run and persists progress, skip and finish', async () => {
    await loadOnboarding()
    expect(onboarding.open).toBe(true)
    await goToStep('data')
    expect(stored).toEqual({ status: 'in_progress', step: 'data' })
    await skipOnboarding()
    expect(onboarding.open).toBe(false)
    expect(stored).toEqual({ status: 'skipped', step: 'data' }) // resumable at the same step
    await finishOnboarding()
    expect(stored.status).toBe('done')
  })

  it('resumes where it stopped, but does not auto-open when skipped or done', async () => {
    stored = { status: 'in_progress', step: 'tax' }
    await loadOnboarding()
    expect([onboarding.open, onboarding.step]).toEqual([true, 'tax'])
    for (const status of ['skipped', 'done']) {
      stored = { status, step: 'data' }
      await loadOnboarding()
      expect(onboarding.open).toBe(false)
    }
  })

  it('restart goes back to the first step', async () => {
    stored = { status: 'done', step: 'portfolio' }
    await loadOnboarding()
    await restartOnboarding()
    expect(stored).toEqual({ status: 'in_progress', step: 'welcome' })
    expect(onboarding.open).toBe(true)
  })

  it('stays hidden when the backend cannot be read', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 500 })))
    await loadOnboarding()
    expect([onboarding.status, onboarding.open]).toEqual(['done', false])
  })
})
