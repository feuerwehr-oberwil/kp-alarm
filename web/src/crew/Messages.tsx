// «Mitteilungen»: what the station and its officers write, with the choices as buttons in the row. An officer
// also writes here and reads the answers.
import { useEffect, useRef, useState } from 'react'
import { Button } from '../components/Button'
import { Chip } from '../components/Chip'
import { DropField, DropRow } from '../components/DropField'
import { EmptyState } from '../components/EmptyState'
import { ListCard, ListRow } from '../components/ListRow'
import { OnOff } from '../components/Segmented'
import { ShellLoader } from '../components/ShellLoader'
import { crewText } from '../config/copy'
import { ApiError } from '../lib/api'
import { fillTemplate } from '../lib/format'
import { Icon } from '../lib/icons'
import { Sheet } from '../lib/overlays'
import { toast } from '../lib/ui'
import type { CrewMessage } from './types'
import { attempt, useCrew } from './context'
import { CrewPage } from './CrewPage'
import { keepMessage, keptMessage, messageSent, triedAs, tryOf, withoutTry, type MessageDraft } from './messageDraft'
import { NotLoaded } from './NotLoaded'
import { when } from './words'
import { useFetched } from './useFetched'
import s from './Crew.module.css'

/** Open = the whole text, and read from then on; without a text a tap only says «read». The choices stay in sight, open or not. */
export function MessageRow({ message, onChanged, onAnswers }: { message: CrewMessage; onChanged: () => Promise<void>; onAnswers?: () => void }) {
  const { api, state } = useCrew()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const C = crewText().messages
  const { now } = state
  const ended = !!message.answer_until && Date.parse(message.answer_until) < now

  const show = () => {
    setOpen(!open)
    if (!message.read) void api.read(message.id).then(onChanged, () => undefined)
  }
  const choose = async (choice: string) => {
    setBusy(true)
    await attempt(async () => { await api.choose(message.id, choice); await onChanged() })
    setBusy(false)
  }
  const until = message.answer_until && fillTemplate(ended ? C.ended : C.until, { when: when(message.answer_until, now) })
  return (
    <div className={s.message}>
      <ListRow lead={<span className={s.tile}><Icon id={message.choices.length ? 'checklist' : 'mail'} /></span>} title={message.title} aria-expanded={message.text ? open : undefined} onClick={message.text || !message.read ? show : undefined} chevron={!!message.text}
        sub={<><span className={s.byline}>{[message.author, when(message.created_at, now), until].filter(Boolean).join(' · ')}</span>{!open && message.text}</>}
        endInTitle end={message.read ? undefined : <span className={s.unread} />} />
      {open && message.text && <p className={s.text}>{message.text}</p>}
      {message.choices.length > 0 && (
        <div className={s.choices}>
          {message.choices.map((choice) => (
            <Chip key={choice} selected={message.my_choice === choice} disabled={busy || ended} onClick={() => void choose(choice)}>{choice}</Chip>
          ))}
        </div>
      )}
      {onAnswers && message.mine && message.choices.length > 0 && <Button className={s.answersDoor} onClick={onAnswers}>{C.answers}</Button>}
    </div>
  )
}

export function MessagesScreen({ onBack }: { onBack: () => void }) {
  const { api, state, store } = useCrew()
  const messages = useFetched(api.messages)
  const [writing, setWriting] = useState(false)
  const [answersOf, setAnswersOf] = useState<string | null>(null)
  const C = crewText().messages
  const list = messages.data ?? (messages.failed ? state.me?.messages : null)
  const changed = async () => { await Promise.all([messages.reload(), store.refresh()]) }
  return (
    <CrewPage title={C.title} onBack={onBack}>
      {state.me?.officer && <Button variant="primary" size="lg" block icon={<Icon id="pen" />} onClick={() => setWriting(true)}>{C.write}</Button>}
      {messages.failed && <NotLoaded some={!!list?.length} onAgain={messages.reload} />}
      {!list ? !messages.failed && <ShellLoader /> : list.length === 0 ? !messages.failed && <EmptyState icon="mail" title={C.none} sub={C.noneSub} />
        : <ListCard>{list.map((m) => <MessageRow key={m.id} message={m} onChanged={changed} onAnswers={() => setAnswersOf(m.id)} />)}</ListCard>}
      {writing && <WriteSheet onClose={() => setWriting(false)} onSent={changed} />}
      {answersOf && <AnswersSheet id={answersOf} onClose={() => setAnswersOf(null)} />}
    </CrewPage>
  )
}

