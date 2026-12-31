import { useState } from 'react'
import { ActionButton } from '../components/ActionButton'
import { EmptyState } from '../components/EmptyState'
import { ListCard, ListRow } from '../components/ListRow'
import { ShellLoader } from '../components/ShellLoader'
import { crewText } from '../config/copy'
import { cx } from '../lib/cx'
import { handOver } from '../lib/download'
import { Icon } from '../lib/icons'
import type { CrewEvent } from './types'
import { attempt, useCrew } from './context'
import { CrewPage } from './CrewPage'
import { NotLoaded } from './NotLoaded'
import { addToCalendar, CalendarRow } from './OwnCalendar'
import { eventDay, eventLine } from './words'
import { useFetched } from './useFetched'
import s from './Crew.module.css'

/** A Termin: the date tile, what and where, the member's own line. A tap shows the rest of it. */
export function EventRow({ event }: { event: CrewEvent }) {
  const crew = useCrew()
  const { api, state } = crew
  const [open, setOpen] = useState(false)
  const C = crewText().events
  const day = eventDay(event.start, state.now)
  const comes = !event.cancelled && Date.parse(event.end) > state.now
  const more = !!event.text || event.attachments.length > 0 || comes
  return (
    <>
      <ListRow className={cx(event.cancelled && s.cancelled)} lead={<span className={s.date}><small>{day.weekday}</small><b>{day.day}</b>{day.month && <small>{day.month}</small>}</span>}
        title={event.title} aria-expanded={more ? open : undefined} onClick={more ? () => setOpen(!open) : undefined}
        sub={<>{event.cancelled && <strong className={s.bad}>{C.cancelled} · </strong>}{eventLine(event, state.now)}</>}>
        {event.note && <span className={s.mine}>{event.note}</span>}
      </ListRow>
      {open && (
        <div className={s.more}>
          {event.text && <p>{event.text}</p>}
          {event.attachments.map((name) => (
            <ActionButton key={name} icon={<Icon id="doc" />} run={() => attempt(async () => { await handOver(await api.attachment(event.uid, name), name) })}>{name}</ActionButton>
          ))}
          {comes && <ActionButton icon={<Icon id="calendar-add" />} run={() => attempt(() => addToCalendar(crew, event))}>{crewText().calendar.one}</ActionButton>}
        </div>
      )}
    </>
  )
}

export function EventsScreen({ onBack }: { onBack: () => void }) {
  const { api, state } = useCrew()
  const events = useFetched(api.events)
  const C = crewText().events
  // without the station the few of «Meine Seite» are better than nothing
  const list = events.data ?? (events.failed ? state.me?.next_events : null)
  return (
    <CrewPage title={C.all} onBack={onBack}>
      {events.failed && <NotLoaded some={!!list?.length} onAgain={events.reload} />}
      {list && <CalendarRow />}
      {!list ? !events.failed && <ShellLoader /> : list.length === 0 ? !events.failed && <EmptyState icon="clock" title={C.none} sub={C.noneSub} />
        : <ListCard>{list.map((e) => <EventRow key={e.uid} event={e} />)}</ListCard>}
    </CrewPage>
  )
}
