// Dates and times in the station's language and the device's time zone.
import { formatLocale } from '../config/copy'

export { formatLocale }
export const pad2 = (n: number) => String(n).padStart(2, '0')
/** «07:05», the same in every language: the form a time field reads and writes. */
export const hhmm = (d: Date) => `${pad2(d.getHours())}:${pad2(d.getMinutes())}`

const formatters = new Map<string, Intl.DateTimeFormat>()
/** A new formatter costs about fifty times what `format()` on a kept one does. */
export function formatDate(date: Date, opts: Intl.DateTimeFormatOptions): string {
  const key = `${formatLocale()} ${JSON.stringify(opts)}`
  const known = formatters.get(key) ?? new Intl.DateTimeFormat(formatLocale(), opts)
  formatters.set(key, known)
  return known.format(date)
}
export const formatTime = (date: Date) => formatDate(date, { hour: '2-digit', minute: '2-digit' })

export const fillTemplate = (template: string, values: Record<string, string | number>) =>
  template.replace(/\{(\w+)\}/g, (_, key: string) => String(values[key] ?? ''))

export const FIELD_DAY_EMPTY = '--.--.'
export const FIELD_CLOCK_EMPTY = '--:--'
export const FIELD_WHEN_EMPTY = `${FIELD_DAY_EMPTY} ${FIELD_CLOCK_EMPTY}`
/** The day half of a time field; the year only when it is not `refYear`. */
export const fieldDay = (d: Date, refYear: number) =>
  `${pad2(d.getDate())}.${pad2(d.getMonth() + 1)}.${d.getFullYear() === refYear ? '' : d.getFullYear()}`

const HOUR_MS = 3_600_000
/** The instant a wall time names (`mo` 1–12). null when the spring change skips it; in autumn, when it
 *  comes twice, the one in the same offset as `prefer`, else the first. */
export function wallInstant(v: { y: number; mo: number; d: number; h: number; mi: number }, prefer?: Date): Date | null {
  const guess = new Date(v.y, v.mo - 1, v.d, v.h, v.mi).getTime()
  const hits = [-HOUR_MS, 0, HOUR_MS].map((dt) => new Date(guess + dt)).filter((c) =>
    c.getFullYear() === v.y && c.getMonth() === v.mo - 1 && c.getDate() === v.d && c.getHours() === v.h && c.getMinutes() === v.mi)
  return hits.find((c) => prefer && c.getTimezoneOffset() === prefer.getTimezoneOffset()) ?? hits[0] ?? null
}

/** Every day from `from` to `to`, both included, at midnight. */
export function dayRange(from: Date, to: Date): Date[] {
  const days: Date[] = []
  for (let d = new Date(from.getFullYear(), from.getMonth(), from.getDate()); d <= to; d = new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1)) days.push(d)
  return days
}
/** A row of the wheel's day column: «Mo 05.10.». */
export const fmtWheelDay = (d: Date) => `${formatDate(d, { weekday: 'short' }).replace('.', '')} ${pad2(d.getDate())}.${pad2(d.getMonth() + 1)}.`
