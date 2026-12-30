// An alarm by hand: groups or people of the station's list, then who comes.
import { useCallback, useState, type ReactNode } from 'react'
import { Button } from '../components/Button'
import { Chip } from '../components/Chip'
import { ListCard, ListGroup, ListRow } from '../components/ListRow'
import { SearchField } from '../components/SearchField'
import { ApiError } from '../lib/api'
import { cx } from '../lib/cx'
import { crewText, words } from '../config/copy'
import { when } from '../crew/words'
import { fillTemplate, formatTime } from '../lib/format'
import { Icon } from '../lib/icons'
import { Sheet } from '../lib/overlays'
import { finder } from '../lib/search'
import { serverNow, serverNowIso } from '../lib/serverClock'
import { confirmDialog, toast } from '../lib/ui'
import { useResumingPoll } from '../lib/useResumingPoll'
import type { Wire } from '../lib/wire'
import { adminApi } from './api'
import { outcomeKey, reach, ringsAnew, sendOrder, type Mode, type Order, type OrderText } from './ring'
import { Comparison, comparisonLine } from './Comparison'
import { useAdmin } from './state'
import { adminText } from './text'
import { BY_HAND, comeText, originName } from './way'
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
export type Shown = Pick<Wire<'StationAlarm'>, 'id' | 'title' | 'kind' | 'address' | 'dispatched_at'> & Partial<Pick<Wire<'StationAlarm'>, 'mode' | 'origin' | 'number'>> & { order?: Order }

interface Draft { to: readonly string[]; people: readonly string[]; title: string; address: string; note: string }
/** How long a closed form keeps its words. */
const DRAFT_MS = 10 * 60_000
/** The forms that were closed before they were sent, only in this page's memory. */
const drafts: { alarm?: Draft & { at: number }; test?: Draft & { at: number } } = {}

