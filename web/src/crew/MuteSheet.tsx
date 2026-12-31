// «Wie lange soll es still sein?»: the only way to switch the alarms of this phone off.
import { useState } from 'react'
import { Button } from '../components/Button'
import { ListCard, ListRow } from '../components/ListRow'
import { crewText } from '../config/copy'
import { fillTemplate } from '../lib/format'
import { Icon } from '../lib/icons'
import { Sheet } from '../lib/overlays'
import { useCrew } from './context'
import { silence, silences } from './mute'
import { when } from './words'
import s from './Crew.module.css'

export function MuteSheet({ onClose }: { onClose: () => void }) {
  const crew = useCrew()
  const [now] = useState(Date.now)
  const [busy, setBusy] = useState(false)
  const C = crewText().settings
  const choose = async (until: number) => {
    setBusy(true)
    const done = await silence(crew, until)
    setBusy(false)
    if (done) onClose()
  }
  return (
    <Sheet open onClose={onClose} title={C.ringOffTitle} fit footer={<Button variant="primary" size="lg" block onClick={onClose}>{C.ringOffNot}</Button>}>
      <div className={s.stack}>
        <p className={s.lead}>{C.ringOffAsk}</p>
        <ListCard>
          {silences(now).map(({ title, until }) => (
            <ListRow key={title} lead={<Icon id="bell-off" />} title={title} sub={fillTemplate(C.ringOffUntil, { when: when(new Date(until).toISOString(), now) })} disabled={busy} onClick={() => void choose(until)} />
          ))}
        </ListCard>
      </div>
    </Sheet>
  )
}
