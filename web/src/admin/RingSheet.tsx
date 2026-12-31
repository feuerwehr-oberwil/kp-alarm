// An alarm by hand on the admin page: the form (../ring), then who comes.
import { useCallback, useState, type ReactNode } from 'react'
import { ActionButton } from '../components/ActionButton'
import { Button } from '../components/Button'
import { ListCard, ListGroup, ListRow } from '../components/ListRow'
import { ApiError } from '../lib/api'
import { cx } from '../lib/cx'
import { crewText, words } from '../config/copy'
import { when } from '../crew/words'
import { fillTemplate, formatTime } from '../lib/format'
import { Icon } from '../lib/icons'
import { Sheet } from '../lib/overlays'
import { serverNow, serverNowIso } from '../lib/serverClock'
import { confirmDialog, toast } from '../lib/ui'
import { useResumingPoll } from '../lib/useResumingPoll'
import type { Wire } from '../lib/wire'
import { OrderSaid } from '../ring/OrderSaid'
import type { Candidate, Order } from '../ring/ring'
import { RingForm } from '../ring/RingForm'
import { adminApi } from './api'
import { Comparison, comparisonLine } from './Comparison'
import { useAdmin } from './state'
import { adminText } from './text'
import { BY_HAND, comeText, originName } from './way'
import s from './Admin.module.css'

const ANSWERS_EVERY = { pollMs: 5_000, resumeGapMs: 2_000 }

/** `order`: how it went, for one that was just sent; the others have a `mode`. */
export type Shown = Pick<Wire<'StationAlarm'>, 'id' | 'title' | 'kind' | 'address' | 'dispatched_at'> & Partial<Pick<Wire<'StationAlarm'>, 'mode' | 'origin' | 'number'>> & { order?: Order }

const candidates = (people: readonly Wire<'MemberOut'>[]): Candidate[] => people.map((m) => ({ ...m, rings: m.rings && !m.muted, phones: m.devices.filter((d) => d.registered && !d.muted).length }))

/** `test`: one that the phones show as a test. */
export function RingSheet({ test, onShow, onClose }: { test: boolean; onShow: (alarm: Shown) => void; onClose: () => void }) {
  const { data: { me, people, groups } } = useAdmin()
  return (
    <RingForm test={test} title={test ? crewText().ring.testTitle : adminText().ring.title} people={candidates(people)} groups={groups} mode={me.mode} otherSystem={me.other_alarm_system ?? ''}
      post={adminApi.ring} renew={async () => { const [now, list] = await Promise.all([adminApi.me(), adminApi.people()]); return { mode: now.mode, people: candidates(list) } }} onSent={(sent) => onShow({ ...sent, dispatched_at: serverNowIso() })} onClose={onClose} />
  )
}

type Answered = Wire<'AlarmAnswersOut'>['people'][number]
/** The server ends an alarm by itself after this long. */
const ENDS_MS = 6 * 3_600_000
const MISSED = ' missed', AWAY = ' away'
/** The best news first. */
const outcome = ({ answer, sign }: Answered) => (sign === 'answered' ? (answer === 'coming' ? 0 : 1) : sign === 'rang' ? 2 : sign === 'shown' ? 3 : 4)