export function WriteSheet({ onClose, onSent }: { onClose: () => void; onSent: () => Promise<void> }) {
  const { api } = useCrew()
  const groups = useFetched(api.messageGroups)
  const [draft, setDraft] = useState(keptMessage)
  const { title, text, question } = draft
  // A group can be gone since the words were kept. ⚠️ Words that may have arrived go again to the same groups: to others
  // they would be a second message.
  const to = triedAs(draft) ? draft.to : draft.to.filter((key) => groups.data?.some((g) => g.key === key) ?? true)
  const chosen = groups.data?.filter((g) => to.includes(g.key)).map((g) => g.name).join(', ') ?? ''
  const [open, setOpen] = useState(!draft.to.length)
  const change = (next: MessageDraft) => { setDraft(next); keepMessage(next) }
  const [busy, setBusy] = useState(false)
  /** the answer of a sheet that somebody closed does not close the next one */
  const closed = useRef(false)
  useEffect(() => { closed.current = false; return () => { closed.current = true } }, [])
  const C = crewText().messages
  const missing = !to.length ? C.needTo : !title.trim() ? C.needTitle : ''
  const send = async () => {
    setBusy(true)
    const { sent, id } = tryOf({ ...draft, to })
    change(sent)
    const ok = await attempt(async () => {
      const { recipients, left = [] } = await api.send({ operation_id: id, title: title.trim(), text: text.trim(), group_keys: [...to], choices: question ? C.choices : [] })
        .catch((e: unknown) => {
          // the station does not take this message, so it did not go out. Who may not write now says nothing about before
          if (e instanceof ApiError && [400, 409, 422].includes(e.status)) {
            setDraft(withoutTry(sent, id))
            keepMessage(withoutTry(keptMessage(), id))
          }
          throw e
        })
      toast([fillTemplate(C.sent, { n: recipients }), left.length > 0 && fillTemplate(C.left, { names: left.join(', ') })].filter(Boolean).join('. '), { tone: 'success' })
    })
    setBusy(false)
    if (!ok) return
    messageSent(id)
    if (!closed.current) onClose()
    await onSent()
  }
  return (
    <Sheet open onClose={onClose} title={C.write} fit
      footer={(
        <div className={s.sheetFoot}>
          {missing && <p className="ip-hint">{missing}</p>}
          <Button variant="primary" size="lg" block disabled={busy || !!missing} onClick={() => void send()}>{C.send}</Button>
        </div>
      )}>
      <fieldset disabled={busy} className={s.stack}>
        <DropField label={C.to} value={chosen} hint={groups.data || !to.length ? C.toHint : '…'} open={open} onOpen={setOpen}>
          {!groups.data && !groups.failed && <ShellLoader />}
          {groups.failed && <p className="form-warn" role="alert">{crewText().offline}</p>}
          {groups.data?.map((g) => (
            <DropRow key={g.key} on={to.includes(g.key)} end={g.people} onClick={() => change({ ...draft, to: to.includes(g.key) ? to.filter((k) => k !== g.key) : [...to, g.key] })}>{g.name}</DropRow>
          ))}
        </DropField>
        <label className="ip-field"><span>{C.subject}</span><input value={title} maxLength={200} onChange={(e) => change({ ...draft, title: e.target.value })} /></label>
        <label className="ip-field"><span>{C.text}</span><textarea className="ip-textarea" rows={4} value={text} maxLength={4000} onChange={(e) => change({ ...draft, text: e.target.value })} /></label>
        <div className={s.row}><span>{C.question}</span><OnOff ariaLabel={C.question} value={question} onChange={(yes) => change({ ...draft, question: yes })} /></div>
      </fieldset>
    </Sheet>
  )
}

function AnswersSheet({ id, onClose }: { id: string; onClose: () => void }) {
  const { api } = useCrew()
  const { data, failed } = useFetched(() => api.messageAnswers(id))
  const C = crewText().messages
  return (
    <Sheet open onClose={onClose} title={data?.title ?? C.answers} fit>
      {failed && <p className="form-warn" role="alert">{crewText().offline}</p>}
      {!data && !failed && <ShellLoader />}
      {data && (
        <div className={s.stack}>
          <p className={s.counts}>{data.choices.map((c) => `${c} ${data.people.filter((p) => p.choice === c).length}`).join(' · ')}</p>
          <ListCard>{data.people.map((p) => <ListRow key={p.person_id} title={p.name} sub={p.push && p.push in C.push && C.push[p.push as keyof typeof C.push]} end={p.choice ?? C.open} />)}</ListCard>
        </div>
      )}
    </Sheet>
  )
}
