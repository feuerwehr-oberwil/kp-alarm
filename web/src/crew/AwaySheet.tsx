// «Abwesend»: until the member is back, for a while, or planned ahead by days (./PlanAbsence).
// ⚠️ It stops no alarm of the centre: the sheet says so.
import { useState } from 'react'
import { Button, IconButton } from '../components/Button'
import { ListCard, ListRow } from '../components/ListRow'
import { crewText } from '../config/copy'
import { fillTemplate } from '../lib/format'
import { Icon } from '../lib/icons'
import { Sheet } from '../lib/overlays'
import { serverNow } from '../lib/serverClock'
import { toast } from '../lib/ui'
import type { AbsenceIn, CrewStatus } from './types'
import { backToAutomatic, goAway, iso } from './availability'
import { attempt, useCrew } from './context'
import { usePlanAbsence } from './PlanAbsence'
import { spanWords, when } from './words'
import s from './Crew.module.css'

function tomorrowMorning(now: number): string {
  const d = new Date(now)
  d.setDate(d.getDate() + 1)
  d.setHours(6, 0, 0, 0)
  return d.toISOString()
}

export function AwaySheet({ status, automatic, onClose }: { status: CrewStatus; automatic: boolean; onClose: () => void }) {
  const { api, store, state } = useCrew()
  const [now] = useState(serverNow)
  const [busy, setBusy] = useState(false)
  const A = crewText().away
  const C = crewText()
  // without the permission the phone never says that the member is back
  const area = state.phone?.checks.location && state.phone.area.on ? state.phone.area : undefined
  const watching = !!area

  const change = async (act: () => Promise<CrewStatus>, close = true) => {
    setBusy(true)
    const ok = await attempt(async () => store.setStatus(await act()))
    setBusy(false)
    if (ok && close) onClose()
    return ok
  }
  const twoHours = iso(now + 2 * 3_600_000)
  const morning = tomorrowMorning(now)
  const add = async (span: AbsenceIn) => {
    if (await change(() => api.addAbsence(span))) toast(A.saved, { tone: 'success' })
  }
  const plan = usePlanAbsence({ planned: status.absences, now, busy, onPlan: (span) => void add(span) })
  return (
    <Sheet open onClose={onClose} title={A.title} fit footer={plan.button}>
      <div className={s.stack}>
        {!automatic && <Button variant="go" size="lg" block disabled={busy} onClick={() => void change(() => backToAutomatic(api, status, area))}>{watching ? A.automatic : C.status.again}</Button>}
        <ListCard>
          <ListRow title={watching ? A.untilBack : A.untilSaid} sub={watching ? A.untilBackSub : undefined} disabled={busy} onClick={() => void change(() => goAway(api, null))} />
          <ListRow title={A.hours} sub={fillTemplate(A.until, { when: when(twoHours, now) })} disabled={busy} onClick={() => void change(() => goAway(api, twoHours))} />
          <ListRow title={A.tomorrow} sub={fillTemplate(A.until, { when: when(morning, now) })} disabled={busy} onClick={() => void change(() => goAway(api, morning))} />
        </ListCard>
        <p className="ip-hint">{A.note}</p>
        {plan.fields}
        {status.absences.length > 0 && (
          <>
            <h3 className="eyebrow">{A.planned}</h3>
            <ListCard>
              {status.absences.map((a) => {
                const { from, to } = spanWords(a, now)
                return <ListRow key={a.id} title={from === to ? from : `${from} – ${to}`}
                  end={<IconButton label={A.remove} disabled={busy} onClick={() => void change(() => api.dropAbsence(a.id), false)}><Icon id="trash" /></IconButton>} />
              })}
            </ListCard>
          </>
        )}
      </div>
    </Sheet>
  )
}
