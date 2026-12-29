// The doors of the server: the station's files, the alarm sources, the push service, the mail service.
import { useState } from 'react'
import { Button } from '../components/Button'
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
  const read = async (body: Wire<'SyncIn'>) => { setBusy(true); await run(() => adminApi.sync(body)); setBusy(false) }
  const release = async (kind: FileKind, sha256: string) => { if (await confirmDialog({ message: P.forceAsk, confirmLabel: P.force, danger: true })) await read({ release: { kind, sha256 } }) }
  const files = FILES.flatMap((kind) => (door.files[kind] ? [{ kind, ...door.files[kind], match: door.roster[kind] }] : []))
  return (
    <ListGroup label={P.files} end={<Button disabled={busy} onClick={() => void read({})}>{P.readNow}</Button>}>
      <ListRow title={fillTemplate(P.filesRead, { when: ago(door.last_success, now) })} sub={problemText(door.index)} />
      {files.map(({ kind, state, count, unclear, match, sha256, ...problem }) => (
        <ListRow key={kind} data-file={kind} title={P.fileKind[kind]} end={<span className={cx(s.lamp, s[FILE_TONE[state]])}>{P.fileState[state]}</span>}
          sub={[problemText(problem), !problem.code && count !== null && count !== undefined && fillTemplate(C.entries, { n: count }), !!unclear && fillTemplate(C.unclear, { n: unclear }), match?.changed > 0 && fillTemplate(P.rosterChanged, { n: match.changed }), match?.unknown > 0 && fillTemplate(C.unknown, { n: match.unknown })].filter(Boolean).join(' · ')}>
          {state === 'held' && sha256 && <span className={s.acts}><Button disabled={busy} onClick={() => void release(kind, sha256)}>{P.force}</Button></span>}
        </ListRow>
      ))}
    </ListGroup>
  )
}
