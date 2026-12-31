// Everybody on the roster: whose phone rings, who still needs an invitation, what to do with a lost phone.
import { useDeferredValue, useRef, useState } from 'react'
import { ActionButton } from '../components/ActionButton'
import { Button } from '../components/Button'
import { EmptyState } from '../components/EmptyState'
import { ListGroup, ListRow } from '../components/ListRow'
import { SearchField } from '../components/SearchField'
import { OnOff, Segmented } from '../components/Segmented'
import { crewText } from '../config/copy'
import { cx } from '../lib/cx'
import { fillTemplate, formatDate } from '../lib/format'
import { Icon } from '../lib/icons'
import { newId } from '../lib/ids'
import { Sheet } from '../lib/overlays'
import { finder } from '../lib/search'
import { confirmDialog, toast } from '../lib/ui'
import type { Wire } from '../lib/wire'
import { adminApi } from './api'
import { InviteList } from './Invites'
import { useAdmin, type Member } from './state'
import { adminText } from './text'
import { ago, isReached, phoneLacks, phoneSays, phoneWord } from './way'
import s from './Admin.module.css'

const TONE = { off: 'faint', muted: 'faint', ready: 'ok', shown_only: 'warn', unknown: 'warn', silent: 'err', invited: 'warn', noPhone: 'faint' } as const
const PLATFORM = { android: 'Android', ios: 'iPhone', web: 'Browser' } as const

/** `again`: the person has an open link, which this page knows only by its last day; it ends for the new one. */
type Target = Pick<Wire<'InviteIn'>, 'person_id' | 'all_without_phone' | 'replaces'> & { again?: boolean }

/** ⚠️ One id per wish, kept until the server answered: the same tap again after a lost answer must not send a
 *  second mail. */
function useInvite() {
  const { run, addInvites } = useAdmin()
  const waiting = useRef<{ key: string; id: string; second: string } | null>(null)
  return ({ again, ...target }: Target) => run(async () => {
    const key = JSON.stringify(target)
    if (waiting.current?.key !== key) waiting.current = { key, id: newId(), second: newId() }
    let made = await adminApi.invite({ all_without_phone: false, ...target, operation_id: waiting.current.id })
    // a link of the last minute stays until it is named; «ended»: the answer to the second request was lost
    if (again && (made[0]?.state === 'open' || made[0]?.state === 'ended')) made = await adminApi.invite({ all_without_phone: false, ...target, replaces: made[0].invite_id, operation_id: waiting.current.second })
    waiting.current = null
    addInvites(made)
  })
}

/** The switch of one person. Off is quickly tapped and heard only in the next alarm, so it can be taken back. */
function useRings() {
  const { run } = useAdmin()
  const change = async ({ person_id, name }: Pick<Member, 'person_id' | 'name'>, rings: boolean) => {
    const done = await run(() => adminApi.change(person_id, { rings }))
    const C = adminText().people
    if (done && !rings) toast(fillTemplate(C.offNow, { name }), { action: { label: C.undo, run: () => void change({ person_id, name }, true) } })
  }
  return change
}

export function People({ quiet, onQuiet }: { quiet: boolean; onQuiet: (quiet: boolean) => void }) {
  const { data: { me, people, groups, at }, run, invites, openPerson } = useAdmin()
  const [typed, setTyped] = useState('')
  const [links, setLinks] = useState(false)
  const invite = useInvite()
  const setRings = useRings()
  const C = adminText().people
  const fits = finder(useDeferredValue(typed))
  const groupName = (key: string) => groups.find((g) => g.key === key)?.name ?? key
  /** a row holds nine of them: the short names, where the station has some */
  const groupShort = (key: string) => groups.find((g) => g.key === key)?.short ?? groupName(key)
  const shown = people.filter((m) => (!quiet || !isReached(m)) && [m.name, ...m.groups.map(groupName)].some(fits))
  // the server leaves out who has an open link
  const without = people.filter((m) => !m.devices.length && !m.invite_open_until).length
  const undecided = me.trial ? 0 : people.filter((m) => !m.rings && !m.off_on_purpose).length
  const inviteAll = async () => {
    if (await confirmDialog({ message: C.inviteAllAsk, confirmLabel: C.invite }) && await invite({ all_without_phone: true })) setLinks(true)
  }
  const ringAll = () => run(async () => {
    const { undecided: names = [], left_off: off = [] } = await adminApi.whoIsOff()
    if (await confirmDialog({ title: C.ringAllAsk, lead: `${names.length}: ${names.join(', ')}`, message: off.length ? fillTemplate(C.ringAllBut, { names: off.join(', ') }) : C.ringAllText, confirmLabel: C.ringAllGo })) await adminApi.ringAll()
  })
  return (
    <>
      <div className={s.head}>
        <h1>{C.title}</h1>
        {invites.length > 0 && <Button icon={<Icon id="qr" />} onClick={() => setLinks(true)}>{fillTemplate(C.openLinks, { n: invites.length })}</Button>}
        {undecided > 0 && <ActionButton icon={<Icon id="bell" />} run={ringAll}>{fillTemplate(C.ringAll, { n: undecided })}</ActionButton>}
        {without > 0 && <ActionButton icon={<Icon id="mail" />} run={inviteAll}>{fillTemplate(C.inviteAll, { n: without })}</ActionButton>}
      </div>
      <p className={s.summary}>{fillTemplate(C.summary, { ready: people.filter(isReached).length, total: people.length })}</p>
      <div className={s.tools}>
        <SearchField value={typed} onChange={setTyped} placeholder={C.search} aria-label={C.search} />
        <Segmented ariaLabel={C.phones} value={quiet} onChange={onQuiet} options={[{ value: false, label: C.all }, { value: true, label: C.quiet }]} />
      </div>
      {!shown.length && <EmptyState title={C.none} />}
      {shown.length > 0 && (
        <ul className={cx(s.card, s.people)}>
          {shown.map((m) => (
            <li key={m.person_id}>
              <button type="button" onClick={() => openPerson(m.person_id)}>
                <span><strong>{m.name}</strong><small>{m.groups.map(groupShort).join(' · ')}</small></span>
                <PhoneState member={m} now={at} />
                <small className={s.wide}>{m.last_contact_at && fillTemplate(C.contact, { when: ago(m.last_contact_at, at) })}</small>
              </button>
              <OnOff ariaLabel={fillTemplate(C.ringsFor, { name: m.name })} value={m.rings} onChange={(rings) => setRings(m, rings)} />
            </li>
          ))}
        </ul>
      )}
      <Sheet open={links} title={C.invites} onClose={() => setLinks(false)}>
        <InviteList invites={invites} onNew={(i) => void invite({ person_id: i.person_id, replaces: i.invite_id })} />
      </Sheet>
    </>
  )
}

