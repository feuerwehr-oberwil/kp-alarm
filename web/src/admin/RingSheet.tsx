// An alarm by hand: groups or people of the station's list, then who comes.
import { useCallback, useState } from 'react'
import { Button } from '../components/Button'
import { Chip } from '../components/Chip'
import { ListCard, ListGroup, ListRow } from '../components/ListRow'
import { SearchField } from '../components/SearchField'
import { ApiError } from '../lib/api'
import { cx } from '../lib/cx'
import { words } from '../config/copy'
import { fillTemplate, formatTime } from '../lib/format'
import { Icon } from '../lib/icons'
import { Sheet } from '../lib/overlays'
import { finder } from '../lib/search'
import { serverNow } from '../lib/serverClock'
import { confirmDialog } from '../lib/ui'
import { useResumingPoll } from '../lib/useResumingPoll'
import type { Wire } from '../lib/wire'
import { adminApi } from './api'
import { outcomeKey, reach, ringsAnew, sendOrder, type Mode, type Order, type OrderText } from './ring'
import { Comparison } from './Comparison'
import { useAdmin } from './state'
import { adminText } from './text'
import { BY_HAND, originName } from './way'
import s from './Admin.module.css'

const HITS = 5
const ANSWERS_EVERY = { pollMs: 5_000, resumeGapMs: 2_000 }

export const phoneCount = (n: number) => (n === 1 ? adminText().ring.phoneOne : fillTemplate(adminText().ring.phones, { n }))
const leftOut = (without: number, off: number) => {
  const C = adminText().ring
  return [without > 0 && fillTemplate(C.without, { n: without }), off > 0 && fillTemplate(C.off, { n: off })].filter(Boolean).join(' · ')
}
/** What to say before the order, so that nobody trusts a trial. */
const silence = (mode: Mode) => (mode === 'live' ? '' : mode === 'off' ? adminText().ring.senderOff : adminText().ring.notLive)

/** `order`: how it went, for one that was just sent; the others have a `mode`. */
export type Shown = Pick<Wire<'StationAlarm'>, 'id' | 'title' | 'kind'> & Partial<Pick<Wire<'StationAlarm'>, 'mode' | 'origin' | 'number'>> & { order?: Order }

/** `test`: rings the same, but the phones show a test. It starts with the groups that the station keeps for tests. */
export function RingSheet({ test, onShow, onClose }: { test: boolean; onShow: (alarm: Shown) => void; onClose: () => void }) {
  const { data: { me, people: all, groups } } = useAdmin()
  const C = adminText().ring
  const [to, setTo] = useState<readonly string[]>(() => (test ? groups.filter((g) => g.kind === 'test').map((g) => g.key) : []))
  const [people, setPeople] = useState<readonly string[]>([])
  const [typed, setTyped] = useState('')
  const [title, setTitle] = useState(test ? C.testTitle : '')
  const [address, setAddress] = useState('')
  const [note, setNote] = useState(test ? C.testText : '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  /** learned from a refused order; newer than the page's */
  const [present, setPresent] = useState<Mode | null>(null)

  const fits = finder(typed)
  const hits = typed.trim() ? all.filter((m) => !people.includes(m.person_id) && fits(m.name)).slice(0, HITS) : []
  const { phones, withoutPhone, off } = reach(all, { groups: to, people })
  const mode = present ?? me.mode

  const ring = async () => {
    const text: OrderText = { kind: test ? 'test' : 'alarm', title: title.trim(), address: address.trim(), text: note.trim(), group_keys: [...to], person_ids: [...people] }
    let now = mode, changed = false
    for (;;) {
      const anew = ringsAnew(text)
      if (!await confirmDialog({
        title: fillTemplate(C.ask, { phones: phoneCount(phones) }), message: [`${[text.title, text.address].filter(Boolean).join(', ')}.`, changed && C.modeChanged, anew && C.anew, silence(now) || (test ? C.askTest : C.askText)].filter(Boolean).join(' '), danger: true, confirmLabel: C.confirm,
      })) return
      // the ten minutes ended while the question stood
      if (ringsAnew(text) !== anew) continue
      setBusy(true)
      setError('')
      try {
        const { alarm_id, ...order } = await sendOrder(text, now)
        return onShow({ id: alarm_id, title: text.title, kind: test ? 'test' : 'alarm', order })
      } catch (e) {
        setBusy(false)
        if (!(e instanceof ApiError)) throw e
        // the server runs in another mode than the page said, and sent nothing
        const other = e.code === 'crew_sender_mode' ? (await adminApi.me().catch(() => null))?.mode : undefined
        if (!other) return setError(e.code === 'unknown' ? C.unknown : e.status === 503 && now === 'off' ? C.senderOff : e.status === 0 || e.status >= 500 ? C.lost : `${C.refused} ${e.detail}`)
        setPresent(other)
        now = other
        changed = true
      }
    }
  }
  const toggle = (key: string) => setTo(to.includes(key) ? to.filter((k) => k !== key) : [...to, key])
  const left = leftOut(withoutPhone, off)

  return (
    <Sheet open fit onClose={onClose} title={test ? C.testTitle : C.title}
      footer={<div className={cx(s.stack, s.foot)}>
        {/* beside the button, so that it is seen on every phone without a scroll */}
        {mode !== 'live' && <p className="form-warn" data-mode={mode}>{silence(mode)}</p>}
        {error && <p className="form-warn" role="alert">{error}</p>}
        <Button variant="danger" size="lg" block icon={<Icon id="bell" />} disabled={busy || !phones || !title.trim()} onClick={() => void ring()}>{fillTemplate(C.go, { phones: phoneCount(phones) })}</Button>
      </div>}>
      <div className={s.stack}>
        <div role="group" aria-label={C.groups} className={s.chips}>
          {groups.map((g) => <Chip key={g.key} selected={to.includes(g.key)} onClick={() => toggle(g.key)}>{g.name} · {g.people}</Chip>)}
          {people.map((id) => {
            const name = all.find((m) => m.person_id === id)?.name ?? id
            return <Chip key={id} selected icon={<Icon id="close" />} aria-label={fillTemplate(C.remove, { name })} onClick={() => setPeople(people.filter((p) => p !== id))}>{name}</Chip>
          })}
        </div>
        <SearchField value={typed} onChange={setTyped} placeholder={C.person} aria-label={C.person} />
        {hits.length > 0 && (
          <ListCard>{hits.map((m) => <ListRow key={m.person_id} lead={<Icon id="plus" />} title={m.name} chevron={false} onClick={() => { setPeople([...people, m.person_id]); setTyped('') }} />)}</ListCard>
        )}
        {!test && (
          <div role="group" aria-label={C.templatesLabel} className={s.chips}>
            {C.templates.map((t) => <Chip key={t} outlined onClick={() => setTitle(t)}>{t}</Chip>)}
          </div>
        )}
        <label className="ip-field"><span>{C.subject}</span><input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} /></label>
        <label className="ip-field"><span>{C.address}</span><input value={address} maxLength={200} onChange={(e) => setAddress(e.target.value)} /></label>
        <label className="ip-field"><span>{C.text}</span><textarea className="ip-textarea" rows={2} value={note} maxLength={4000} onChange={(e) => setNote(e.target.value)} /></label>
        <div role="status">
          {!to.length && !people.length ? C.pick : phones ? <strong>{fillTemplate(C.reach, { phones: phoneCount(phones) })}</strong> : <strong>{C.nobody}</strong>}
          {left && <div>{left}</div>}
        </div>
      </div>
    </Sheet>
  )
}

