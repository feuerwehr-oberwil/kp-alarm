// «Der Weg des Alarms»: four linked steps, the weak ones marked, and the last alarm.
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { ActionButton } from '../components/ActionButton'
import { Button } from '../components/Button'
import { words } from '../config/copy'
import { ListCard, ListRow } from '../components/ListRow'
import { when } from '../crew/words'
import { cx } from '../lib/cx'
import { fillTemplate, formatTime } from '../lib/format'
import { Icon, type IconId } from '../lib/icons'
import { Sheet } from '../lib/overlays'
import type { Wire } from '../lib/wire'
import { adminApi } from './api'
import { phoneCount } from '../ring/words'
import { useAdmin } from './state'
import { adminText } from './text'
import { ago, comeText, originName, wayOf, type LastAlarm, type Step, type StepId } from './way'
import s from './Admin.module.css'

const ICONS: Record<StepId, IconId> = { people: 'people', intake: 'radio', phones: 'device', answers: 'check' }

const narrow = window.matchMedia('(max-width: 700px)')
const useNarrow = () => useSyncExternalStore((changed) => { narrow.addEventListener('change', changed); return () => narrow.removeEventListener('change', changed) }, () => narrow.matches)

export function Overview() {
  const { data, go, show, ring, run } = useAdmin()
  const C = adminText().overview
  const { last_alarm: last, restored } = data.overview
  const act: Record<StepId, () => void> = {
    people: () => go('connections'),
    intake: () => go('connections'),
    phones: () => (data.overview.last_push?.outcome === 'failed' || data.overview.last_push?.outcome === 'timeout' ? go('connections') : go('people', true)),
    answers: () => last && show(last),
  }
  return (
    <>
      {restored && <div className={cx('form-warn', s.restored)} role="status"><Icon id="warn" /><span className="form-warn-text">{fillTemplate(C.restored, { when: when(restored.copied_at, data.at) })}</span><Button onClick={() => void run(adminApi.copySeen)}>{C.restoredSeen}</Button></div>}
      <div className={s.head}>
        <h1>{C.title}</h1>
        <Button icon={<Icon id="phone" />} onClick={() => ring(true)}>{C.test}</Button>
        <Button variant="danger" icon={<Icon id="bell" />} onClick={() => ring()}>{C.ring}</Button>
      </div>
      <div className={s.way}>{wayOf(data).map((step) => <StepCard key={step.id} step={step} onAct={act[step.id]} />)}</div>
      {last && <Last alarm={last} now={data.at} />}
      <Proof now={data.at} />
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
        <span className={cx(s.lamp, step.weak ? s.warn : step.unproved ? s.faint : s.ok)}>{step.state}</span>
      </span>
      <span className={s.big}>{step.big}<small>{step.unit}</small></span>
    </>
  )
  return (
    <section className={cx(s.card, s.step, step.weak ? s.weak : step.unproved && s.unproved)} data-step={step.id} data-weak={step.weak}>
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
        <small><b className={s.ok}>{comeText(coming)}</b> · {fillTemplate(C.rest, { no, open })}</small>
      </div>
      <Button onClick={() => show(alarm)}>{adminText().ring.who}</Button>
    </section>
  )
}

/** Whether the real alarms got through, as one line; a tap shows each of them. */
function Proof({ now }: { now: number }) {
  /** `at`: when the server gave them */
  const [{ alarms, at }, setProof] = useState<{ alarms: Wire<'AlarmProof'>[]; at: number }>({ alarms: [], at: 0 })
  const [failed, setFailed] = useState(false)
  const [open, setOpen] = useState(false)
  const C = adminText().proof
  // `now` moves with every load of the page
  const asked = useRef(0)
  const load = useCallback(() => {
    const turn = ++asked.current
    return adminApi.proof().then((alarms) => { if (turn === asked.current) { setProof({ alarms, at: now }); setFailed(false) } }, () => { if (turn === asked.current) setFailed(true) })
  }, [now])
  useEffect(() => { void load() }, [load])
  const old = failed && fillTemplate(adminText().shell.old, { when: formatTime(new Date(at)) })
  const sum = (of: (a: Wire<'AlarmProof'>) => number) => alarms.reduce((n, a) => n + of(a), 0)
  const got = (a: Wire<'AlarmProof'>) => a.people - a.nothing
  // ⚠️ nobody may read a failed load as «no alarm»
  if (failed && !alarms.length) return <ListCard className={s.proof}><ListRow title={C.title} sub={adminText().shell.loadFailed} end={<ActionButton run={load}>{words().retry}</ActionButton>} /></ListCard>
  return alarms.length > 0 && (
    <ListCard className={s.proof}>
      <ListRow title={C.title} sub={[fillTemplate(C.line, { got: sum(got), all: sum((a) => a.people), n: alarms.length }), old].filter(Boolean).join(' · ')} onClick={() => setOpen(true)} />
      <Sheet open={open} title={C.title} onClose={() => setOpen(false)}>
        <ListCard>
          {alarms.map((a) => <ListRow endInTitle key={a.id} title={a.title} end={fillTemplate(C.of, { got: got(a), all: a.people })}
            sub={[when(a.opened_at, now), fillTemplate(C.signs, { answered: a.answered, rang: a.rang, shown: a.shown }), a.failed && C.failed].filter(Boolean).join(' · ')} />)}
        </ListCard>
      </Sheet>
    </ListCard>
  )
}
