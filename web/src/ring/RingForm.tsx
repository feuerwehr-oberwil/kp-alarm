// An alarm by hand: groups or people of the station's list. ⚠️ The one form of the admin page and of the officers; it
// takes no part of the admin page along.
import { useState } from 'react'
import { brand } from '../config/brand'
import { Button } from '../components/Button'
import { DropField, DropRow, WriteOrPick } from '../components/DropField'
import { SearchField } from '../components/SearchField'
import { crewText } from '../config/copy'
import { ApiError } from '../lib/api'
import { cx } from '../lib/cx'
import { fillTemplate } from '../lib/format'
import { Icon } from '../lib/icons'
import { Sheet } from '../lib/overlays'
import { finder } from '../lib/search'
import { confirmDialog } from '../lib/ui'
import type { Wire } from '../lib/wire'
import { keepDraft, keptDraft, reach, asksAgain, ringsAnew, sendOrder, type Candidate, type Draft, type Mode, type Order, type OrderText, type Post } from './ring'
import { leftOut, phoneCount, silence } from './words'
import s from './Ring.module.css'

const HITS = 5

/** An order that went out. */
export interface Sent { id: string; title: string; address: string; kind: 'alarm' | 'test'; order: Order }

export function RingForm({ test = false, title: heading, people: all, groups, mode: shown, otherSystem, post, renew, onSent, onClose }: {
  /** rings the same, but the phones show a test. It starts with the groups that the station keeps for tests. */
  test?: boolean
  title: string
  people: readonly Candidate[]
  groups: readonly Wire<'TargetGroup'>[]
  mode: Mode
  /** another alarm system that does not alarm with this one; empty = there is none */
  otherSystem: string
  post: Post
  /** the server's mode of now, and the people as they are now */
  renew: () => Promise<{ mode: Mode; people: readonly Candidate[] }>
  onSent: (sent: Sent) => void
  onClose: () => void
}) {
  const C = crewText().ring
  const slot = test ? 'test' : 'alarm'
  const empty = (): Draft => ({ to: test ? groups.filter((g) => g.kind === 'test').map((g) => g.key) : [], people: [], availableOnly: false, title: test ? C.testTitle : '', address: '', note: test ? C.testText : '' })
  const [kept, setKept] = useState(() => keptDraft(slot))
  const [draft, setDraft] = useState<Draft>(() => kept ?? empty())
  const { to, people, title, address, note } = draft
  // an order without a group has nobody to leave out
  const availableOnly = draft.availableOnly && to.length > 0
  const keep = (next: Draft) => keepDraft(slot, JSON.stringify(next) === JSON.stringify(empty()) ? null : next)
  const [typed, setTyped] = useState('')
  // who gets it comes first, so an empty form shows the choice at once
  const [open, setOpen] = useState<'to' | 'choice' | 'title' | null>(to.length || people.length ? null : 'to')
  const fold = (field: NonNullable<typeof open>) => ({ open: open === field, onOpen: (yes: boolean) => setOpen(yes ? field : null) })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  /** learned from a refused order; newer than the page's */
  const [present, setPresent] = useState<Mode | null>(null)
  const change = (patch: Partial<Draft>) => {
    const next = { ...draft, ...patch }
    setDraft(next)
    // at once: an alarm that comes can take the form away without a close
    keep(next)
    setError('')
  }

  const fits = finder(typed)
  const hits = typed.trim() ? all.filter((m) => !people.includes(m.person_id) && fits(m.name)).slice(0, HITS) : []
  const chosen = { groups: to, people }
  const reached = (list: readonly Candidate[]) => { const r = reach(list, { ...chosen, available_only: availableOnly }); return { ...r, left: leftOut(r.withoutPhone, r.off, r.away) } }
  const { phones, away, left } = reached(all)
  const groupNames = groups.filter((g) => to.includes(g.key)).map((g) => g.name).join(', ')
  const personNames = all.filter((m) => people.includes(m.person_id)).map((m) => m.name).join(', ')
  const names = [availableOnly ? fillTemplate(C.availableOf, { groups: groupNames }) : groupNames, personNames].filter(Boolean).join(', ')
  const drop = () => { keepDraft(slot, null); setKept(null); setDraft(empty()); setOpen(empty().to.length ? null : 'to') }
  const mode = present ?? shown
  
  const text: OrderText = { kind: slot, title: title.trim(), address: address.trim(), text: note.trim(), group_keys: [...to], person_ids: [...people], ...(availableOnly && { available_only: true }) }
  /** ⚠️ the first try may ring already, so its answer can be asked for whatever the count says by now */
  const again = !busy && !!text.title && asksAgain(text)
  /** nobody of the groups is available: the way out is the whole group, but for a first try that has to be asked for first */
  const nobodyHere = availableOnly && !phones && away > 0 && !again

  const ring = async () => {
    let now = mode, changed = false, counts = { phones, left }
    for (;;) {
      const anew = ringsAnew(text)
      if (!await confirmDialog({
        title: fillTemplate(test ? C.askTest : C.ask, { to: names }), lead: [phoneCount(counts.phones), counts.left].filter(Boolean).join(' · '), message: [`${[text.title, text.address].filter(Boolean).join(', ')}.`, changed && C.modeChanged, anew && C.anew, asksAgain(text) && C.firstTry, silence(now) || (test ? C.askTestText : C.askText)].filter(Boolean).join(' '), danger: true, confirmLabel: test ? C.confirmTest : C.confirm,
      })) return
      // the ten minutes ended while the question stood
      if (ringsAnew(text) !== anew) continue
      setBusy(true)
      setError('')
      try {
        const { alarm_id, ...order } = await sendOrder(post, text, now)
        keepDraft(slot, null)
        return onSent({ id: alarm_id, title: text.title, address: text.address ?? '', kind: slot, order })
      } catch (e) {
        setBusy(false)
        if (!(e instanceof ApiError)) throw e
        // the server runs in another mode than the page said, and sent nothing
        const other = e.code === 'crew_sender_mode' ? await renew().catch(() => undefined) : undefined
        if (!other) return setError(e.code === 'nobody_available' ? `${C.nobodyAvailable} ${C.nothingSent}` : e.code === 'unknown' ? C.unknown : e.status === 503 && now === 'off' ? C.senderOff : e.status === 0 || e.status >= 500 ? C.lost : `${C.refused} ${e.detail}`)
        setPresent(other.mode)
        now = other.mode
        counts = reached(other.people)
        changed = true
      }
    }
  }
  const toggle = (key: string) => change({ to: to.includes(key) ? to.filter((k) => k !== key) : [...to, key] })
  const size = (g: Wire<'TargetGroup'>) => (draft.availableOnly ? fillTemplate(C.someOf, { n: g.people - all.filter((m) => m.groups.includes(g.key) && !m.available).length, all: g.people }) : g.people)

  return (
    <Sheet open fit onClose={() => { keep(draft); onClose() }} title={heading}
      footer={<div className={cx(s.stack, s.foot)}>
        {/* beside the button, so that it is seen on every phone without a scroll */}
        {mode !== 'live' ? <p className="form-warn" data-mode={mode}>{silence(mode)}</p>
          : !test && otherSystem && <p className="form-warn">{fillTemplate(C.onlyHere, { app: brand.name, system: otherSystem })}</p>}
        {error && <p className="form-warn" role="alert">{error}</p>}
        <div role="status">
          {!groups.length && !all.length ? C.noList : !to.length && !people.length ? C.pick : phones && !text.title ? [left, crewText().messages.needTitle].filter(Boolean).join(' · ') : [nobodyHere ? !error && C.nobodyAvailable : !phones && !again && C.nobody, left].filter(Boolean).join(' ')}
        </div>
        {again && !error && <p className={s.note} role="status">{C.firstTry}</p>}
        {availableOnly && (nobodyHere || !!error) && <Button block onClick={() => change({ availableOnly: false })}>{C.whole}</Button>}
        <Button variant="danger" size="lg" block icon={<Icon id="bell" />} disabled={busy || (!phones && !again) || !title.trim()} onClick={() => void ring()}>{!phones && again ? C.goAgain : fillTemplate(C.go, { phones: phoneCount(phones) })}</Button>
      </div>}>
      <div className={s.stack}>
        {/* a first try without an answer may be out already */}
        {kept && !again && <div className={s.kept}>{C.kept}<Button variant="quiet" onClick={drop}>{C.drop}</Button></div>}
        <DropField label={C.to} value={[groupNames, personNames].filter(Boolean).join(', ')} hint={C.toHint} {...fold('to')}>
          {groups.map((g) => <DropRow key={g.key} on={to.includes(g.key)} end={size(g)} onClick={() => toggle(g.key)}>{g.name}</DropRow>)}
          {people.map((id) => <DropRow key={id} on onClick={() => change({ people: people.filter((p) => p !== id) })}>{all.find((m) => m.person_id === id)?.name ?? id}</DropRow>)}
          <SearchField value={typed} onChange={setTyped} placeholder={C.person} aria-label={C.person} />
          {hits.map((m) => <DropRow key={m.person_id} on={false} onClick={() => { change({ people: [...people, m.person_id] }); setTyped('') }}>{m.name}</DropRow>)}
        </DropField>
        {!test && groups.length > 0 && (
          <DropField label={C.choice} value={draft.availableOnly ? C.onlyAvailable : C.whole} {...fold('choice')}>
            {[false, true].map((only) => <DropRow key={String(only)} one on={draft.availableOnly === only} onClick={() => { change({ availableOnly: only }); setOpen(null) }}>{only ? C.onlyAvailable : C.whole}</DropRow>)}
          </DropField>
        )}
        {test ? <label className="ip-field"><span>{C.subject}</span><input value={title} maxLength={200} onChange={(e) => change({ title: e.target.value })} /></label>
          : <WriteOrPick label={C.subject} value={title} maxLength={200} hint={C.subjectHint} pick={C.templatesLabel} options={C.templates} onChange={(words) => change({ title: words })} {...fold('title')} />}
        <label className="ip-field"><span>{C.address}</span><input value={address} maxLength={200} onChange={(e) => change({ address: e.target.value })} /></label>
        <label className="ip-field"><span>{C.text}</span><textarea className="ip-textarea" rows={2} value={note} maxLength={4000} onChange={(e) => change({ note: e.target.value })} /></label>
      </div>
    </Sheet>
  )
}
