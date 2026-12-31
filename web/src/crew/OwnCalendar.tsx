// The Termine in the member's own calendar: a subscription that stays up to date, or a file for once.
import { useState } from 'react'
import { ActionButton } from '../components/ActionButton'
import { ListCard, ListRow } from '../components/ListRow'
import { crewText } from '../config/copy'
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
  const address = async () => {
    if (url) return url
    if (has && !await confirmDialog({ title: C.renewTitle, message: C.renewAsk, confirmLabel: C.renew })) return ''
    let made = ''
    await attempt(async () => { made = (await api.newCalendar()).url; setUrl(made); await store.refresh() })
    return made
  }
  const subscribe = async () => {
    const at = await address()
    if (at) location.assign(at.replace(/^https?:/, 'webcal:'))
  }
  const copy = async () => {
    const at = await address()
    // right after the station's answer a browser may refuse: the address stands there then, and the next tap copies it
    if (at) await navigator.clipboard.writeText(at).then(() => toast(crewText().settings.copied, { tone: 'success' }), () => undefined)
  }
  const end = async () => {
    if (await confirmDialog({ title: C.offTitle, message: C.offAsk, confirmLabel: C.off, danger: true })) await attempt(async () => { await api.endCalendar(); setUrl(''); await store.refresh() })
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

/** One Termin: an app opens the form of the phone's calendar, a browser gets a file. */
export async function addToCalendar({ api, phone }: Pick<Crew, 'api' | 'phone'>, event: CrewEvent): Promise<void> {
  const { title, place, note, text, all_day: allDay } = event
  if (phone) {
    try {
      return await phone.addEvent({ title, place, notes: [note, text].filter(Boolean).join('\n\n'), start: Date.parse(event.start), end: Date.parse(event.end), allDay })
    } catch { /* no calendar on this phone */ }
  }
  await handOver(await api.eventsFile(event.uid), `${title}.ics`)
}
