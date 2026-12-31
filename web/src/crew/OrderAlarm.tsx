// «Alarm auslösen» for an officer: the form, then in one sentence how it went. A chunk of its own (./CrewApp).
import { useState } from 'react'
import { Button } from '../components/Button'
import { ShellLoader } from '../components/ShellLoader'
import { crewText } from '../config/copy'
import { Sheet } from '../lib/overlays'
import { OrderSaid } from '../ring/OrderSaid'
import { RingForm, type Sent } from '../ring/RingForm'
import { outcomeKey } from '../ring/ring'
import { useCrew } from './context'
import { useFetched } from './useFetched'
import s from './Crew.module.css'

/** `onSee`: opens who comes. ⚠️ It stays in the page under an alarm that comes meanwhile, so the form keeps its words. */
export default function OrderAlarm({ onSee, onClose }: { onSee: (alarm: string) => void; onClose: () => void }) {
  const { api, store, state } = useCrew()
  const { data: form, failed } = useFetched(api.orderForm)
  const [sent, setSent] = useState<Sent | null>(null)
  const [opening, setOpening] = useState(false)
  /** the alarm could not be loaded; the result stays, and the button tries again */
  const [missing, setMissing] = useState(false)
  const C = crewText()
  if (sent) {
    const see = async () => {
      setOpening(true)
      await store.refresh()
      setOpening(false)
      const here = store.get().alarms.some((a) => a.id === sent.id)
      setMissing(!here)
      if (here) onSee(sent.id)
    }
    const went = !['notLive', 'none'].includes(outcomeKey(sent.order))
    return (
      <Sheet open fit onClose={onClose} title={sent.title} footer={(
        <div className={s.sheetFoot}>
          {missing && !state.alarms.some((a) => a.id === sent.id) && <p className="form-warn" role="alert">{C.offline}</p>}
          {went && <Button variant="primary" size="lg" block disabled={opening} onClick={() => void see()}>{C.ring.see}</Button>}
          <Button variant="quiet" block onClick={onClose}>{C.ring.done}</Button>
        </div>
      )}>
        <div className={s.stack}>
          <OrderSaid order={sent.order} />
          {sent.address && <p className={s.lead}>{sent.address}</p>}
        </div>
      </Sheet>
    )
  }
  if (!form) {
    return <Sheet open fit onClose={onClose} title={C.alarm.order}>{failed ? <p className="form-warn" role="alert">{C.ring.offline}</p> : <ShellLoader />}</Sheet>
  }
  return (
    <RingForm title={C.alarm.order} people={form.people} groups={form.groups} mode={form.mode} otherSystem={form.other_alarm_system}
      post={api.order} renew={api.orderForm} onClose={onClose}
      onSent={(done) => { setSent(done); void store.refresh() }} />
  )
}
