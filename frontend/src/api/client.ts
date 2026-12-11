/**
 * Minimal API client. The base URL is the serving origin (the backend serves
 * this app and `/api` from the same 127.0.0.1 origin); in dev, Vite proxies
 * `/api` to the backend (see vite.config.ts).
 */
export const API_PREFIX = '/api'

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

export function apiUrl(path: string, origin: string = window.location.origin): string {
  return new URL(`${API_PREFIX}${path.startsWith('/') ? path : `/${path}`}`, origin).toString()
}

export async function apiGet<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(apiUrl(path), { ...init, headers: { Accept: 'application/json', ...init?.headers } })
  if (!res.ok) throw new ApiError(res.status, res.statusText)
  return (await res.json()) as T
}

export async function apiSend<T>(method: 'PUT' | 'POST', path: string, body?: unknown): Promise<T> {
  const res = await fetch(apiUrl(path), {
    method,
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) throw new ApiError(res.status, res.statusText)
  return (await res.json()) as T
}
