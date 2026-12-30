// Dates and names as the member's part says them.
import { fillTemplate, formatDate, formatTime } from '../lib/format'
import { crewText } from '../config/copy'
import type { CrewEvent, CrewStatus } from './types'
import { statusWhy } from './availability'

const weekday = (d: Date) => formatDate(d, { weekday: 'short' }).replace('.', '')

export function when(at: string, now: number): string {
  const d = new Date(at)
  const clock = fillTemplate(crewText().clock, { time: formatTime(d) })
  return d.toDateString() === new Date(now).toDateString() ? clock : `${weekday(d)} ${formatDate(d, { day: '2-digit', month: '2-digit' })} ${clock}`
}

/** A date tile's words; the month only when it is not the present one. ⚠️ The day comes from the text itself, which has the station's zone: it must not move with the phone's. */
export const eventDay = (iso: string, now: number) => {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number)
  const day = new Date(y, m - 1, d)
  const today = new Date(now)
  const other = y !== today.getFullYear() || m - 1 !== today.getMonth()
  return { weekday: weekday(day), day: String(d), month: other ? formatDate(day, { month: 'short' }).replace('.', '') : null }
}

export function eventLine(e: CrewEvent): string {
  const C = crewText()
  // the hour of the text too, in a zone that skips none
  const time = e.all_day ? C.events.allDay : fillTemplate(C.clock, { time: formatDate(new Date(`${e.start.slice(0, 16)}Z`), { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' }) })
  return [time, e.place].filter(Boolean).join(' · ')
}

/** The line under «Verfügbar» / «Abwesend». `own`: the member drew an area of their own. */
export function statusLine(status: CrewStatus, own: boolean, now: number): string {
  const C = crewText().status
  const why = statusWhy(status)
  if (own && why === 'areaIn') return C.ownIn
  if (own && why === 'areaOut') return C.ownOut
  return fillTemplate(C[why], { when: status.until ? when(status.until, now) : '' })
}