function PhoneState({ member, now }: { member: Member; now: number }) {
  const word = phoneWord(member)
  const until = member.invite_open_until
  // the reason in place of a bare «does not ring»
  const phone = member.devices.find((d) => d.state === word)
  return <span className={cx(s.lamp, s[TONE[word]])} data-phone={word}>{phone ? phoneSays(phone, now) : fillTemplate(adminText().people[word], { date: until ? formatDate(new Date(until), { day: '2-digit', month: '2-digit' }) : '' })}</span>
}

export function PersonSheet({ member: m, onClose }: { member: Member; onClose: () => void }) {
  const { data: { me, at }, run, invites } = useAdmin()
  const onInvite = useInvite()
  const setRings = useRings()
  const [busy, setBusy] = useState(false)
  const C = adminText().people
  const browsers = m.browsers ?? []
  const mine = invites.filter((i) => i.person_id === m.person_id)
  const invite = async (target: Target) => { setBusy(true); await onInvite(target); setBusy(false) }
  const day = (at: string) => formatDate(new Date(at), { day: '2-digit', month: '2-digit' })
  const known = (since: string | null | undefined, seen: string) => [since && fillTemplate(C.since, { when: day(since) }), fillTemplate(C.contact, { when: ago(seen, at) })].filter(Boolean).join(' · ')
  const end = async (question: string, does: () => Promise<unknown>) => { if (await confirmDialog({ message: question, confirmLabel: C.end, danger: true })) { setBusy(true); await run(does); setBusy(false) } }
  const setAdmin = async (admin: boolean) => {
    if (!admin || await confirmDialog({ message: fillTemplate(C.adminAsk, { name: m.name }), confirmLabel: C.grant })) await run(() => adminApi.change(m.person_id, { admin }))
  }
  return (
    <Sheet open fit title={m.name} onClose={onClose}>
      <div className={s.stack}>
        <PhoneState member={m} now={at} />
        <ListGroup label={C.phones}>
          <ListRow lead={<Icon id="bell" />} title={C.rings} end={<OnOff ariaLabel={C.rings} value={m.rings} onChange={(rings) => setRings(m, rings)} />} />
          {m.devices.map((d) => {
            const phone = d.model || PLATFORM[d.platform]
            return <ListRow endInTitle key={d.id} lead={<Icon id="device" />} title={phone} sub={known(d.created_at, d.last_seen_at)} end={<span className={s.bad}>{C.end}</span>} chevron={false} disabled={busy}
              aria-label={fillTemplate(C.endOne, { phone })} onClick={() => void end(fillTemplate(C.endOneAsk, { name: m.name, phone }), () => adminApi.endPhones(m.person_id, d.id))}><span className={cx(s.lamp, s[TONE[d.state ?? 'unknown']])}>{phoneSays(d, at)}</span></ListRow>
          })}
          {!m.devices.length && <ListRow title={C.noPhone} sub={m.has_email ? undefined : C.noEmail} />}
          {browsers.map((b) => <ListRow endInTitle key={b.session_id} lead={<Icon id="link" />} title={PLATFORM.web} sub={known(b.signed_in_at, b.last_seen_at)} end={<span className={s.bad}>{C.end}</span>} chevron={false} disabled={busy}
            aria-label={fillTemplate(C.endOne, { phone: PLATFORM.web })} onClick={() => void end(fillTemplate(C.endBrowserAsk, { name: m.name }), () => adminApi.endBrowser(m.person_id, b.session_id))} />)}
        </ListGroup>
        {m.devices.some((d) => !d.muted && phoneLacks(d).length) && <p className="ip-hint">{fillTemplate(C.howToFix, { fix: crewText().phone.fix })}</p>}
        {mine.length > 0 ? <InviteList open invites={mine} onNew={(i) => void invite({ person_id: i.person_id, replaces: i.invite_id })} />
          : <Button size="lg" block icon={<Icon id="qr" />} disabled={busy} onClick={() => void invite({ person_id: m.person_id, again: !!m.invite_open_until })}>{m.invite_open_until ? C.inviteAgain : C.invite}</Button>}
        {m.devices.length + browsers.length > 1 && <Button variant="danger" block disabled={busy} onClick={() => void end(fillTemplate(C.endAllAsk, { name: m.name }), () => adminApi.endPhones(m.person_id, null))}>{C.endAll}</Button>}
        {/* an admin cannot take their own mark: so there is always one */}
        <ListGroup label={C.admin}><ListRow title={C.adminSub} end={m.person_id === me.person_id ? <Icon id="check" /> : <OnOff ariaLabel={C.adminSub} value={m.admin} onChange={setAdmin} />} /></ListGroup>
      </div>
    </Sheet>
  )
}
