// The member's part on their own phone: an alarm that waits for an answer first, whatever was open, otherwise
// «Meine Seite» and what hangs on it. One screen at a time; the state is ./store.
import { useLayoutEffect, useState, useSyncExternalStore } from 'react'
import { Button } from '../components/Button'
import { later, Safely } from '../components/Later'
import { Splash } from '../components/Splash'
import { crewPhone, onIphone } from '../lib/native/crewPhone'
import { setAlarmAsks } from '../lib/alarmFirst'
import { endSlide, slide } from '../lib/slide'
import { station } from '../lib/station'
import { IconSprite } from '../lib/icons'
import { Covered, Sheet } from '../lib/overlays'
import { clearOverlays, confirmDialog, Overlays } from '../lib/ui'
import { useTheme } from '../lib/theme'
import { useResumingPoll } from '../lib/useResumingPoll'
import { useScreenBack } from '../lib/useScreenBack'
import { AlarmScreen } from './AlarmScreen'
import { asking, isOpen } from './alarms'
import { crewText, words } from '../config/copy'
import { crewApi } from './api'
import { CrewContext, useCrew, type Crew } from './context'
import { Door } from './Door'
import { EventsScreen } from './Events'
import { AlarmsScreen, Home, PastScreen } from './Home'
import { MessagesScreen } from './Messages'
import { PeopleScreen } from './People'
import { PhoneSheet } from './PhoneSheet'
import { SettingsScreen } from './Settings'
import { Setup } from './Setup'
import { incomingInvite, onInvite, setInvite } from './start'
import { createCrewStore } from './store'

const AreaEditor = later(() => import('./AreaEditor').then((m) => m.default))
const OrderAlarm = later(() => import('./OrderAlarm').then((m) => m.default))

export type Page = 'home' | 'setup' | 'settings' | 'area' | 'events' | 'messages' | 'people' | 'alarms' | 'past' | 'door'

function create(): Crew {
  const phone = crewPhone()
  return { phone, api: crewApi, store: createCrewStore(crewApi, phone) }
}

export default function CrewApp() {
  const [crew] = useState(create)
  useTheme(station().center)
  return (
    <CrewContext value={crew}>
      <IconSprite />
      <Safely><Screens /></Safely>
      <Overlays />
    </CrewContext>
  )
}

/** The form for an alarm by hand did not load: the officer has to know that nothing goes out from here. */
const OrderMissing = ({ onClose }: { onClose: () => void }) => (
  <Sheet open fit onClose={onClose} title={crewText().alarm.order} footer={<Button size="lg" block onClick={() => location.reload()}>{words().slow.reload}</Button>}>
    <p className="form-warn" role="alert">{crewText().ring.offline}</p>
  </Sheet>
)

/** How often the page asks: closely while an alarm runs, else for the case that no push came. */
const POLL = { alarm: 10_000, quiet: 60_000 }

