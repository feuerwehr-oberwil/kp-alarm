// Everybody on the roster: whose phone rings, who still needs an invitation, what to do with a lost phone.
import { useDeferredValue, useRef, useState } from 'react'
import { Button } from '../components/Button'
import { EmptyState } from '../components/EmptyState'
import { ListGroup, ListRow } from '../components/ListRow'
import { SearchField } from '../components/SearchField'
import { OnOff, Segmented } from '../components/Segmented'
import { cx } from '../lib/cx'
import { fillTemplate, formatDate } from '../lib/format'
import { Icon } from '../lib/icons'
import { newId } from '../lib/ids'
import { Sheet } from '../lib/overlays'
import { finder } from '../lib/search'
import { confirmDialog } from '../lib/ui'
import type { Wire } from '../lib/wire'
import { adminApi } from './api'
import { InviteList } from './Invites'
import { phoneWord } from './ring'
import { useAdmin, type Member } from './state'
import { adminText } from './text'
import { ago, isReached } from './way'
import s from './Admin.module.css'

const TONE = { off: 'faint', muted: 'faint', ready: 'ok', withSound: 'warn', unchecked: 'warn', silent: 'err', invited: 'warn', noPhone: 'faint' } as const
const PLATFORM = { android: 'Android', ios: 'iPhone', web: 'Browser' } as const

type Target = Pick<Wire<'InviteIn'>, 'person_id' | 'all_without_phone' | 'replaces'>

/** ⚠️ One id per wish, kept until the server answered: the same tap again after a lost answer must not send a
 *  second mail. */
function useInvite() {
  const { run, addInvites } = useAdmin()
  const waiting = useRef<{ key: string; id: string } | null>(null)
  return (target: Target) => run(async () => {
    const key = JSON.stringify(target)
    if (waiting.current?.key !== key) waiting.current = { key, id: newId() }
    const made = await adminApi.invite({ all_without_phone: false, ...target, operation_id: waiting.current.id })
    waiting.current = null
    addInvites(made)
  })
}

export function People({ quiet, onQuiet }: { quiet: boolean; onQuiet: (quiet: boolean) => void }) {
  const { data: { people, groups, at }, run, invites } = useAdmin()
  const [typed, setTyped] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const [links, setLinks] = useState(false)
  const invite = useInvite()
  const C = adminText().people
  const fits = finder(useDeferredValue(typed))
  const shown = people.filter((m) => (!quiet || !isReached(m, at)) && fits(m.name))
  const without = people.filter((m) => !m.devices.length).length
  const groupName = (key: string) => groups.find((g) => g.key === key)?.name ?? key
  const inviteAll = async () => {
    if (await confirmDialog({ message: C.inviteAllAsk, confirmLabel: C.invite }) && await invite({ all_without_phone: true })) setLinks(true)
  }
  const person = people.find((m) => m.person_id === open)
  return (
    <>
      <div className={s.head}>
        <h1>{C.title}</h1>
        {invites.length > 0 && <Button icon={<Icon id="qr" />} onClick={() => setLinks(true)}>{fillTemplate(C.openLinks, { n: invites.length })}</Button>}
        {without > 0 && <Button icon={<Icon id="mail" />} onClick={() => void inviteAll()}>{fillTemplate(C.inviteAll, { n: without })}</Button>}
      </div>
      <p className={s.summary}>{fillTemplate(C.summary, { ready: people.filter((m) => isReached(m, at)).length, total: people.length })}</p>
      <div className={s.tools}>
        <SearchField value={typed} onChange={setTyped} placeholder={C.search} aria-label={C.search} />
        <Segmented ariaLabel={C.phones} value={quiet} onChange={onQuiet} options={[{ value: false, label: C.all }, { value: true, label: C.quiet }]} />
      </div>
      {!shown.length && <EmptyState title={C.none} />}
      {shown.length > 0 && (
        <ul className={cx(s.card, s.people)}>
          {shown.map((m) => (
            <li key={m.person_id}>
              <button type="button" onClick={() => setOpen(m.person_id)}>
                <span><strong>{m.name}</strong><small>{m.groups.map(groupName).join(' · ')}</small></span>
                <PhoneState member={m} now={at} />
                <small className={s.wide}>{m.last_contact_at && fillTemplate(C.contact, { when: ago(m.last_contact_at, at) })}</small>
              </button>
              <OnOff ariaLabel={fillTemplate(C.ringsFor, { name: m.name })} value={m.rings} onChange={(rings) => void run(() => adminApi.change(m.person_id, { rings }))} />
            </li>
          ))}
        </ul>
      )}
      {person && <PersonSheet member={person} onInvite={invite} onClose={() => setOpen(null)} />}
      <Sheet open={links} title={C.invites} onClose={() => setLinks(false)}>
        <InviteList invites={invites} onNew={(i) => void invite({ person_id: i.person_id, replaces: i.invite_id })} />
      </Sheet>
    </>
  )
}