export function WhoComes({ alarm: asked, onAnother, onClose }: { alarm: Shown; onAnother: () => void; onClose: () => void }) {
  const { data: { people: all }, openPerson } = useAdmin()
  /** which of the lines at the top stands open: who was not reached, or the comparison with this system */
  const [opened, setOpened] = useState<string | null>(null)
  const [{ alarm, answers }, setSeen] = useState<{ alarm: Shown; answers: Wire<'AlarmAnswersOut'> | null }>({ alarm: asked, answers: null })
  /** when the server last answered; `offline` = it did not the last time */
  const [at, setAt] = useState(0)
  const [offline, setOffline] = useState(false)
  const load = useCallback(async () => {
    try {
      // ⚠️ in this order: the title and address are never older than the revision that «Alarm beenden» sends
      const answers = await adminApi.answers(asked.id)
      const alarm = (await adminApi.alarms(1)).find((a) => a.id === asked.id)
      setSeen((old) => ({ alarm: { ...old.alarm, ...alarm }, answers }))
      setAt(serverNow())
      setOffline(false)
    } catch { setOffline(true) }
  }, [asked.id])
  useResumingPoll(true, load, ANSWERS_EVERY)
  const C = adminText().ring, P = adminText().people
  const { order: sent } = alarm
  const test = alarm.kind === 'test'
  // whatever a phone answered to a test: somebody heard it
  const word = (p: Answered) => (p.sign === 'answered' ? (test ? <span className={s.good}>{C.confirmed}</span> : p.answer === 'coming' ? <span className={s.good}>{C.coming}</span> : C.notComing) : p.sign === 'rang' ? C.heard : p.sign === 'shown' ? C.arrived : <span className={s.attention}>{C.unheard}</span>)
  // a test is for finding those that it did not reach
  const people = [...answers?.people ?? []].sort((a, b) => (outcome(a) - outcome(b)) * (test ? -1 : 1))
  const count = (...signs: Answered['sign'][]) => people.filter((p) => signs.includes(p.sign)).length
  const summary = answers && (test
    ? fillTemplate(C.testCounts, { heard: count('answered'), rang: count('rang'), received: count('answered', 'rang', 'shown'), all: people.length })
    : fillTemplate(C.counts, { come: comeText(answers.counts.coming), no: answers.counts.not_coming, open: answers.counts.open }))
  const why = new Map(answers?.not_rung.map((p) => [p.person_id, p]))
  const lost = people.filter((p) => p.sign === 'nothing')
  const missed = answers?.mode !== 'live' ? [] : [...lost.map((p) => why.get(p.person_id) ?? { ...p, reason: 'rings' as const }), ...[...why.values()].filter((p) => p.reason !== 'away' && !people.some((q) => q.person_id === p.person_id))]
  // left out on purpose, so nobody missed them
  const away = answers?.not_rung.filter((p) => p.reason === 'away') ?? []
  const reasons = { rings: C.unheard, no_phone: P.noPhone, phone_does_not_ring: P.silent, switched_off: P.muted, not_on_list: P.off, other_group: C.otherGroup, away: C.awayWhy }
  const row = (p: { person_id: string; name: string }, end: ReactNode) => <ListRow key={p.person_id} title={p.name} end={end} onClick={all.some((m) => m.person_id === p.person_id) ? () => openPerson(p.person_id) : undefined} />
  const toggle = (line: string) => setOpened(opened === line ? null : line)
  const compared = answers?.comparisons.find((c) => c.provider === opened)

  const E = crewText().alarm
  const canEnd = answers?.mode === 'live' && !test && !answers.closed_at && serverNow() - Date.parse(alarm.dispatched_at) < ENDS_MS
  const end = async (rev: number) => {
    if (!await confirmDialog({ title: [alarm.title, alarm.address].filter(Boolean).join(', '), message: E.endAsk, confirmLabel: E.end, danger: true })) return
    await adminApi.endAlarm(alarm.id, rev).catch((e: unknown) => toast(e instanceof ApiError && e.code !== 'alarm_reopened' ? e.detail : E.reopened, { tone: 'warn' }))
    await load()
  }
  const now = serverNow()
  const by = alarm.origin ? [originName(alarm.origin), alarm.origin !== BY_HAND && fillTemplate(adminText().alarms.number, { n: alarm.number ?? '' })] : []
  return (
    <Sheet open fit onClose={onClose} title={alarm.title} footer={<div className={cx(s.stack, s.foot)}>
      {canEnd && <ActionButton variant="danger" size="lg" block run={() => end(answers.rev)}>{E.end}</ActionButton>}
      <Button variant="quiet" block onClick={onAnother}>{C.another}</Button>
    </div>}>
      <div className={s.stack}>
        {sent && <OrderSaid order={sent} />}
        <div className={s.about}>
          <p>{[when(alarm.dispatched_at, now), ...by, answers?.ordered_by].filter(Boolean).join(' · ')}</p>
          {alarm.address && <p>{alarm.address}</p>}
          {answers?.closed_at && <p>{[fillTemplate(C.endedAt, { when: when(answers.closed_at, now) }), answers.closed_by].filter(Boolean).join(' · ')}</p>}
        </div>
        {!sent && alarm.mode === 'shadow' && <p className={s.note}>{C.shadowText}</p>}
        {(summary || offline) && (
          <div role="status">
            {summary && <p className={s.summary}>{summary}</p>}
            {offline && <p className={s.old}><Icon id="cloud-off" />{answers ? fillTemplate(adminText().shell.old, { when: formatTime(new Date(at)) }) : words().offline.title}</p>}
          </div>
        )}
        {answers && missed.length + away.length + answers.comparisons.length > 0 && (
          <ListCard>
            {missed.length > 0 && <ListRow lead={<Icon id="bell-off" className={s.warn} />} title={<span className={s.attention}>{fillTemplate(C.missed, { n: missed.length })}</span>} aria-expanded={opened === MISSED} onClick={() => toggle(MISSED)} />}
            {away.length > 0 && <ListRow lead={<Icon id="people" />} title={fillTemplate(C.awayLine, { n: away.length })} aria-expanded={opened === AWAY} onClick={() => toggle(AWAY)} />}
            {answers.comparisons.map((c) => <ListRow key={c.provider} lead={<Icon id="people" />} title={comparisonLine(c)} aria-expanded={opened === c.provider} onClick={() => toggle(c.provider)} />)}
          </ListCard>
        )}
        {opened === MISSED && missed.length > 0 && <ListGroup label={C.missedTitle}>{missed.map((p) => row(p, reasons[p.reason]))}</ListGroup>}
        {opened === AWAY && away.length > 0 && <ListGroup label={C.awayTitle}>{away.map((p) => row(p, reasons[p.reason]))}</ListGroup>}
        {compared && <Comparison of={compared} />}
        {people.length > 0 ? <ListGroup label={test ? C.whoTest : C.who}>{people.map((p) => row(p, word(p)))}</ListGroup> : !(offline && !answers) && <p className={s.summary}>{C.waiting}</p>}
      </div>
    </Sheet>
  )
}
