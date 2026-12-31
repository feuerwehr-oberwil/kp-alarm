// Dates and names as the member's part says them.
import { addDays, dayKey, fillTemplate, formatDate, formatTime } from '../lib/format'
import { crewText } from '../config/copy'
import type { CrewEvent, CrewStatus } from './types'
import { statusWhy } from './availability'

const weekday = (d: Date) => formatDate(d, { weekday: 'short' }).replace('.', '')

/** «Sa 23.01.» */
export const dayWord = (d: Date) => `${weekday(d)} ${formatDate(d, { day: '2-digit', month: '2-digit' })}`

export function when(at: string, now: number): string {
  const d = new Date(at)
  const clock = fillTemplate(crewText().clock, { time: formatTime(d) })
  return d.toDateString() === new Date(now).toDateString() ? clock : `${dayWord(d)} ${clock}`
}

/** A date tile's words; the month only when it is not the present one. ⚠️ The day comes from the text itself, which has the station's zone: it must not move with the phone's. */
export const eventDay = (iso: string, now: number) => {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number)
  const day = new Date(y, m - 1, d)
  const today = new Date(now)
  const other = y !== today.getFullYear() || m - 1 !== today.getMonth()
  return { weekday: weekday(day), day: String(d), month: other ? formatDate(day, { month: 'short' }).replace('.', '') : null }
}

/** The hour of the text too, in a zone that skips none. */
const eventClock = (iso: string) => formatDate(new Date(`${iso.slice(0, 16)}Z`), { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })

export function eventLine(e: CrewEvent, now: number): string {
  const C = crewText()
  const day = e.start.slice(0, 10)
  const near = day === dayKey(new Date(now)) ? C.events.today : day === dayKey(addDays(new Date(now), 1)) ? C.events.tomorrow : ''
  const until = e.end?.startsWith(day) && e.end !== e.start ? `–${eventClock(e.end)}` : ''
  const time = e.all_day ? C.events.allDay : fillTemplate(C.clock, { time: eventClock(e.start) + until })
  return [near, time, e.place].filter(Boolean).join(' · ')
}

const isMidnight = (d: Date) => !d.getHours() && !d.getMinutes()
/** Both ends of an absence. Whole days go from midnight to midnight and are said without an hour, the last one included. */
export function spanWords({ from, to }: { from: string; to: string }, now: number) {
  const start = new Date(from)
  return { from: isMidnight(start) ? dayWord(start) : when(from, now), to: untilWord(to, now) }
}
export function untilWord(at: string, now: number): string {
  const d = new Date(at)
  return isMidnight(d) ? dayWord(addDays(d, -1)) : when(at, now)
}

/** Why it is «Verfügbar» / «Abwesend», '' where nothing was said. `own`: the member drew an area of their own. */
export function statusLine(status: CrewStatus, own: boolean, now: number): string {
  const C = crewText().status
  const why = statusWhy(status)
  if (why === 'default') return ''
  if (own && why === 'areaIn') return C.ownIn
  if (own && why === 'areaOut') return C.ownOut
  return fillTemplate(C[why], { when: status.until ? untilWord(status.until, now) : '' })
}
