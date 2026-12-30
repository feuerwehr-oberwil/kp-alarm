import { useState } from 'react'
import { cx } from '../lib/cx'
import { addDays, dayKey, formatDate } from '../lib/format'
import { Icon } from '../lib/icons'
import { IconButton } from './Button'
import { ListCard } from './ListRow'
import s from './MonthCalendar.module.css'

/** A Monday: the names of the week come from the language. */
const WEEK = Array.from({ length: 7 }, (_, i) => new Date(2024, 0, 1 + i))
const MONTHS_AHEAD = 24

/** One month to tap days in; days are `dayKey`s. Days before `today` cannot be chosen. */
export function MonthCalendar({ today, first, last, taken, onDay, labels }: {
  today: Date
  first: string | null
  /** null = only the first one is chosen yet */
  last: string | null
  /** a day that is planned already: it is shown, and can be chosen all the same */
  taken: (day: string) => boolean
  onDay: (day: string) => void
  labels: { back: string; on: string; taken: string }
}) {
  const [ahead, setAhead] = useState(0)
  const start = new Date(today.getFullYear(), today.getMonth() + ahead, 1)
  const days = Array.from({ length: new Date(start.getFullYear(), start.getMonth() + 1, 0).getDate() }, (_, i) => addDays(start, i))
  const now = dayKey(today)
  const end = last ?? first
  return (
    <ListCard className={s.month}>
      <div className={s.head}>
        <IconButton label={labels.back} disabled={!ahead} onClick={() => setAhead(ahead - 1)}><Icon id="chevron-left" /></IconButton>
        <span aria-live="polite">{formatDate(start, { month: 'long', year: 'numeric' })}</span>
        <IconButton label={labels.on} disabled={ahead === MONTHS_AHEAD} onClick={() => setAhead(ahead + 1)}><Icon id="chevron" /></IconButton>
      </div>
      <div className={s.grid}>
        {WEEK.map((d) => <small key={d.getDate()} aria-hidden>{formatDate(d, { weekday: 'short' }).replace('.', '')}</small>)}
        {days.map((d, i) => {
          const day = dayKey(d)
          const chosen = !!first && !!end && day >= first && day <= end
          const planned = !chosen && taken(day)
          /** where a band of the same kind begins and ends */
          const opens = chosen ? day === first : !taken(dayKey(addDays(d, -1))), closes = chosen ? day === end : !taken(dayKey(addDays(d, 1)))
          return (
            <button key={day} type="button" disabled={day < now} aria-pressed={chosen} style={i ? undefined : { gridColumnStart: (d.getDay() + 6) % 7 + 1 }}
              aria-label={[formatDate(d, { weekday: 'long', day: 'numeric', month: 'long' }), planned && labels.taken].filter(Boolean).join(', ')}
              className={cx(s.day, day === now && s.today, planned && s.taken, chosen && s.in, chosen && (opens || closes) && s.edge, (chosen || planned) && opens && s.first, (chosen || planned) && closes && s.last)}
              onClick={() => onDay(day)}>{d.getDate()}</button>
          )
        })}
      </div>
    </ListCard>
  )
}
