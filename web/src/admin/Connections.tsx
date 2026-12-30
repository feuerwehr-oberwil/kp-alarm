// The doors of the server: the station's files, the alarm sources, the push service, the mail service.
import { Fragment, useState } from 'react'
import { Button } from '../components/Button'
import { Chip } from '../components/Chip'
import { ListGroup, ListRow } from '../components/ListRow'
import { cx } from '../lib/cx'
import { fillTemplate } from '../lib/format'
import { confirmDialog } from '../lib/ui'
import type { Wire } from '../lib/wire'
import { adminApi } from './api'
import { useAdmin } from './state'
import { adminText } from './text'
import { ago, FILES, problemText, sourceName, type FileKind } from './way'
import s from './Admin.module.css'

const FILE_TONE = { applied: 'ok', unchanged: 'ok', held: 'warn', refused: 'err', not_listed: 'faint' } as const

export function Connections() {
  const { data: { me, overview: { people, sources, last_push: push, mail }, at } } = useAdmin()
  const T = adminText(), C = T.connections
  return (
    <>
      <div className={s.head}><h1>{C.title}</h1></div>
      <div className={s.doors}>
        <Files door={people} now={at} />
        <ListGroup label={C.push}>
          <ListRow title={T.shell.modeText[me.mode]} sub={T.shell.modeWhere} />
          <ListRow title={C.lastPush} sub={push ? C.outcome[push.outcome] : undefined} end={ago(push?.at ?? null, at)} />
        </ListGroup>
        <ListGroup label={C.intake}>
          {sources.length ? sources.map((x) => <ListRow key={x.name} title={sourceName(x.name)} end={ago(x.last_at, at)} />) : <ListRow title={C.intakeNone} />}
        </ListGroup>
        <ListGroup label={C.mail}><ListRow title={mail ? C.mailOn : C.mailOff} /></ListGroup>
      </div>
    </>
  )
}

/** ⚠️ A file that would take away much waits here: only a person lets it in, and only the one they looked at. */
function Files({ door, now }: { door: Wire<'PeopleDoor'>; now: number }) {
  const { run } = useAdmin()
  const [busy, setBusy] = useState(false)
  const T = adminText(), C = T.connections, P = T.people
  if (!door.configured) return <ListGroup label={P.files}><ListRow title={C.filesOff} /></ListGroup>
  const read = async (...bodies: Partial<Wire<'SyncIn'>>[]) => { setBusy(true); await run(async () => { for (const body of bodies) await adminApi.sync(body) }); setBusy(false) }
  const release = async (kind: FileKind, sha256: string) => { if (await confirmDialog({ message: P.forceAsk, confirmLabel: P.force, danger: true })) await read({ release: { kind, sha256 } }) }
  const files = FILES.flatMap((kind) => (door.files[kind] ? [{ kind, ...door.files[kind], match: door.roster[kind] }] : []))
  return (
    <ListGroup label={P.files} end={<Button disabled={busy} onClick={() => void read({})}>{P.readNow}</Button>}>
      <ListRow title={fillTemplate(P.filesRead, { when: ago(door.last_success, now) })} sub={problemText(door.index)} />
      {files.map(({ kind, state, count, unclear, match, sha256, conflicts, pending, ...problem }) => (
        <Fragment key={kind}>
        <ListRow endInTitle data-file={kind} title={P.fileKind[kind]} end={<span className={cx(s.lamp, s[FILE_TONE[state]])}>{P.fileState[state]}</span>}
          sub={[problemText(problem), !problem.code && count !== null && count !== undefined && fillTemplate(C.entries, { n: count }), !!unclear && problem.code !== 'unclear' && fillTemplate(C.unclear, { n: unclear }), match?.changed > 0 && fillTemplate(P.rosterChanged, { n: match.changed }), match?.unknown > 0 && fillTemplate(C.unknown, { n: match.unknown })].filter(Boolean).join(' · ')}>
          {state === 'held' && sha256 && problem.code !== 'unclear' && <span className={s.acts}><Button disabled={busy} onClick={() => void release(kind, sha256)}>{P.force}</Button></span>}
        </ListRow>
          {sha256 && !!conflicts?.length && <Unclear key={sha256} conflicts={conflicts} pending={pending ?? []} busy={busy} onDecide={(said) => void read(...said.map((d) => ({ decision: { ...d, sha256 } })))} />}
        </Fragment>
      ))}
    </ListGroup>
  )
}

type Said = Omit<Wire<'Decision'>, 'sha256'>
const isSame = (a: Said | undefined, b: Said) => a?.what === b.what && (a.person_id ?? null) === (b.person_id ?? null)

/** Who the entries are that fit nobody for sure: one tap each, then the file goes in.
 *  ⚠️ The server takes the file with the decision that leaves nothing open, so a corrected one goes before the new ones. */
function Unclear({ conflicts, pending, busy, onDecide }: { conflicts: Wire<'Conflict'>[]; pending: Said[]; busy: boolean; onDecide: (said: Said[]) => void }) {
  const [said, setSaid] = useState<Record<string, Said>>({})
  const C = adminText().people.unclear
  const before = (id: string) => pending.find((p) => p.external_id === id)
  const now = (id: string) => said[id] ?? before(id)
  const inOrder = () => Object.values(said).sort((a, b) => Number(!before(a.external_id)) - Number(!before(b.external_id)))
  return (
    <div className={cx(s.stack, s.open)}>
      {conflicts.map(({ provider, external_id, name, active, reason, people }) => {
        const as = (what: Said['what'], person_id: string | null = null): Said => ({ provider, external_id, what, person_id })
        const choices = [
          ...people.map((p) => ({ is: as('same', p.person_id), label: fillTemplate(C.same, { name: p.name }) })),
          { is: as('new'), label: C.new },
          ...people.filter((p) => p.active).map((p) => ({ is: as('left', p.person_id), label: fillTemplate(C.left, { name: p.name }) })),
        ]
        return (
          <div key={external_id} role="group" aria-label={name} className={s.unclear}>
            <span><strong>{name}</strong>{!active && ` (${C.gone})`} – {C.why[reason]}</span>
            <span className={s.chips}>{choices.map(({ is, label }) => <Chip key={label + is.person_id} selected={isSame(now(external_id), is)} disabled={busy} onClick={() => setSaid({ ...said, [external_id]: is })}>{label}</Chip>)}</span>
          </div>
        )
      })}
      {Object.keys(said).length > 0 && <Button variant="primary" disabled={busy || conflicts.some((c) => !now(c.external_id))} onClick={() => onDecide(inOrder())}>{C.take}</Button>}
    </div>
  )
}
