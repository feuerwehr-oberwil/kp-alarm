// Requests to the station's server: cookies, a time limit, and one kind of error.
import { words } from '../config/copy'
import { noteServerTime } from './serverClock'

const TIMEOUT_MS = 20_000
/** A file of a few MB takes minutes on a weak network, and a second try starts from zero. */
const FILE_MS = 180_000

/** `status` 0 = no answer of the server: no network, out of time, or somebody else's page in between. */
export class ApiError extends Error {
  constructor(readonly status: number, readonly detail: string, /** the server's own name for this refusal */ readonly code?: string) {
    super(detail)
    this.name = 'ApiError'
  }
}

/** The server said no for good. 408 and 429 pass in a moment, like a 5xx. */
export const isRefusedStatus = (status: number) => status >= 400 && status < 500 && status !== 408 && status !== 429

function statusText(status: number): string {
  const E = words().errors
  if (status === 401) return E.signedOut
  if (status === 403) return E.forbidden
  if (status === 404) return E.notFound
  if (status === 429) return E.tooMany
  if (status >= 502 && status <= 504) return E.busy
  return status >= 500 ? E.fault : E.rejected
}

interface Said { detail?: string | { message?: string; code?: string } | { loc?: unknown[]; msg?: string }[]; code?: string }

async function refusal(res: Response): Promise<ApiError> {
  const { detail, code } = await (res.json() as Promise<Said>).catch((): Said => ({})) ?? {}
  if (typeof detail === 'string' && detail) return new ApiError(res.status, detail, code)
  if (Array.isArray(detail)) return new ApiError(res.status, detail.map((d) => [d.loc?.slice(1).join('.'), d.msg].filter(Boolean).join(': ')).join(' · '))
  if (detail && !Array.isArray(detail) && typeof detail === 'object') return new ApiError(res.status, detail.message ?? statusText(res.status), detail.code)
  return new ApiError(res.status, statusText(res.status), code)
}

export interface AskOpts { signal?: AbortSignal; timeoutMs?: number }

async function ask<T>(read: (res: Response) => Promise<T>, method: string, path: string, body?: unknown, { signal, timeoutMs = TIMEOUT_MS }: AskOpts = {}): Promise<T> {
  const sentAt = Date.now()
  const limit = AbortSignal.timeout(timeoutMs)
  try {
    const res = await fetch(path, {
      method, credentials: 'include', cache: 'no-store',
      signal: signal ? AbortSignal.any([signal, limit]) : limit,
      headers: { Accept: 'application/json', ...(body !== undefined && { 'Content-Type': 'application/json' }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    noteServerTime(res.headers.get('Date'), Date.now(), sentAt)
    if (!res.ok) throw await refusal(res)
    return await read(res)
  } catch (e) {
    if (e instanceof ApiError) throw e
    throw new ApiError(0, limit.aborted ? words().errors.timeout : words().errors.unreachable)
  }
}

async function json<T>(res: Response): Promise<T> {
  const text = await res.text()
  try {
    return (text ? JSON.parse(text) : undefined) as T
  } catch {
    // a guest network's sign-in page answers 200 for the server
    throw new ApiError(0, words().errors.unexpected)
  }
}

export const apiGet = <T>(path: string, opts?: AskOpts) => ask<T>(json, 'GET', path, undefined, opts)
export const apiPost = <T = unknown>(path: string, body?: unknown, opts?: AskOpts) => ask<T>(json, 'POST', path, body, opts)
export const apiPut = <T = unknown>(path: string, body?: unknown) => ask<T>(json, 'PUT', path, body)
export const apiDelete = <T = unknown>(path: string) => ask<T>(json, 'DELETE', path)
export const apiBlob = (path: string) => ask((res) => res.blob(), 'GET', path, undefined, { timeoutMs: FILE_MS })
