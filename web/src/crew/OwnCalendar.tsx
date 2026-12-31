// The Termine in the member's own calendar: a subscription that stays up to date, or a file for once.
import { useRef, useState } from 'react'
import { ActionButton } from '../components/ActionButton'
import { ListCard, ListRow } from '../components/ListRow'
import { crewText } from '../config/copy'
import { alarmAsks } from '../lib/alarmFirst'
import { ApiError } from '../lib/api'
import { isAndroid } from '../lib/device'
import { handOver } from '../lib/download'
import { Icon } from '../lib/icons'
import { Sheet } from '../lib/overlays'
import { confirmDialog, toast } from '../lib/ui'
import { attempt, useCrew, type Crew } from './context'
import type { CrewEvent } from './types'
import s from './Crew.module.css'

/** ⚠️ The address works without a sign-in and is shown once: a new one ends the old one. */
export function CalendarRow() {
  const { api, state, store } = useCrew()
  const [open, setOpen] = useState(false)
  const [url, setUrl] = useState('')
  const C = crewText().calendar
  const has = !!state.me?.has_calendar
  /** The one on screen, else a new one. '' = none: the member kept the old one, or the station gave none. */
  const newAddress = async () => {
    let made = ''
    const make = async (replace: boolean) => { made = (await api.newCalendar(replace)).url; setUrl(made); await store.refresh() }
    const renew = async () => !alarmAsks() && confirmDialog({ title: C.renewTitle, message: C.renewAsk, confirmLabel: C.renew })
    await attempt(async () => {
      if (has) return (await renew()) && make(true)
      await make(false).catch(async (e: unknown) => {
        // made on another device, and not known here yet
        if (!(e instanceof ApiError) || e.code !== 'calendar_exists') throw e
        if (await renew()) await make(true)
      })
    })
    // the refresh can find out that the sign-in is over
    return store.get().me ? made : ''
  }
  // one change of the address at a time: a second one would end the address of the first, or show one that is off
  const changing = useRef<Promise<string>>(null)
  const change = (by: () => Promise<string>) => changing.current ??= by().finally(() => { changing.current = null })
  const address = async () => url || await change(newAddress)
  const subscribe = async () => {
    const at = await address()
    if (at && !alarmAsks()) location.assign(at.replace(/^https?:/, 'webcal:'))
  }
  const copy = async () => {
    const at = await address()
    // right after the station's answer a browser may refuse: the address stands there then, and the next tap copies it
    if (at) await navigator.clipboard.writeText(at).then(() => toast(crewText().settings.copied, { tone: 'success' }), () => undefined)
  }
  const end = async () => {
    if (!await confirmDialog({ title: C.offTitle, message: C.offAsk, confirmLabel: C.off, danger: true })) return
    await changing.current
    await change(async () => { await attempt(async () => { await api.endCalendar(); setUrl(''); await store.refresh() }); return '' })
  }
  return (
    <ListCard>
      <ListRow lead={<Icon id="calendar-add" />} title={C.row} sub={C.rowSub} onClick={() => setOpen(true)} />
      <Sheet open={open} onClose={() => setOpen(false)} title={C.title} fit>
        <div className={s.stack}>
          <p className="ip-hint">{C.about}</p>
          {/* Android has nothing that opens a subscription */}
          {!isAndroid && <ActionButton variant="primary" size="lg" block run={subscribe}>{C.subscribe}</ActionButton>}
          <ActionButton block run={() => attempt(async () => handOver(await api.eventsFile(), `${C.fileName}.ics`))}>{C.file}</ActionButton>
          <ActionButton block run={copy}>{C.copy}</ActionButton>
          {isAndroid && <p className="ip-hint">{C.android}</p>}
          {url && <><code className={s.url}>{url}</code><p className="ip-hint">{C.once}</p></>}
          {(has || url) && <ActionButton variant="quiet" block run={end}>{C.off}</ActionButton>}
        </div>
      </Sheet>
    </ListCard>
  )
}

const DAY_MS = 86_400_000
const LONGEST_DAY_MS = 25 * 3_600_000
/** A whole day can come with the same midnight as start and end. It counts 25 hours, as the day has when summer time ends. */
export const endOf = ({ start, end, all_day }: CrewEvent) => Math.max(Date.parse(end), all_day ? Date.parse(start) + LONGEST_DAY_MS : 0)
/** One Termin: an app opens the form of the phone's calendar, a browser gets a file. */
export async function addToCalendar({ api, phone }: Pick<Crew, 'api' | 'phone'>, event: CrewEvent): Promise<void> {
  const { title, place, note, text, start, end, all_day: allDay } = event
  // the station's own days, wherever the phone is; an end at midnight belongs to the day before
  const day = (at: string) => Date.parse(at.slice(0, 10))
  const last = day(end) - (/T00:00/.test(end) ? DAY_MS : 0)
  if (phone) {
    try {
      return await phone.addEvent({ title, place, notes: [note, text].filter(Boolean).join('\n\n'), ...(allDay ? { start: day(start), end: Math.max(day(start), last) } : { start: Date.parse(start), end: Date.parse(end) }), allDay })
    } catch { /* no calendar on this phone */ }
  }
  await handOver(await api.eventsFile(event.uid), `${title}.ics`)
}
