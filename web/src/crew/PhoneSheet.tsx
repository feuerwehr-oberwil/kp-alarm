// «Dieses Telefon», behind the word at the top of «Meine Seite»: the proof that it rings, what it allows, and the test.
import { ActionButton } from '../components/ActionButton'
import { ListCard, ListGroup, ListRow } from '../components/ListRow'
import { crewText } from '../config/copy'
import { cx } from '../lib/cx'
import { Icon } from '../lib/icons'
import { onIphone } from '../lib/native/crewPhone'
import { Sheet } from '../lib/overlays'
import { CheckRows } from './CheckRows'
import { useCrew } from './context'
import { silence, withEnd } from './mute'
import { useTestAlarm } from './TestAlarm'
import { when } from './words'
import s from './Crew.module.css'

/** The station's time and the phone's own are of the same receipt, so they lie close together. */
const SAME_MS = 60_000

export function PhoneSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const crew = useCrew()
  const { me, phone, alarms, now } = crew.state
  const C = crewText()
  const test = useTestAlarm(phone?.deviceId)
  if (!phone) return null
  const known = me?.devices.find((d) => d.id === phone.deviceId)
  const last = known?.last_rang_at
  const alarm = last && alarms.find((a) => a.received?.rang && Math.abs(Date.parse(a.received.at) - Date.parse(last)) < SAME_MS)
  const registered = phone.registered && !!known?.registered
  return (
    <Sheet open={open} onClose={onClose} title={C.settings.phone} fit
      // a phone that is switched off gets no test alarm either
      footer={phone.muted ? <ActionButton variant="primary" size="lg" block run={() => silence(crew, null)}>{C.phone.unmute}</ActionButton> : test.button}>
      <div className={s.stack}>
        <ListCard>
          {last
            ? <ListRow lead={<Icon id="bell" className={s.good} />} title={onIphone() ? C.phone.lastShown : C.phone.lastRang} sub={[when(last, now), alarm && (alarm.test ? C.test.title : alarm.title)].filter(Boolean).join(' · ')} />
            : <ListRow lead={<Icon id="bell" className={s.warn} />} title={C.phone.never} />}
        </ListCard>
        <ListGroup label={C.phone.checked}>
          <CheckRows phone={phone} ringing />
          <ListRow lead={<Icon id={registered ? 'check' : 'link'} className={cx(registered && s.good)} />} title={C.phone.atStation} end={<span className={registered ? s.good : s.bad}>{registered ? C.settings.ok : C.settings.missing}</span>} />
        </ListGroup>
        {phone.muted ? <p className={s.lead}>{withEnd(C.phone.mutedText, phone, now)}</p> : test.said}
      </div>
    </Sheet>
  )
}
