// The member's own requests.
import { apiBlob, apiDelete, apiGet, apiPost, apiPut } from '../lib/api'
import type { Wire } from '../lib/wire'
import type { AbsenceIn, AnswerIn, Availability, CrewEvent, CrewMessage, CrewStatus, HomeArea, Me, MessageAnswers, MessageIn, ServerAlarm, StatusIn, TargetGroup } from './types'

const CREW = '/api/crew'
const id = encodeURIComponent

export const crewApi = {
  /** ⚠️ Short: the phone does not ring while it waits (./store). */
  signIn: (invite: string) => apiPost(`${CREW}/session`, { invite }, { timeoutMs: 10_000 }),
  /** The answer is the same for every address: it tells nobody who is a member. */
  mailLink: (email: string) => apiPost(`${CREW}/invites/mail`, { email }),
  signOut: () => apiDelete(`${CREW}/session`),
  me: () => apiGet<Me>(`${CREW}/me`),
  /** With those that this officer ordered and did not get (`mine` false). */
  alarms: () => apiGet<ServerAlarm[]>(`${CREW}/alarms?ordered=true`),
  orderForm: () => apiGet<Wire<'DispatchFormOut'>>(`${CREW}/dispatch`),
  order: (body: Wire<'DispatchIn'>) => apiPost<Wire<'DispatchOut'>>(`${CREW}/dispatch`, body),
  endAlarm: (alarm: string, rev: number) => apiPost<ServerAlarm>(`${CREW}/alarms/${id(alarm)}/end`, { rev }),
  answer: (alarm: string, body: AnswerIn) => apiPut<ServerAlarm>(`${CREW}/alarms/${id(alarm)}/answer`, body),
  /** ⚠️ Only a sender that is live rings; in another mode it refuses, and nothing goes out. */
  testAlarm: (device: string) => apiPost(`${CREW}/devices/${id(device)}/test`, { expected_mode: 'live' }),
  endPhone: (device: string) => apiDelete(`${CREW}/devices/${id(device)}`),
  status: (body: StatusIn) => apiPut<CrewStatus>(`${CREW}/status`, body),
  addAbsence: (body: AbsenceIn) => apiPost<CrewStatus>(`${CREW}/absences`, body),
  dropAbsence: (absence: string) => apiDelete<CrewStatus>(`${CREW}/absences/${id(absence)}`),
  homeArea: () => apiGet<HomeArea>(`${CREW}/home-area`),
  availability: () => apiGet<Availability>(`${CREW}/availability`),
  events: () => apiGet<CrewEvent[]>(`${CREW}/events`),
  attachment: (event: string, name: string) => apiBlob(`${CREW}/events/${id(event)}/attachments/${id(name)}`),
  /** One Termin, without `event` all that still come. */
  eventsFile: (event?: string) => apiBlob(`${CREW}/events.ics${event ? `?uid=${id(event)}` : ''}`),
  /** ⚠️ `replace` ends the address there is; without it the station refuses with `calendar_exists`. */
  newCalendar: (replace: boolean) => apiPost<Wire<'CalendarOut'>>(`${CREW}/calendar-token?replace=${replace}`),
  endCalendar: () => apiDelete(`${CREW}/calendar-token`),
  messages: () => apiGet<CrewMessage[]>(`${CREW}/messages`),
  messageGroups: () => apiGet<TargetGroup[]>(`${CREW}/messages/groups`),
  send: (body: MessageIn) => apiPost<Wire<'MessageSentOut'>>(`${CREW}/messages`, body),
  messageAnswers: (message: string) => apiGet<MessageAnswers>(`${CREW}/messages/${id(message)}/answers`),
  choose: (message: string, choice: string) => apiPut(`${CREW}/messages/${id(message)}/answer`, { choice }),
  read: (message: string) => apiPut(`${CREW}/messages/${id(message)}/read`),
}
export type CrewApi = typeof crewApi
