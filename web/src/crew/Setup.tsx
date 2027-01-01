// After the sign-in: one step for each thing the phone must allow, one for what it cannot tell (Apple Watch, the lists of Samsung
// and Xiaomi), then a test alarm on the locked phone. A step that is in order already is not shown. «Später» goes on; «Meine Seite»
// keeps saying what is missing.
import { useState } from 'react'
import { Button } from '../components/Button'
import { brand } from '../config/brand'
import { crewText } from '../config/copy'
import { cx } from '../lib/cx'
import { fillTemplate } from '../lib/format'
import { Icon } from '../lib/icons'
import { onIphone, type CrewCheck, type CrewExtraCheck } from '../lib/native/crewPhone'
import { checksOf, unknownOf } from './phoneReady'
import { attempt, useCrew } from './context'
import { useTestAlarm } from './TestAlarm'
import { readArea } from './myArea'
import { useFetched } from './useFetched'
import s from './Crew.module.css'

export function Setup({ onDone }: { onDone: () => void }) {
  const { state, store, phone, api } = useCrew()
  // the steps of this visit, fixed at its start: an allowed one must not renumber the others
  // a new sign-in deleted the area while the permission stayed, so the place counts only with an area
  const [steps] = useState(() => {
    const now = state.phone
    if (!now) return []
    const missing = checksOf(now, onIphone()).filter((c) => !now.checks[c.id] || (c.id === 'location' && !now.area.on))
    // the place comes last: without it the phone rings all the same
    return [...missing.filter((c) => c.id !== 'location'), ...unknownOf(now, onIphone()), ...missing.filter((c) => c.id === 'location')]
  })
  const [at, setAt] = useState(0)
  /** the maker's list was open: the phone cannot tell what the member did there */
  const [opened, setOpened] = useState(false)
  const area = useFetched(() => readArea(api, state.me?.home_area_version ?? null))
  const test = useTestAlarm(state.phone?.deviceId, true)
  const C = crewText()
  if (!phone || !state.phone) return null
  const now = steps[at]
  const unknown = now?.unknown ? now : null
  const step = now?.unknown ? null : now
  const total = steps.length + 1
  // nothing to allow there, so no button that says so
  const withSound = step?.id === 'loud' && onIphone()
  const allowed = !!step && state.phone.checks[step.id]
  const hint = step?.id === 'location' ? (!allowed ? C.setup.always : area.data && !area.data.own ? C.setup.ownArea : null)
    : state.phone.xiaomi && (step?.id === 'notifications' || step?.id === 'battery') ? C.setup.xiaomi[step.id] : null

  const allow = async (what: CrewCheck | CrewExtraCheck) => {
    let noArea = false
    const ok = await attempt(async () => {
      // no question about what is allowed already
      if (!state.phone?.checks[what]) store.setPhone(await phone.ask({ what }))
      // Android calls the place in order only once it watches an area, so the area comes before the check.
      // Without one there is nothing to watch yet: the member draws it in the settings.
      noArea = what === 'location' && !await store.area?.turnOn()
    })
    if (ok && (noArea || store.get().phone?.checks[what])) setAt((n) => n + 1)
  }
  const openList = async () => { if (await attempt(() => phone.ask({ what: 'maker' }))) setOpened(true) }
  return (
    <main className={cx(s.door, s.setup)}>
      <div className={s.progress} role="progressbar" aria-label={C.setup.progress} aria-valuemin={1} aria-valuemax={total} aria-valuenow={at + 1} aria-valuetext={fillTemplate(C.setup.step, { n: at + 1, total })}>
        {Array.from({ length: total }, (_, i) => <i key={i} className={cx(i <= at && s.past)} />)}
      </div>
      <p className="eyebrow">{fillTemplate(C.setup.step, { n: at + 1, total })}</p>
      <div key={at} className={s.setupBody}>
        <div className={cx(s.hero, withSound && s.heroWarn)}><span><Icon id={now?.icon ?? 'bell'} /></span></div>
        {withSound ? (
          <>
            <h1 className={s.pageTitle}>{C.phone.withSoundTitle}</h1>
            <p className={s.lead}>{C.phone.withSoundText}</p>
          </>
        ) : unknown ? (
          <>
            <h1 className={s.pageTitle}>{C.setup.unknown[unknown.id].title}</h1>
            <p className={s.lead}>{fillTemplate(C.setup.unknown[unknown.id].text, { app: brand.name })}</p>
            <p className={s.why}>{C.setup.unknown[unknown.id].why}</p>
          </>
        ) : step ? (
          <>
            <h1 className={s.pageTitle}>{C.setup.steps[step.id].title}</h1>
            <p className={s.lead}>{step.id === 'notifications' && onIphone() ? C.setup.iphoneAnswer : C.setup.steps[step.id].text}</p>
            <p className={s.why}>{C.setup.steps[step.id].why}</p>
            {hint && <p className={s.lead}>{hint}</p>}
          </>
        ) : (
          <>
            <h1 className={s.pageTitle}>{C.test.title}</h1>
            <p className={s.why}>{C.test.why}</p>
            {test.said}
          </>
        )}
      </div>
      <div className={s.foot}>
        {withSound ? <Button variant="primary" size="lg" block onClick={() => setAt(at + 1)}>{C.setup.next}</Button> : unknown ? (
          <>
            {unknown.id !== 'watch' && <Button variant={opened ? 'secondary' : 'primary'} size="lg" block onClick={() => void openList()}>{C.setup.openSettings}</Button>}
            <Button variant={opened || unknown.id === 'watch' ? 'primary' : 'secondary'} size="lg" block onClick={() => setAt(at + 1)}>{opened || unknown.id === 'watch' ? C.setup.next : C.setup.later}</Button>
          </>
        ) : step ? (
          <>
            <Button variant="primary" size="lg" block onClick={() => void allow(step.id)}>{allowed ? C.phone.unmute : C.setup.allow}</Button>
            <Button size="lg" block onClick={() => setAt(at + 1)}>{C.setup.later}</Button>
          </>
        ) : (
          <>
            {test.button}
            <Button size="lg" block variant={test.proven ? 'primary' : 'secondary'} onClick={onDone}>{test.heard ? C.setup.done : C.setup.withoutTest}</Button>
          </>
        )}
      </div>
    </main>
  )
}
