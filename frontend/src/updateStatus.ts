import { apiGet } from '@/api/client'

export interface UpdateStatus {
  running: string
  phase: 'idle' | 'downloading' | 'verifying' | 'backup' | 'staging' | 'restarting' | 'failed'
  version: string | null
  error: { key: string; detail: string } | null
  last: { ok: boolean; version: string; key: string; detail: string; at: string } | null
  previous: { version: string } | null
  installable: boolean
  manual_reason: string | null
}

export const ACTIVE_PHASES = ['downloading', 'verifying', 'backup', 'staging', 'restarting']

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/**
 * After the server announced its restart: wait until `/api/health` answers with another version
 * than `running` (the swap happened) or, when the same version answers again, until the old
 * one is back. Resolves true once a server is reachable again after having been away.
 */
export async function waitForRestart(
  running: string,
  { intervalMs = 1000, timeoutMs = 90_000 }: { intervalMs?: number; timeoutMs?: number } = {},
): Promise<'new' | 'same' | 'timeout'> {
  const deadline = Date.now() + timeoutMs
  let wentAway = false
  while (Date.now() < deadline) {
    await sleep(intervalMs)
    try {
      const h = await apiGet<{ version: string }>('/health')
      if (h.version !== running) return 'new'
      if (wentAway) return 'same'
    } catch {
      wentAway = true
    }
  }
  return 'timeout'
}
