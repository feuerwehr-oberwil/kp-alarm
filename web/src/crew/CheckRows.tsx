import { ListRow } from '../components/ListRow'
import { crewText } from '../config/copy'
import { cx } from '../lib/cx'
import { Icon } from '../lib/icons'
import { onIphone, type CrewCheck, type CrewExtraCheck, type CrewPhoneState } from '../lib/native/crewPhone'
import { confirmDialog } from '../lib/ui'
import { attempt, useCrew } from './context'
import { checksOf } from './phoneReady'
import s from './Crew.module.css'

/** What the phone allows, a row each. A tap on a missing one asks the system for it. `ringing`: only what the ringing needs. */
export function CheckRows({ phone: now, ringing }: { phone: CrewPhoneState; ringing?: boolean }) {
  const { store, phone } = useCrew()
  const C = crewText()
  const ask = async (what: CrewCheck | CrewExtraCheck) => {
    const { title, text, why } = C.setup.steps[what]
    // ⚠️ Google demands these words before each way to the system's question
    if (what === 'location' && !await confirmDialog({ title, message: [text, why, C.setup.always].join(' '), confirmLabel: C.setup.allow })) return
    await attempt(async () => { if (phone) store.setPhone(await phone.ask({ what })) })
  }
  return checksOf(now, onIphone()).filter(({ id }) => !ringing || id !== 'location').map(({ id, icon }) => {
    const ok = now.checks[id]
    const title = id === 'location' ? C.settings.place : C.setup.steps[id].title
    if (id === 'loud' && !ok && onIphone()) return <ListRow key={id} lead={<Icon id={icon} />} title={title} sub={C.phone.withSoundTitle} end={<span className={s.warn}>{C.phone.withSound}</span>} />
    return <ListRow key={id} lead={<Icon id={ok ? 'check' : icon} className={cx(ok && s.good)} />} title={title} end={<span className={ok ? s.good : s.bad}>{ok ? C.settings.ok : C.settings.missing}</span>} onClick={ok ? undefined : () => void ask(id)} />
  })
}
