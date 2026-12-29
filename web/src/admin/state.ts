// What the admin page shows, loaded in one go and again every minute.
import { createContext, use, useCallback, useState } from 'react'
import { ApiError } from '../lib/api'
import { serverNow } from '../lib/serverClock'
import { toast } from '../lib/ui'
import { useResumingPoll } from '../lib/useResumingPoll'
import type { Wire } from '../lib/wire'
import { adminApi } from './api'
import type { Shown } from './RingSheet'
import { BY_HAND } from './way'

export type Member = Wire<'MemberOut'>
export type Invite = Wire<'InviteOut'>
export interface AdminData {
  me: Wire<'AdminOut'>
  overview: Wire<'OverviewOut'>
  people: Member[]
  groups: Wire<'TargetGroup'>[]
  /** the last alarm or test by hand of the last 90 days */
  byHandAt: string | null
  /** when the server gave it */
  at: number
}
/** `out`: nobody is signed in. `lost`: the server did not answer the last time. */
export interface AdminState { data: AdminData | null; out: boolean; lost: boolean }

/** How far back the page looks. */
export const ALARM_DAYS = 90
const EVERY = { pollMs: 60_000, resumeGapMs: 1_000 }

export function useAdminState() {
  const [state, setState] = useState<AdminState>({ data: null, out: false, lost: false })
  const failed = useCallback((e: unknown) => {
    const out = e instanceof ApiError && e.status === 401
    setState((old) => (out ? { data: null, out, lost: false } : { ...old, lost: true }))
  }, [])
  const reload = useCallback(async () => {
    try {
      const [me, overview, people, groups, alarms] = await Promise.all([adminApi.me(), adminApi.overview(), adminApi.people(), adminApi.groups(), adminApi.alarms(ALARM_DAYS)])
      const byHandAt = alarms.find((a) => a.origin === BY_HAND)?.dispatched_at ?? null
      setState({ data: { me, overview, people, groups, byHandAt, at: serverNow() }, out: false, lost: false })
    } catch (e) { failed(e) }
  }, [failed])
  useResumingPoll(!state.out, reload, EVERY)

  /** A change: afterwards the page shows what the server has now, and a refusal is said. */
  const run = useCallback(async (change: () => Promise<unknown>): Promise<boolean> => {
    try { await change() } catch (e) {
      toast(e instanceof ApiError ? e.detail : String(e), { tone: 'fail' })
      if (e instanceof ApiError && e.status === 401) failed(e)
      return false
    }
    await reload()
    return true
  }, [failed, reload])
  return { state, reload, run }
}

export const PAGES = ['overview', 'people', 'alarms', 'connections'] as const
export type Page = (typeof PAGES)[number]

export interface Admin {
  data: AdminData
  reload: () => Promise<void>
  run: (change: () => Promise<unknown>) => Promise<boolean>
  /** `quiet`: the people whose phone does not ring */
  go: (page: Page, quiet?: boolean) => void
  /** opens the order; `test`: one that the phones show as a test */
  ring: (test?: boolean) => void
  /** opens who comes to this alarm */
  show: (alarm: Shown) => void
  /** the links made since the page opened, newest first; they stand nowhere else */
  invites: Invite[]
  addInvites: (made: Invite[]) => void
}
export const AdminContext = createContext<Admin | null>(null)
export function useAdmin(): Admin {
  const admin = use(AdminContext)
  if (!admin) throw new Error('outside of the admin page')
  return admin
}
