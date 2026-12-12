import { reactive } from 'vue'
import { apiGet, apiSend } from '@/api/client'

export const ONBOARDING_STEPS = ['welcome', 'tax', 'data', 'portfolio'] as const
export type OnboardingStep = (typeof ONBOARDING_STEPS)[number]
export type OnboardingStatus = 'pending' | 'in_progress' | 'skipped' | 'done'

/**
 * Shared first-run state. `status` mirrors the backend settings store; `open` is the
 * overlay visibility. A failing backend leaves the flow closed and hidden (`status: 'done'`):
 * the app must stay usable without it.
 */
export const onboarding = reactive({
  status: 'done' as OnboardingStatus,
  step: 'welcome' as OnboardingStep,
  open: false,
})

async function persist(status: OnboardingStatus, step: OnboardingStep) {
  onboarding.status = status
  onboarding.step = step
  try {
    await apiSend('PUT', '/settings/onboarding', { status, step })
  } catch {
    /* in-memory state still drives this session; the next start asks again */
  }
}

/** Read the stored state; unfinished first runs open the flow (after the disclaimer). */
export async function loadOnboarding() {
  try {
    const s = await apiGet<{ status: OnboardingStatus; step: OnboardingStep }>('/settings/onboarding')
    onboarding.status = s.status
    onboarding.step = s.step
    onboarding.open = s.status === 'pending' || s.status === 'in_progress'
  } catch {
    onboarding.status = 'done'
    onboarding.open = false
  }
}

/** Open (or resume) the flow, optionally at a given step. */
export async function resumeOnboarding(step: OnboardingStep = onboarding.step) {
  await persist('in_progress', step)
  onboarding.open = true
}

/** Restart from the first step ("restart onboarding" in Settings). */
export const restartOnboarding = () => resumeOnboarding('welcome')

export async function goToStep(step: OnboardingStep) {
  await persist('in_progress', step)
}

/** Dismiss for now; the step is kept so it can be resumed. */
export async function skipOnboarding() {
  onboarding.open = false
  await persist('skipped', onboarding.step)
}

export async function finishOnboarding() {
  onboarding.open = false
  await persist('done', onboarding.step)
}
