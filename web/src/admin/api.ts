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
  invite: (body: Wire<'InviteIn'>) => apiPost<Wire<'InviteOut'>[]>(`${ADMIN}/invites`, body),
  alarms: (days: number) => apiGet<Wire<'StationAlarm'>[]>(`${ADMIN}/alarms?days=${days}`),
  answers: (alarm: string) => apiGet<Wire<'AlarmAnswersOut'>>(`${ADMIN}/alarms/${id(alarm)}/answers`),
  ring: (body: Wire<'DispatchIn'>) => apiPost<Wire<'DispatchOut'>>(`${ADMIN}/dispatch`, body),
  sync: (body: Wire<'SyncIn'>) => apiPost<Wire<'PeopleDoor'>>(`${ADMIN}/sync`, body),
}
