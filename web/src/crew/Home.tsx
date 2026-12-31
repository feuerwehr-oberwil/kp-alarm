// «Meine Seite»: the town with the member's status on top, then what needs them (an alarm without an answer, a
// phone that does not ring), the answered alarms, the next Termine, the Mitteilungen, what only officers do, and
// the ways to the past alarms and the settings. All of it stands from the kept state at once; the line at the foot says how old it is.
import { useRef, useState, type ReactNode } from 'react'
import { ActionButton } from '../components/ActionButton'
import { Button, IconButton } from '../components/Button'
import { later, Safely } from '../components/Later'
import { ListCard, ListGroup, ListRow } from '../components/ListRow'
import { Segmented } from '../components/Segmented'
import { EmptyState } from '../components/EmptyState'
import { crewText } from '../config/copy'
import { cx } from '../lib/cx'
import { fillTemplate } from '../lib/format'
import { Icon, type IconId } from '../lib/icons'
import { station } from '../lib/station'
import { onIphone } from '../lib/native/crewPhone'
import { toast } from '../lib/ui'
import { AwaySheet } from './AwaySheet'
import { answered, isOpen, type CrewAlarm } from './alarms'
import { answerLook, pastAnswer } from './answerLook'
import { comeBack, isAutomatic } from './availability'
import type { Page } from './CrewApp'
import { CrewPage } from './CrewPage'
import { attempt, useCrew, type Crew } from './context'
import { EventRow } from './Events'
import { MessageRow, WriteSheet } from './Messages'
import { silence, withEnd } from './mute'
import { readArea, watched } from './myArea'
import { phoneReady, type PhoneReady } from './phoneReady'
import { spanWords, statusLine, when } from './words'
import { useFetched } from './useFetched'
import { usePlace } from './usePlace'
import s from './Crew.module.css'

const TownMap = later(() => import('./CrewMaps').then((m) => m.TownMap))

/** Planned absences that start within so long stand under the status. */
const SOON_MS = 14 * 86_400_000

