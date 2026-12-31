// The requests of the admin page. Its session has its own cookie; a member's opens nothing here.
import { apiDelete, apiGet, apiPost, apiPut } from '../lib/api'
import type { Wire } from '../lib/wire'

const ADMIN = '/api/admin'
const id = encodeURIComponent

export const adminApi = {
  askLink: (email: string) => apiPost(`${ADMIN}/link`, { email } satisfies Wire<'LinkIn'>),
  signIn: (secret: string) => apiPost(`${ADMIN}/session`, { secret } satisfies Wire<'SignIn'>),
  signOut: () => apiDelete(`${ADMIN}/session`),
  me: () => apiGet<Wire<'AdminOut'>>(`${ADMIN}/me`),
  overview: () => apiGet<Wire<'OverviewOut'>>(`${ADMIN}/overview`),
  people: () => apiGet<Wire<'MemberOut'>[]>(`${ADMIN}/people`),
  groups: () => apiGet<Wire<'TargetGroup'>[]>(`${ADMIN}/groups`),
  change: (person: string, body: Wire<'MemberIn'>) => apiPut(`${ADMIN}/people/${person}`, body),
  /** `device` null = every phone of this person */
  endPhones: (person: string, device: string | null) => apiDelete(`${ADMIN}/people/${person}/phones${device ? `/${id(device)}` : ''}`),
  endBrowser: (person: string, session: string) => apiDelete(`${ADMIN}/people/${person}/sessions/${session}`),
  /** whom `ringAll` would switch on */
  whoIsOff: () => apiGet<Wire<'RingAllOut'>>(`${ADMIN}/people/ring-all`),
  ringAll: () => apiPost(`${ADMIN}/people/ring-all`),
  invite: (body: Wire<'InviteIn'>) => apiPost<Wire<'InviteOut'>[]>(`${ADMIN}/invites`, body),
  alarms: (days: number) => apiGet<Wire<'StationAlarm'>[]>(`${ADMIN}/alarms?days=${days}`),
  answers: (alarm: string) => apiGet<Wire<'AlarmAnswersOut'>>(`${ADMIN}/alarms/${id(alarm)}/answers`),
  /** `rev`: what the page showed of it */
  endAlarm: (alarm: string, rev: number) => apiPost(`${ADMIN}/alarms/${id(alarm)}/end`, { rev } satisfies Wire<'EndIn'>),
  proof: () => apiGet<Wire<'AlarmProof'>[]>(`${ADMIN}/alarms/proof`),
  ring: (body: Wire<'DispatchIn'>) => apiPost<Wire<'DispatchOut'>>(`${ADMIN}/dispatch`, body),
  /** somebody read that the data are a copy */
  copySeen: () => apiDelete(`${ADMIN}/restored`),
  sync: (body: Partial<Wire<'SyncIn'>>) => apiPost<Wire<'PeopleDoor'>>(`${ADMIN}/sync`, body),
}