type Answered = Wire<'AlarmAnswersOut'>['people'][number]

export function WhoComes({ alarm, onAnother, onClose }: { alarm: Shown; onAnother: () => void; onClose: () => void }) {
  const [answers, setAnswers] = useState<Wire<'AlarmAnswersOut'> | null>(null)
  /** when the server last answered; `lost` = it did not the last time */
  const [at, setAt] = useState(0)
  const [lost, setLost] = useState(false)
  const load = useCallback(async () => {
    try {
      setAnswers(await adminApi.answers(alarm.id))
      setAt(serverNow())
      setLost(false)
    } catch { setLost(true) }
  }, [alarm.id])
  useResumingPoll(true, load, ANSWERS_EVERY)
  const C = adminText().ring
  const { order: sent } = alarm
  const key = sent && outcomeKey(sent)
  const missed = sent ? leftOut(sent.without_phone, sent.not_on_list ?? 0) : ''
  const rank = ({ answer }: Answered) => ['coming', 'not_coming', null].indexOf(answer)
  const test = alarm.kind === 'test'
  // whatever a phone answered to a test: somebody heard it
  const word = (p: Answered) => (test && p.answer ? <span className={s.good}>{C.confirmed}</span> : p.answer === 'coming' ? <span className={s.good}>{C.coming}</span> : p.answer ? C.notComing : p.rang ? C.heard : p.received ? C.arrived : C.unheard)
  const people = [...answers?.people ?? []].sort((a, b) => rank(a) - rank(b))
  const count = (is: (p: Answered) => unknown) => people.filter(is).length
  const summary = answers && (test
    ? fillTemplate(C.testCounts, { heard: count((p) => p.answer), rang: count((p) => p.rang), received: count((p) => p.received), all: people.length })
    : fillTemplate(C.counts, { coming: answers.counts.coming, no: answers.counts.not_coming, open: answers.counts.open }))
  return (
    <Sheet open fit onClose={onClose} title={alarm.title} footer={<Button size="lg" block onClick={onAnother}>{C.another}</Button>}>
      <div className={s.stack}>
        {sent && key && <p role="status" className={key === 'all' ? s.note : 'form-warn'} data-outcome={key}>{fillTemplate(C[key], { phones: phoneCount(sent.phones), left: missed })}{key === 'again' && missed && ` ${missed}.`}</p>}
        {alarm.origin && <p className={s.summary}>{[originName(alarm.origin), alarm.origin !== BY_HAND && fillTemplate(adminText().alarms.number, { n: alarm.number ?? '' })].filter(Boolean).join(' · ')}</p>}
        {!sent && alarm.mode === 'shadow' && <p className={s.note}>{C.shadowText}</p>}
        {(summary || lost) && (
          <div role="status">
            {summary && <p className={s.summary}>{summary}</p>}
            {lost && <p className={s.old}><Icon id="cloud-off" />{answers ? fillTemplate(adminText().shell.old, { when: formatTime(new Date(at)) }) : words().offline.title}</p>}
          </div>
        )}
        {people.length > 0 ? <ListGroup label={test ? C.whoTest : C.who}>{people.map((p) => <ListRow key={p.person_id} title={p.name} end={word(p)} />)}</ListGroup> : !(lost && !answers) && <p className={s.summary}>{C.waiting}</p>}
        {answers?.comparisons.map((c) => <Comparison key={c.provider} of={c} />)}
      </div>
    </Sheet>
  )
}
