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

/** Backend errors carry a message key in ``detail``; fall back to the HTTP status text. */
async function failure(res: Response): Promise<ApiError> {
  let message = res.statusText
  try {
    const body = (await res.json()) as { detail?: unknown }
    if (typeof body.detail === 'string') message = body.detail
  } catch {
    /* not JSON */
  }
  return new ApiError(res.status, message)
}

export async function apiGet<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(apiUrl(path), { ...init, headers: { Accept: 'application/json', ...init?.headers } })
  if (!res.ok) throw await failure(res)
  return (await res.json()) as T
}

export async function apiSend<T>(method: 'PUT' | 'POST' | 'PATCH' | 'DELETE', path: string, body?: unknown): Promise<T> {
  const res = await fetch(apiUrl(path), {
    method,
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) throw await failure(res)
  return (res.status === 204 ? undefined : await res.json()) as T
}

/** POST raw bytes (document import); metadata travels in the query string. */
export async function apiUpload<T>(path: string, query: Record<string, string>, body: Blob): Promise<T> {
  const url = new URL(apiUrl(path))
  for (const [k, v] of Object.entries(query)) if (v) url.searchParams.set(k, v)
  const res = await fetch(url, { method: 'POST', headers: { Accept: 'application/json' }, body })
  if (!res.ok) throw await failure(res)
  return (await res.json()) as T
}