export function Home({ onOpen, onAlarm, onPhone, onOrder }: { onOpen: (page: Page) => void; onAlarm: (id: string) => void; onPhone: () => void; onOrder: () => void }) {
  const crew = useCrew()
  const { state, api, phone, store } = crew
  const { me, alarms, now } = state
  const area = useFetched(() => readArea(api, me?.home_area_version ?? null))
  const [away, setAway] = useState(false)
  const [saying, setSaying] = useState(false)
  const [writing, setWriting] = useState(false)
  const free = useRef<HTMLDivElement>(null)
  const place = usePlace()
  const C = crewText()
  if (!me) return null
  const { status } = me
  const shape = area.data && watched(area.data)
  const ready = phoneReady(state, !!phone, onIphone())
  const einsatz = me.einsatz_url
  const waiting = alarms.filter((a) => isOpen(a, now) && a.mine && !a.answer)
  const done = answered(alarms, now)
  const unsent = done.single.filter((a) => a.unsent), sent = done.single.filter((a) => !a.unsent)
  const soon = status.absences.find((a) => Date.parse(a.from) > now && Date.parse(a.from) < now + SOON_MS)
  const old = !!phone && isOld(state.phone?.build)
  // without a shape there is no map, so the words need no more room than they have
  const bare = area.data ? !shape : !me.home_area_version
  /** ⚠️ «Abwesend» asks until when, and an absence that was planned is not ended by one touch: both open the sheet. */
  const say = async (available: boolean) => {
    if (!available || status.source === 'absence') return setAway(true)
    if (status.available) return
    setSaying(true)
    await attempt(() => store.changeStatus(() => comeBack(api, status, state.phone?.checks.location ? state.phone.area : undefined)))
    setSaying(false)
  }
  // while away it says what still rings. ⚠️ only where this phone does ring
  const line = [statusLine(status, !!area.data?.own, now), !status.available && RINGING.includes(ready.is) && C.away.still].filter(Boolean).join('. ')
  const word = <><Icon id={RINGING.includes(ready.is) ? 'bell' : 'bell-off'} />{pillWord(ready)}</>

  return (
    <main ref={place} className={s.home}>
      <header className={s.homeHead}>
        <img src={station().logo_url ?? '/icons/icon-192.png'} alt="" width="40" height="40" />
        {phone
          ? <button type="button" className={cx(s.pill, PILL[ready.is])} onClick={onPhone}>{word}</button>
          : <span className={cx(s.pill, PILL[ready.is])}>{word}</span>}
      </header>
      <section className={cx(s.town, bare && s.townBare, !status.available && s.townAway)} aria-label={C.status[status.available ? 'available' : 'away']}>
        {shape && <Safely failed={null}><TownMap area={shape} available={status.available} free={free} /></Safely>}
        {!bare && <div ref={free} className={s.townFree} />}
        <div className={s.townFoot}><div className={s.you}>
          <h1>{me.person.first_name ? fillTemplate(C.hello, { name: me.person.first_name }) : C.helloOnly}</h1>
          {line && <p>{line}</p>}
          <Segmented ariaLabel={C.status.choice} value={status.available} onChange={(available) => void say(available)} options={[true, false].map((is) => ({
            value: is, disabled: saying, label: <>{is === status.available && <Icon id="check" />}{is ? C.status.available : C.status.away}</>,
          }))} />
          {soon && <Ahead absence={soon} now={now} onOpen={() => setAway(true)} />}
        </div></div>
      </section>
      <div className={s.cards}>
        {waiting.map((a) => <AlarmCard key={a.id} alarm={a} onOpen={() => onAlarm(a.id)} />)}
        {unsent.length > 0 && <div className={s.answered}>{unsent.map((a) => <AlarmCard key={a.id} alarm={a} onOpen={() => onAlarm(a.id)} />)}</div>}
        {state.unknown && <NoteCard tone="warn" icon="warn" title={C.door.againTitle} text={C.door.againText} action={<Button variant="primary" onClick={() => onOpen('door')}>{C.door.signIn}</Button>} />}
        {ready.is !== 'rings' && ready.is !== 'untested' && !(state.unknown && ready.is === 'unchecked')
          && <PhoneCard ready={ready} onFix={() => onOpen('setup')} onUnmute={() => silence(crew, null)} onAgain={() => attempt(async () => { await phone?.register(); await store.refresh() })} />}
        {old && <UpdateCard />}
        {sent.length > 0 && <div className={s.answered}>{sent.map((a) => <AlarmCard key={a.id} alarm={a} onOpen={() => onAlarm(a.id)} />)}</div>}
        {done.joined.length > 0 && <JoinedCard alarms={done.joined} more={waiting.length + done.single.length > 0} onOpen={() => onOpen('alarms')} />}
        <ListGroup label={C.events.next}>
          {me.next_events.length === 0 && <ListRow lead={<Icon id="clock" />} title={C.events.none} sub={C.events.noneSub} />}
          {me.next_events.slice(0, 3).map((e) => <EventRow key={e.uid} event={e} />)}
          {/* also without a Termin: a calendar address is switched off there */}
          {(me.next_events.length > 0 || me.has_calendar) && <ListRow title={C.events.all} onClick={() => onOpen('events')} />}
        </ListGroup>
        <ListGroup label={C.messages.title} count={me.messages.filter((m) => !m.read).length || undefined}>
          {me.messages.length === 0 && <ListRow lead={<Icon id="mail" />} title={C.messages.none} sub={C.messages.noneSub} />}
          {me.messages.slice(0, 3).map((m) => <MessageRow key={m.id} message={m} onChanged={store.refresh} />)}
          {me.messages.length > 0 && <ListRow title={C.messages.all} onClick={() => onOpen('messages')} />}
        </ListGroup>
        {me.officer && (
          <ListGroup label={C.alarm.officers}>
            <ListRow lead={<Icon id="bell" />} title={C.alarm.order} onClick={onOrder} />
            <ListRow lead={<Icon id="mail" />} title={C.messages.write} onClick={() => setWriting(true)} />
            <ListRow lead={<Icon id="people" />} title={C.people.title} onClick={() => onOpen('people')} />
            {einsatz && <ListRow lead={<Icon id="map" />} title={C.einsatz} onClick={() => openEinsatz(phone, einsatz)} />}
          </ListGroup>
        )}
        <ListCard>
          <ListRow lead={<Icon id="clock" />} title={C.alarm.past} onClick={() => onOpen('past')} />
          <ListRow lead={<Icon id="gear" />} title={C.settings.title} onClick={() => onOpen('settings')} />
        </ListCard>
        <p className={s.age} role="status">
          {!state.reached && !state.unknown && <Icon id="cloud-off" />}
          {fillTemplate(state.reached || state.unknown ? C.age.now : C.age.offline, { when: when(new Date(state.at).toISOString(), now) })}
          <ActionButton variant="quiet" run={store.refresh}>{C.age.refresh}</ActionButton>
        </p>
      </div>
      {away && <AwaySheet status={status} automatic={isAutomatic(status)} onClose={() => setAway(false)} />}
      {writing && <WriteSheet onClose={() => setWriting(false)} onSent={store.refresh} />}
    </main>
  )
}

