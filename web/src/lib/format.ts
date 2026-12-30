// Dates and times in the station's language and the device's time zone.
import { formatLocale } from '../config/copy'

export { formatLocale }
export const pad2 = (n: number) => String(n).padStart(2, '0')

const formatters = new Map<string, Intl.DateTimeFormat>()
/** A new formatter costs about fifty times what `format()` on a kept one does. */
export function formatDate(date: Date, opts: Intl.DateTimeFormatOptions): string {
  const key = `${formatLocale()} ${JSON.stringify(opts)}`
  const known = formatters.get(key) ?? new Intl.DateTimeFormat(formatLocale(), opts)
  formatters.set(key, known)
  return known.format(date)
}
export const formatTime = (date: Date) => formatDate(date, { hour: '2-digit', minute: '2-digit' })

/** «2030-01-23», of the device's day: sorts and compares as text. */
export const dayKey = (d: Date) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`
export const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n)

export const fillTemplate = (template: string, values: Record<string, string | number>) =>
  template.replace(/\{(\w+)\}/g, (_, key: string) => String(values[key] ?? ''))
