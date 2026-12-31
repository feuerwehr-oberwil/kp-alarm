// «Abwesenheit planen»: a tap on the first and one on the last day. Whole days, unless somebody gives the hours.
import { useState } from 'react'
import { Button } from '../components/Button'
import { MonthCalendar } from '../components/MonthCalendar'
import { crewText } from '../config/copy'
import { fillTemplate, pad2 } from '../lib/format'
import { Icon } from '../lib/icons'
import type { AbsenceIn, CrewStatus } from './types'
import { spanWords } from './words'
import s from './Crew.module.css'

const STEP_MIN = 15
const DAY_START = '00:00', DAY_END = '24:00'
const CLOCKS = Array.from({ length: 24 * 60 / STEP_MIN }, (_, i) => `${pad2(Math.floor(i * STEP_MIN / 60))}:${pad2(i * STEP_MIN % 60)}`)

/** «24:00» is the midnight after the day. */
const instant = (day: string, clock: string) => {
  const [y, mo, d] = day.split('-').map(Number), [h, mi] = clock.split(':').map(Number)
  return new Date(y, mo - 1, d, h, mi).toISOString()
}
/** The absence touches this day. */
const covers = ({ from, to }: AbsenceIn, day: string) => Date.parse(from) < Date.parse(instant(day, DAY_END)) && Date.parse(to) > Date.parse(instant(day, DAY_START))

/** The fields and their button apart: the button stands in the foot of the sheet, whatever the month needs. */
export function usePlanAbsence({ planned, now, busy, onPlan }: { planned: CrewStatus['absences']; now: number; busy: boolean; onPlan: (span: AbsenceIn) => void }) {
  const [days, setDays] = useState<{ first: string; last: string | null } | null>(null)
  const [clocks, setClocks] = useState<{ from: string; to: string } | null>(null)
  const A = crewText().away
  const tap = (day: string) => setDays(days && !days.last && day >= days.first ? { ...days, last: day } : { first: day, last: null })
  const span = days && { from: instant(days.first, clocks?.from ?? DAY_START), to: instant(days.last ?? days.first, clocks?.to ?? DAY_END) }
  const wrong = !!span && (Date.parse(span.to) <= Date.parse(span.from) || Date.parse(span.to) <= now)
  const said = span && !wrong && spanWords(span, now)
  const clock = (label: string, value: string, all: string[], set: (v: string) => void) => (
    <label className="ip-field"><span>{label}</span><select value={value} onChange={(e) => set(e.target.value)}>{all.map((c) => <option key={c}>{c}</option>)}</select></label>
  )
  const fields = (
    <>
      <h3 className="eyebrow">{A.plan}</h3>
      <MonthCalendar today={new Date(now)} first={days?.first ?? null} last={days?.last ?? null} taken={(day) => planned.some((a) => covers(a, day))} onDay={tap}
        labels={{ back: A.monthBack, on: A.monthOn, taken: A.planned }} />
      {clocks ? (
        <div className={s.pair}>
          {clock(A.firstAt, clocks.from, CLOCKS, (from) => setClocks({ ...clocks, from }))}
          {clock(A.lastAt, clocks.to, [...CLOCKS.slice(1), DAY_END], (to) => setClocks({ ...clocks, to }))}
        </div>
      ) : <Button variant="quiet" className={s.quietLeft} icon={<Icon id="clock" />} disabled={!days} onClick={() => setClocks({ from: DAY_START, to: DAY_END })}>{A.times}</Button>}
      {wrong && <p className="form-warn" role="alert">{A.order}</p>}
    </>
  )
  const button = (
    <Button variant="primary" size="lg" block disabled={busy || !said} onClick={() => { if (span) onPlan(span) }}>
      {!said ? A.pickDays : said.from === said.to ? fillTemplate(A.planDay, said) : fillTemplate(A.planSpan, said)}
    </Button>
  )
  return { fields, button }
}