/** The app for the Einsatz on this phone, else its page. Nothing goes along. */
function openEinsatz(phone: Crew['phone'], url: string) {
  const page = () => window.open(url, '_blank', 'noopener')
  if (phone) phone.openEinsatz({ url }).catch(page)
  else page()
}

const RINGING: PhoneReady['is'][] = ['rings', 'untested', 'withSound']
const PILL: Partial<Record<PhoneReady['is'], string>> = { rings: s.pillOk, untested: s.pillWarn, withSound: s.pillWarn, unchecked: s.pillWarn, silent: s.pillBad, muted: s.pillBad }

function pillWord(ready: PhoneReady): string {
  const C = crewText().phone
  return ready.is === 'rings' ? C.rings : ready.is === 'untested' ? C.untested : ready.is === 'notListed' ? C.notListed : ready.is === 'withSound' ? C.withSound : ready.is === 'unchecked' ? C.unchecked : C.silent
}

/** The station serves no builds below its `min_app` any more. */
function isOld(build: number | undefined): boolean {
  const min = station().min_app
  return !!min && (build ?? 0) < min[onIphone() ? 'ios' : 'android']
}

/** An absence that begins soon, so that nobody plans it twice or forgets it. */
function Ahead({ absence, now, onOpen }: { absence: { from: string; to: string }; now: number; onOpen: () => void }) {
  const C = crewText().status
  const span = spanWords(absence, now)
  return <button type="button" className={s.ahead} onClick={onOpen}><Icon id="clock" /><span>{fillTemplate(span.from === span.to ? C.aheadDay : C.ahead, span)}</span><Icon id="chevron" /></button>
}

/** A running alarm. Red means «you must answer», and nothing else. */
function AlarmCard({ alarm, onOpen }: { alarm: CrewAlarm; onOpen: () => void }) {
  const C = crewText().alarm
  const { store } = useCrew()
  const look = alarm.answer ? answerLook(alarm) : { icon: 'bell' as const, text: !alarm.mine ? C.ordered : alarm.test ? C.test : C.unanswered }
  const card = (
    <button type="button" className={cx(s.call, !alarm.answer ? alarm.mine && !alarm.test && s.callLive : alarm.unsent ? s.callUnsent : alarm.answer === 'coming' && s.callComing)} onClick={onOpen}>
      <Icon id={look.icon} />
      <span><small>{look.text}</small><strong className={s.twoLines}>{alarm.title}</strong><span className={s.twoLines}>{alarm.address}</span></span>
      {!alarm.canPutAway && <Icon id="chevron" />}
    </button>
  )
  if (!alarm.canPutAway) return card
  const putAway = () => {
    store.putAway(alarm, true)
    toast(C.isAway, { action: { label: C.undo, run: () => store.putAway(alarm, false) } })
  }
  return <div className={s.callAway}>{card}<IconButton label={fillTemplate(C.putAway, { title: alarm.title })} title="" onClick={putAway}><Icon id="close" /></IconButton></div>
}

function JoinedCard({ alarms, more, onOpen }: { alarms: readonly CrewAlarm[]; more: boolean; onOpen: () => void }) {
  const C = crewText().alarm
  const n = alarms.filter((a) => a.answer === 'coming').length
  return <ListCard><ListRow lead={<Icon id="bell" />} title={fillTemplate(more ? C.more : C.running, { n: alarms.length })} sub={n ? fillTemplate(C.comesTo, { n }) : C.comesToNone} onClick={onOpen} /></ListCard>
}