/** `test`: rings the same, but the phones show a test. It starts with the groups that the station keeps for tests. */
export function RingSheet({ test, onShow, onClose }: { test: boolean; onShow: (alarm: Shown) => void; onClose: () => void }) {
  const { data: { me, people: all, groups } } = useAdmin()
  const C = adminText().ring
  const slot = test ? 'test' : 'alarm'
  const empty = (): Draft => ({ to: test ? groups.filter((g) => g.kind === 'test').map((g) => g.key) : [], people: [], title: test ? C.testTitle : '', address: '', note: test ? C.testText : '' })
  const [kept, setKept] = useState(() => { const old = drafts[slot]; return old && Date.now() - old.at < DRAFT_MS ? old : null })
  const [draft, setDraft] = useState<Draft>(() => kept ?? empty())
  const { to, people, title, address, note } = draft
  const change = (patch: Partial<Draft>) => setDraft((old) => ({ ...old, ...patch }))
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  /** learned from a refused order; newer than the page's */
  const [present, setPresent] = useState<Mode | null>(null)

  const fits = finder(typed)
  const hits = typed.trim() ? all.filter((m) => !people.includes(m.person_id) && fits(m.name)).slice(0, HITS) : []
  const { phones, withoutPhone, off } = reach(all, { groups: to, people })
  const names = [...groups.filter((g) => to.includes(g.key)), ...all.filter((m) => people.includes(m.person_id))].map((t) => t.name).join(', ')
  const left = leftOut(withoutPhone, off)
  const drop = () => { delete drafts[slot]; setKept(null); setDraft(empty()) }
  const close = () => {
    if (JSON.stringify(draft) !== JSON.stringify(empty())) drafts[slot] = { ...draft, at: Date.now() }
    else delete drafts[slot]
    onClose()
  }
  const mode = present ?? me.mode

  const ring = async () => {
    const text: OrderText = { kind: test ? 'test' : 'alarm', title: title.trim(), address: address.trim(), text: note.trim(), group_keys: [...to], person_ids: [...people] }
    let now = mode, changed = false
    for (;;) {
      const anew = ringsAnew(text)
      if (!await confirmDialog({
        title: fillTemplate(test ? C.askTest : C.ask, { to: names }), lead: [phoneCount(phones), left].filter(Boolean).join(' · '), message: [`${[text.title, text.address].filter(Boolean).join(', ')}.`, changed && C.modeChanged, anew && C.anew, silence(now) || (test ? C.askTestText : C.askText)].filter(Boolean).join(' '), danger: true, confirmLabel: test ? C.confirmTest : C.confirm,
      })) return
      // the ten minutes ended while the question stood
      if (ringsAnew(text) !== anew) continue
      setBusy(true)
      setError('')
      try {
        const { alarm_id, ...order } = await sendOrder(text, now)
        delete drafts[slot]
        return onShow({ id: alarm_id, title: text.title, address: text.address ?? '', dispatched_at: serverNowIso(), kind: slot, order })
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
  const toggle = (key: string) => change({ to: to.includes(key) ? to.filter((k) => k !== key) : [...to, key] })

  return (
    <Sheet open fit onClose={close} title={test ? C.testTitle : C.title}
      footer={<div className={cx(s.stack, s.foot)}>
        {/* beside the button, so that it is seen on every phone without a scroll */}
        {mode !== 'live' && <p className="form-warn" data-mode={mode}>{silence(mode)}</p>}
        {error && <p className="form-warn" role="alert">{error}</p>}
        <div role="status">{!to.length && !people.length ? C.pick : [!phones && C.nobody, left].filter(Boolean).join(' ')}</div>
        <Button variant="danger" size="lg" block icon={<Icon id="bell" />} disabled={busy || !phones || !title.trim()} onClick={() => void ring()}>{fillTemplate(C.go, { phones: phoneCount(phones) })}</Button>
      </div>}>
      <div className={s.stack}>
        {kept && <div className={s.kept}>{C.kept}<Button variant="quiet" onClick={drop}>{C.drop}</Button></div>}
        <div role="group" aria-label={C.groups} className={s.chips}>
          {groups.map((g) => <Chip key={g.key} selected={to.includes(g.key)} onClick={() => toggle(g.key)}>{g.name} · {g.people}</Chip>)}
          {people.map((id) => {
            const name = all.find((m) => m.person_id === id)?.name ?? id
            return <Chip key={id} selected icon={<Icon id="close" />} aria-label={fillTemplate(C.remove, { name })} onClick={() => change({ people: people.filter((p) => p !== id) })}>{name}</Chip>
          })}
        </div>
        <SearchField value={typed} onChange={setTyped} placeholder={C.person} aria-label={C.person} />
        {hits.length > 0 && (
          <ListCard>{hits.map((m) => <ListRow key={m.person_id} lead={<Icon id="plus" />} title={m.name} chevron={false} onClick={() => { change({ people: [...people, m.person_id] }); setTyped('') }} />)}</ListCard>
        )}
        {!test && (
          <div role="group" aria-label={C.templatesLabel} className={s.chips}>
            {C.templates.map((t) => <Chip key={t} outlined onClick={() => change({ title: t })}>{t}</Chip>)}
          </div>
        )}
        <label className="ip-field"><span>{C.subject}</span><input value={title} maxLength={200} onChange={(e) => change({ title: e.target.value })} /></label>
        <label className="ip-field"><span>{C.address}</span><input value={address} maxLength={200} onChange={(e) => change({ address: e.target.value })} /></label>
        <label className="ip-field"><span>{C.text}</span><textarea className="ip-textarea" rows={2} value={note} maxLength={4000} onChange={(e) => change({ note: e.target.value })} /></label>
      </div>
    </Sheet>
  )
}

type Answered = Wire<'AlarmAnswersOut'>['people'][number]
/** The server ends an alarm by itself after this long. */
const ENDS_MS = 6 * 3_600_000
const MISSED = ' missed'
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
  const key = sent && outcomeKey(sent)
  const missedLine = sent ? leftOut(sent.without_phone, sent.not_on_list ?? 0) : ''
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
  const missed = answers?.mode !== 'live' ? [] : [...lost.map((p) => why.get(p.person_id) ?? { ...p, reason: 'rings' as const }), ...[...why.values()].filter((p) => !people.some((q) => q.person_id === p.person_id))]
  const reasons = { rings: C.unheard, no_phone: P.noPhone, phone_does_not_ring: P.silent, switched_off: P.muted, not_on_list: P.off, other_group: C.otherGroup }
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
      {canEnd && <Button variant="danger" size="lg" block onClick={() => void end(answers.rev)}>{E.end}</Button>}
      <Button variant="quiet" block onClick={onAnother}>{C.another}</Button>
    </div>}>
      <div className={s.stack}>
        {sent && key && <p role="status" className={key === 'all' ? s.note : 'form-warn'} data-outcome={key}>{fillTemplate(C[key], { phones: phoneCount(sent.phones), left: missedLine })}{key === 'again' && missedLine && ` ${missedLine}.`}</p>}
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
        {answers && missed.length + answers.comparisons.length > 0 && (
          <ListCard>
            {missed.length > 0 && <ListRow lead={<Icon id="bell-off" className={s.warn} />} title={<span className={s.attention}>{fillTemplate(C.missed, { n: missed.length })}</span>} aria-expanded={opened === MISSED} onClick={() => toggle(MISSED)} />}
            {answers.comparisons.map((c) => <ListRow key={c.provider} lead={<Icon id="people" />} title={comparisonLine(c)} aria-expanded={opened === c.provider} onClick={() => toggle(c.provider)} />)}
          </ListCard>
        )}
        {opened === MISSED && missed.length > 0 && <ListGroup label={C.missedTitle}>{missed.map((p) => row(p, reasons[p.reason]))}</ListGroup>}
        {compared && <Comparison of={compared} />}
        {people.length > 0 ? <ListGroup label={test ? C.whoTest : C.who}>{people.map((p) => row(p, word(p)))}</ListGroup> : !(offline && !answers) && <p className={s.summary}>{C.waiting}</p>}
      </div>
    </Sheet>
  )
}