function PhoneState({ member, now }: { member: Member; now: number }) {
  const word = phoneWord(member, now)
  const until = member.invite_open_until
  return <span className={cx(s.lamp, s[TONE[word]])} data-phone={word}>{fillTemplate(adminText().people[word], { date: until ? formatDate(new Date(until), { day: '2-digit', month: '2-digit' }) : '' })}</span>
}

function PersonSheet({ member: m, onInvite, onClose }: { member: Member; onInvite: ReturnType<typeof useInvite>; onClose: () => void }) {
  const { data: { me, at }, run, invites } = useAdmin()
  const [busy, setBusy] = useState(false)
  const C = adminText().people
  const mine = invites.filter((i) => i.person_id === m.person_id)
  const invite = async (target: Target) => { setBusy(true); await onInvite(target); setBusy(false) }
  const end = async (device: string | null) => {
    if (await confirmDialog({ message: fillTemplate(device ? C.endOneAsk : C.endAllAsk, { name: m.name }), confirmLabel: C.end, danger: true })) await run(() => adminApi.endPhones(m.person_id, device))
  }
  const setAdmin = async (admin: boolean) => {
    if (!admin || await confirmDialog({ message: fillTemplate(C.adminAsk, { name: m.name }), confirmLabel: C.grant })) await run(() => adminApi.change(m.person_id, { admin }))
  }
  return (
    <Sheet open fit title={m.name} onClose={onClose}>
      <div className={s.stack}>
        <PhoneState member={m} now={at} />
        <ListGroup label={C.phones}>
          <ListRow lead={<Icon id="bell" />} title={C.rings} end={<OnOff ariaLabel={C.rings} value={m.rings} onChange={(rings) => void run(() => adminApi.change(m.person_id, { rings }))} />} />
          {m.devices.map((d) => <ListRow key={d.id} lead={<Icon id="device" />} title={PLATFORM[d.platform]} sub={fillTemplate(C.contact, { when: ago(d.last_seen_at, at) })} end={<span className={s.bad}>{C.end}</span>} chevron={false}
            aria-label={fillTemplate(C.endOne, { phone: PLATFORM[d.platform] })} onClick={() => void end(d.id)} />)}
          {!m.devices.length && <ListRow title={C.noPhone} sub={m.has_email ? undefined : C.noEmail} />}
        </ListGroup>
        {mine.length > 0 ? <InviteList open invites={mine} onNew={(i) => void invite({ person_id: i.person_id, replaces: i.invite_id })} />
          : <Button size="lg" block icon={<Icon id="qr" />} disabled={busy} onClick={() => void invite({ person_id: m.person_id })}>{C.invite}</Button>}
        {m.devices.length > 1 && <Button variant="danger" block onClick={() => void end(null)}>{C.endAll}</Button>}
        {/* an admin cannot take their own mark: so there is always one */}
        <ListGroup label={C.admin}><ListRow title={C.adminSub} end={m.person_id === me.person_id ? <Icon id="check" /> : <OnOff ariaLabel={C.adminSub} value={m.admin} onChange={(on) => void setAdmin(on)} />} /></ListGroup>
      </div>
    </Sheet>
  )
}
