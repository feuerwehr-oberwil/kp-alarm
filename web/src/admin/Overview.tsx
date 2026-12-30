// «Der Weg des Alarms»: four linked steps, the weak ones marked, and the last alarm.
import { useState, useSyncExternalStore } from 'react'
import { Button } from '../components/Button'
import { cx } from '../lib/cx'
import { fillTemplate } from '../lib/format'
import { Icon, type IconId } from '../lib/icons'
import { phoneCount } from './RingSheet'
import { useAdmin } from './state'
import { adminText } from './text'
import { ago, originName, wayOf, type LastAlarm, type Step, type StepId } from './way'
import s from './Admin.module.css'

const ICONS: Record<StepId, IconId> = { people: 'people', intake: 'radio', phones: 'device', answers: 'check' }

const narrow = window.matchMedia('(max-width: 700px)')
const useNarrow = () => useSyncExternalStore((changed) => { narrow.addEventListener('change', changed); return () => narrow.removeEventListener('change', changed) }, () => narrow.matches)

export function Overview() {
  const { data, go, show, ring } = useAdmin()
  const C = adminText().overview
  const last = data.overview.last_alarm
  const act: Record<StepId, () => void> = {
    people: () => go('connections'),
    intake: () => go('connections'),
    phones: () => (data.overview.last_push?.outcome === 'failed' || data.overview.last_push?.outcome === 'timeout' ? go('connections') : go('people', true)),
    answers: () => last && show(last),
  }
  return (
    <>
      <div className={s.head}>
        <h1>{C.title}</h1>
        <Button icon={<Icon id="phone" />} onClick={() => ring(true)}>{C.test}</Button>
        <Button variant="danger" icon={<Icon id="bell" />} onClick={() => ring()}>{C.ring}</Button>
      </div>
      <div className={s.way}>{wayOf(data).map((step) => <StepCard key={step.id} step={step} onAct={act[step.id]} />)}</div>
      {last && <Last alarm={last} now={data.at} />}
    </>
  )
}

/** On a phone a step without a problem is its state and its number; a tap opens the rest. */
function StepCard({ step, onAct }: { step: Step; onAct: () => void }) {
  const [tapped, setTapped] = useState<boolean | null>(null)
  const folds = useNarrow()
  const open = !folds || (tapped ?? step.weak)
  const head = (
    <>
      <span className={s.stepHead}>
        <Icon id={ICONS[step.id]} /><strong>{adminText().overview[step.id].title}</strong>
        <span className={cx(s.lamp, step.weak ? s.warn : s.ok)}>{step.state}</span>
      </span>
      <span className={s.big}>{step.big}<small>{step.unit}</small></span>
    </>
  )
  return (
    <section className={cx(s.card, s.step, step.weak && s.weak)} data-step={step.id} data-weak={step.weak}>
      {folds ? <button type="button" className={s.fold} aria-expanded={open} onClick={() => setTapped(!open)}>{head}</button> : head}
      {open && <dl>{step.lines.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>}
      {open && step.weak && step.action && <Button block onClick={onAct}>{step.action}</Button>}
    </section>
  )
}

function Last({ alarm, now }: { alarm: LastAlarm; now: number }) {
  const { show } = useAdmin()
  const C = adminText().overview
  const { coming, not_coming: no, open } = alarm.counts
  const when = ago(alarm.dispatched_at, now)
  return (
    <section className={cx(s.card, s.last)} aria-label={C.last}>
      <div>
        <span className="eyebrow">{C.last} · {originName(alarm.origin)}</span>
        <h2>{[alarm.title, alarm.address].filter(Boolean).join(', ')}</h2>
        <small>{alarm.mode === 'live' ? fillTemplate(C.lastLine, { when, phones: phoneCount(alarm.phones), received: alarm.received }) : fillTemplate(C.lastShadow, { when })}</small>
      </div>
      <div>
        <div className={s.bar} aria-hidden>{([['bar-yes', coming], ['bar-no', no], ['bar-open', open]] as const).map(([kind, n]) => n > 0 && <i key={kind} className={s[kind]} style={{ flex: n }} />)}</div>
        <small><b className={s.ok}>{fillTemplate(C.come, { n: coming })}</b> · {fillTemplate(C.rest, { no, open })}</small>
      </div>
      <Button onClick={() => show(alarm)}>{adminText().ring.who}</Button>
    </section>
  )
}