/** The answered alarms behind the joined card. */
export function AlarmsScreen({ onBack, onAlarm }: { onBack: () => void; onAlarm: (id: string) => void }) {
  const { state } = useCrew()
  const { single, joined } = answered(state.alarms, state.now)
  // two that are left of three stay here, while «Meine Seite» shows each of them by now
  const running = joined.length ? joined : single.filter((a) => !a.unsent)
  const C = crewText().alarm
  return (
    <CrewPage title={fillTemplate(C.running, { n: running.length })} onBack={onBack}>
      <div className={s.answered}>{running.map((a) => <AlarmCard key={a.id} alarm={a} onOpen={() => onAlarm(a.id)} />)}</div>
    </CrewPage>
  )
}

/** «Vergangene Alarme»: all that the station and this phone still have in their lists, but for the running ones on
 *  «Meine Seite». */
export function PastScreen({ onBack, onAlarm }: { onBack: () => void; onAlarm: (id: string) => void }) {
  const { state: { alarms, now, reached, unknown, at } } = useCrew()
  const past = alarms.filter((a) => a.away || !isOpen(a, now))
  const C = crewText().alarm
  const said = (a: CrewAlarm) => (a.test ? '' : !a.mine ? C.ordered : pastAnswer(a) ?? C.noAnswer)
  return (
    <CrewPage title={C.past} onBack={onBack}>
      {!reached && <p className={s.age} role="status"><Icon id="cloud-off" />{fillTemplate(unknown ? crewText().age.now : crewText().age.offline, { when: when(new Date(at).toISOString(), now) })}</p>}
      {past.length === 0 ? <EmptyState icon="bell" title={C.none} /> : (
        <ListCard className={s.pastList}>
          {past.map((a) => (
            <ListRow key={a.id} lead={<Icon id="bell" />} title={a.test ? crewText().test.title : a.title} sub={[said(a), when(a.at, now), !a.test && a.address].filter(Boolean).join(' · ')} onClick={() => onAlarm(a.id)} />
          ))}
        </ListCard>
      )}
    </CrewPage>
  )
}

/** Something that the member has to know or do; its button goes under the words where they would get narrow. */
function NoteCard({ tone, icon, title, text, action }: { tone?: 'warn' | 'bad'; icon: IconId; title: string; text: string; action?: ReactNode }) {
  return (
    <div className={cx(s.noteCard, tone === 'warn' ? s.noteWarn : tone === 'bad' && s.noteBad)} role="status">
      <Icon id={icon} />
      <span><strong>{title}</strong>{text}</span>
      {action}
    </div>
  )
}

/** ⚠️ Under everything that has to do with an alarm: an old app still rings. */
function UpdateCard() {
  const C = crewText().phone
  const { play_store_url: play, app_store_url: apple } = station()
  const store = onIphone() ? apple : play
  return <NoteCard tone="warn" icon="device" title={C.updateTitle} text={C.updateText} action={store && <a className="ip-btn primary" href={store} target="_blank" rel="noopener">{C.update}</a>} />
}

function PhoneCard({ ready, onFix, onUnmute, onAgain }: { ready: Exclude<PhoneReady, { is: 'rings' | 'untested' }>; onFix: () => void; onUnmute: () => Promise<boolean>; onAgain: () => Promise<boolean> }) {
  const C = crewText().phone
  const { now } = useCrew().state
  switch (ready.is) {
    case 'browser': return <NoteCard icon="bell-off" title={C.browserTitle} text={C.browserText} />
    case 'notListed': return <NoteCard icon="bell-off" title={C.notListedTitle} text={C.notListedText} />
    case 'withSound': return <NoteCard tone="warn" icon="bell" title={C.withSoundTitle} text={C.withSoundText} />
    case 'unchecked': return <NoteCard tone="warn" icon="bell-off" title={C.uncheckedTitle} text={C.uncheckedText} action={<ActionButton run={onAgain}>{C.checkAgain}</ActionButton>} />
    case 'muted': return <NoteCard tone="bad" icon="bell-off" title={C.silentTitle} text={withEnd(C.mutedText, ready.phone, now)} action={<ActionButton variant="primary" run={onUnmute}>{C.unmute}</ActionButton>} />
    case 'silent': return (
      <NoteCard tone="bad" icon="bell-off" title={C.silentTitle} text={fillTemplate(C.silentText, { what: ready.checks.map((c) => C.checks[c]).join(', ') || C.registering })}
        action={<ActionButton variant="primary" run={ready.checks.length ? onFix : onAgain}>{C.fix}</ActionButton>} />
    )
  }
}