function Screens() {
  const { state, store, phone } = useCrew()
  const [page, setPage] = useState<Page>('home')
  /** of a personal link: only an unanswered alarm comes before it */
  const invite = useSyncExternalStore(onInvite, incomingInvite)
  /** the alarm somebody looks at, and the ones they put aside without an answer */
  const [looking, setLooking] = useState<string | null>(null)
  const [aside, setAside] = useState<readonly string[]>([])
  /** something is drawn in the area editor and not saved */
  const [drawn, setDrawn] = useState(false)
  const [heard, setHeard] = useState(0)
  /** the sheet of this phone: it waits under an alarm, and shows the test alarm that it started */
  const [phoneOpen, setPhoneOpen] = useState(false)
  /** the form for an alarm by hand, then how it went */
  const [ordering, setOrdering] = useState(false)
  const { alarms, now, called } = state

  const waiting = asking(alarms, now)
  const looked = alarms.find((a) => a.id === looking)
  // The phone says that an alarm came or was tapped, or a message (id null). An alarm that still waits for its
  // answer keeps the screen: another one stands above it as «Weiterer Alarm», the messages wait under it.
  if (called && called.n !== heard) {
    setHeard(called.n)
    if (called.page) setPage(called.page)
    if (!looked || !waiting.includes(looked)) setLooking(called.id)
  }
  // who is no officer any more sees nothing of others, also where it stands open
  const officer = !!state.me?.officer
  if (!officer && page === 'people') setPage('home')
  if (!officer && ordering) setOrdering(false)
  useLayoutEffect(() => { if (!officer) clearOverlays() }, [officer])
  const urgent = waiting.filter((a) => !aside.includes(a.id))
  const alarm = looked ?? urgent.at(0)
  if (alarm && !looked && (called?.n ?? 0) === heard) setLooking(alarm.id)

  useResumingPoll(state.ready && (!state.out || state.ending), store.refresh, { pollMs: alarms.some((a) => isOpen(a, now)) ? POLL.alarm : POLL.quiet, resumeGapMs: 1_000 })
  // ⚠️ nothing may lie over an alarm that waits for an answer
  // also over one that was put aside and is open again
  const asks = waiting.filter((a) => a === alarm || urgent.includes(a)).map((a) => a.id).join()
  useLayoutEffect(() => {
    setAlarmAsks(!!asks)
    // what the iPhone shows over the page. Android shows such things as another app
    if (onIphone()) void phone?.alarmAsks({ asks: !!asks }).catch(() => undefined)
    if (asks) { clearOverlays(); endSlide() }
  }, [asks, phone])
  // a notice that was tapped meanwhile has opened another page: that one stays
  const go = (next: Page) => slide(next === 'home' || page === 'area' ? 'back' : 'on', () => setPage((now) => (now === page ? next : now)))
  const closeArea = () => { setDrawn(false); go('settings') }
  // ⚠️ only a touch proves that somebody sees the alarm: its ring ends with it, and no repeat rings any more. An alarm
  // that comes to an open page lies there perhaps without anybody
  const seen = (alarmId: string) => void phone?.opened({ alarmId }).catch(() => undefined)
  const look = (id: string) => {
    // an alarm that came since the tap keeps the screen
    const show = () => setLooking((now) => (now === looking ? id : now))
    // ⚠️ the answer can be given at once
    if (waiting.some((a) => a.id === id)) show()
    else slide('on', show)
    seen(id)
  }
  const leave = async () => {
    if (alarm) {
      const show = () => { setAside((old) => [...old, alarm.id]); setLooking((now) => (now === alarm.id ? null : now)) }
      return waiting.includes(alarm) ? show() : slide('back', show)
    }
    if (page !== 'area') return go('home')
    const C = crewText().area
    if (drawn && !await confirmDialog({ message: C.leaveAsk, confirmLabel: C.leave, danger: true })) return
    closeArea()
  }
  const atDoor = !!invite || !state.me || page === 'door'
  const under = atDoor ? 'door' : page
  const before = alarm ? under : page !== 'area' ? 'home' : drawn ? null : 'settings'
  useScreenBack(alarm?.id ?? under, before, alarm || page !== 'home' ? () => void leave() : undefined)

  if (!state.ready) return <Splash />
  if (alarm ? invite && !waiting.includes(alarm) : atDoor) return <Door invite={invite} onAlarm={waiting.length ? () => look(waiting[0].id) : undefined} onInvite={setInvite} onIn={() => setPage(phone ? 'setup' : 'home')} onBack={state.me ? () => { setInvite(''); setPage('home') } : undefined} />
  const Screen = page === 'home' || page === 'settings' || page === 'area' || page === 'setup' || page === 'alarms' || page === 'past' || page === 'door' || !state.me ? null
    : { events: EventsScreen, messages: MessagesScreen, people: PeopleScreen }[page]
  return (
    <>
      {alarm && (
        <AlarmScreen key={alarm.id} alarm={alarm} other={waiting.find((a) => a.id !== alarm.id)} onOther={look} onSeen={() => seen(alarm.id)} onBack={() => void leave()}
          // the answered alarm stays on the screen; a heard test has nothing more to say
          onAnswer={(answer) => { if (alarm.test) void leave(); else setLooking(alarm.id); return store.answer(alarm.id, answer, { rev: alarm.latest, test: alarm.test }) }} />
      )}
      {/* what somebody was doing waits under the alarm – the test alarm of the set-up comes this way */}
      <Covered value={!!alarm}><div hidden={!!alarm}>
        {page === 'setup' && <Setup onDone={() => go('home')} />}
        {ordering && page === 'home' && <Safely failed={<OrderMissing onClose={() => setOrdering(false)} />}><OrderAlarm onSee={(id) => { setOrdering(false); look(id) }} onClose={() => setOrdering(false)} /></Safely>}
        {page === 'area' && state.me && <Safely loading={<Splash />}><AreaEditor onBack={() => void leave()} onSaved={closeArea} onDrawn={setDrawn} /></Safely>}
        {page === 'settings' && state.me && <SettingsScreen onBack={() => go('home')} onArea={() => go('area')} />}
        {page === 'alarms' && <AlarmsScreen onBack={() => go('home')} onAlarm={look} />}
        {page === 'past' && <PastScreen onBack={() => go('home')} onAlarm={look} />}
        {Screen && <Screen onBack={() => go('home')} />}
      </div></Covered>
      {page === 'home' && !alarm && <Home onOpen={go} onAlarm={look} onPhone={() => setPhoneOpen(true)} onOrder={() => setOrdering(true)} />}
      {phoneOpen && <PhoneSheet open={page === 'home' && !alarm} onClose={() => setPhoneOpen(false)} />}
    </>
  )
}
