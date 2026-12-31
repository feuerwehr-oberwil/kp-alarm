// The member's own settings: whether this phone rings, its tone, the automatic status, the calendar.
import { useState } from 'react'
import { ActionButton } from '../components/ActionButton'
import { Button } from '../components/Button'
import { later, Safely } from '../components/Later'
import { ListCard, ListGroup, ListRow } from '../components/ListRow'
import { OnOff } from '../components/Segmented'
import { ShellLoader } from '../components/ShellLoader'
import { crewText } from '../config/copy'
import { cx } from '../lib/cx'
import { ApiError } from '../lib/api'
import { fillTemplate, formatDate } from '../lib/format'
import { Icon } from '../lib/icons'
import type { CrewPhonePlugin, CrewPhoneState } from '../lib/native/crewPhone'
import { Sheet } from '../lib/overlays'
import { confirmDialog, toast } from '../lib/ui'
import { AppRows } from '../native/AppRows'
import { CheckRows } from './CheckRows'
import { attempt, useCrew } from './context'
import { CrewPage } from './CrewPage'
import { byMail, LinkByMail } from './LinkByMail'
import { readArea } from './myArea'
import { silence, withEnd } from './mute'
import { MuteSheet } from './MuteSheet'
import { TestAlarm } from './TestAlarm'
import { useFetched } from './useFetched'
import s from './Crew.module.css'

const PrivacyText = later(() => import('../privacy/PrivacyText').then((m) => m.default))

export function SettingsScreen({ onBack, onArea }: { onBack: () => void; onArea: () => void }) {
  const crew = useCrew()
  const { state, store, phone } = crew
  const C = crewText().settings
  const signOut = async () => {
    if (await confirmDialog({ title: C.signOutTitle, message: C.signOutAsk, confirmLabel: C.signOut, danger: true })) await attempt(store.signOut)
  }
  return (
    <CrewPage title={C.title} onBack={onBack}>
      {state.me && <ListCard><ListRow lead={<Icon id="people" />} title={state.me.person.name} sub={C.signedIn} /></ListCard>}
      {phone && state.phone && (
        <>
          <PhoneChecks phone={state.phone} />
          {/* a phone that is switched off gets no test alarm either */}
          {!state.phone.muted && <ListGroup label={crewText().test.title}><div className={s.pad}><TestAlarm phone={state.phone} /></div></ListGroup>}
          <Sounds phone={phone} chosen={state.phone.sound} />
          <AreaSetting onEdit={onArea} />
        </>
      )}
      <Phones />
      <Calendar />
      <Privacy />
      <AppRows />
      <ActionButton variant="danger" size="lg" block run={signOut}>{C.signOut}</ActionButton>
    </CrewPage>
  )
}

function Privacy() {
  const [open, setOpen] = useState(false)
  const C = crewText().settings
  return (
    <ListCard>
      <ListRow lead={<Icon id="shield" />} title={C.privacy} sub={C.privacySub} onClick={() => setOpen(true)} />
      <Sheet open={open} title={C.privacy} onClose={() => setOpen(false)}><Safely><PrivacyText /></Safely></Sheet>
    </ListCard>
  )
}

function PhoneChecks({ phone }: { phone: CrewPhoneState }) {
  const crew = useCrew()
  const [asks, setAsks] = useState(false)
  const C = crewText().settings
  return (
    <ListGroup label={C.phone}>
      <ListRow lead={<Icon id={phone.muted ? 'bell-off' : 'bell'} />} title={C.ring} sub={phone.muted ? withEnd(C.ringIsOff, phone, crew.state.now) : undefined}
        end={<OnOff ariaLabel={C.ring} value={!phone.muted} onChange={(on) => (on ? silence(crew, null) : setAsks(true))} />} />
      {asks && <MuteSheet onClose={() => setAsks(false)} />}
      <CheckRows phone={phone} />
    </ListGroup>
  )
}

const PLATFORM = { android: 'Android', ios: 'iPhone', web: 'Browser' }

/** Every phone of the member, a lost one can be signed out here. This one has «Abmelden» at the foot of the page. */
function Phones() {
  const { api, state, store } = useCrew()
  const [mailing, setMailing] = useState(false)
  const C = crewText().settings
  const end = async (id: string, phone: string) => {
    if (await confirmDialog({ title: fillTemplate(C.endPhoneTitle, { phone }), message: fillTemplate(C.endPhoneAsk, { phone }), confirmLabel: C.endPhone, danger: true })) await attempt(async () => { await api.endPhone(id); await store.refresh() })
  }
  return (
    <ListGroup label={C.phones}>
      {state.me?.devices.map((d) => {
        const name = d.model ?? PLATFORM[d.platform], here = d.id === state.phone?.deviceId
        const since = d.created_at && fillTemplate(C.since, { when: formatDate(new Date(d.created_at), { day: '2-digit', month: '2-digit', year: 'numeric' }) })
        return <ListRow key={d.id} lead={<Icon id="device" />} title={name} sub={<>{here && <span className={s.byline}>{C.phone}</span>}{since}</>}
          end={!here && <ActionButton variant="danger" run={() => end(d.id, name)}>{C.endPhone}</ActionButton>} />
      })}
      <ListRow lead={<Icon id="mail" />} title={C.newPhone} sub={byMail() ? C.newPhoneSub : C.newPhoneAsk} onClick={byMail() ? () => setMailing(true) : undefined} />
      <Sheet open={mailing} title={C.newPhone} onClose={() => setMailing(false)} fit>
        <div className={s.stack}><p className={s.lead}>{C.newPhoneText}</p><LinkByMail /></div>
      </Sheet>
    </ListGroup>
  )
}

/** Every tone is loud and long; a tap chooses it and plays it. */
function Sounds({ phone, chosen }: { phone: CrewPhonePlugin; chosen: string }) {
  const { store } = useCrew()
  const { data } = useFetched(async () => (await phone.sounds()).sounds)
  const [playing, setPlaying] = useState<string | null>(null)
  const C = crewText().settings
  const choose = (id: string) => attempt(async () => {
    await phone.chooseSound({ id })
    store.setPhone(await phone.state())
    await phone.playSound({ id })
    setPlaying(id)
  })
  const stop = () => attempt(async () => { await phone.stopSound(); setPlaying(null) })
  return (
    <ListGroup label={C.sound}>
      {data?.map(({ id, name }) => (
        <ListRow key={id} on={false} lead={<Icon id={id === chosen ? 'check' : 'bell'} />} title={name} chevron={false} aria-pressed={id === chosen}
          end={playing === id ? C.stop : C.play} onClick={() => void (playing === id ? stop() : choose(id))} />
      ))}
    </ListGroup>
  )
}

function AreaSetting({ onEdit }: { onEdit: () => void }) {
  const { state, api, store } = useCrew()
  const area = useFetched(() => readArea(api, state.me?.home_area_version ?? null))
  const C = crewText().settings
  const on = !!state.phone?.area.on
  // until the station's area is read, the switch has its place already, and it keeps it where the station does not answer
  const known = area.data && !area.data.unread ? area.data.home || area.data.own : state.me?.home_area_version
  return (
    <ListGroup label={C.area}>
      {/* the switch stays as long as the phone watches, whatever the station has by now */}
      {(on || known) && <ListRow title={C.areaAuto} sub={!on ? C.areaOff : area.data?.own ? C.areaOwn : C.areaStation}
        end={!area.data && !on ? <ShellLoader /> : <OnOff ariaLabel={C.areaAuto} value={on} onChange={(yes) => attempt(async () => {
          if (!yes) await store.area?.turnOff()
          // the station's boundary did not come, and there is no other shape
          else if (await store.area?.turnOn() === false) throw new ApiError(0, '')
        })} />} />}
      <ListRow lead={<Icon id="polygon" />} title={C.areaEdit} onClick={onEdit} />
      <div className={s.pad}><p className="ip-hint">{crewText().setup.steps.location.why}</p></div>
    </ListGroup>
  )
}

/** ⚠️ The address works without a sign-in and is shown once: a new one ends the old one. */
function Calendar() {
  const { api, state, store } = useCrew()
  const [url, setUrl] = useState('')
  const C = crewText().settings
  const has = !!state.me?.has_calendar
  const make = async () => {
    if (has && !await confirmDialog({ title: C.calendarRenewTitle, message: C.calendarRenewAsk, confirmLabel: C.calendarRenew })) return
    await attempt(async () => { setUrl((await api.newCalendar()).url); await store.refresh() })
  }
  const end = async () => {
    if (await confirmDialog({ title: C.calendarOffTitle, message: C.calendarOffAsk, confirmLabel: C.calendarOff, danger: true })) await attempt(async () => { await api.endCalendar(); setUrl(''); await store.refresh() })
  }
  const copy = () => attempt(async () => { await navigator.clipboard.writeText(url); toast(C.copied, { tone: 'success' }) })
  return (
    <ListGroup label={C.calendar} bare>
      <ListCard>
        <div className={cx(s.pad, s.stack)}>
          <p className="ip-hint">{url ? C.calendarOnce : C.calendarText}</p>
          {url ? (
            <>
              <code className={s.url}>{url}</code>
              <Button variant="primary" block onClick={() => void copy()}>{C.copy}</Button>
              <a className="ip-btn block" href={url.replace(/^https?:/, 'webcal:')}>{C.calendarOpen}</a>
            </>
          ) : <ActionButton run={make}>{has ? C.calendarRenew : C.calendarNew}</ActionButton>}
          {(has || url) && <ActionButton variant="quiet" run={end}>{C.calendarOff}</ActionButton>}
        </div>
      </ListCard>
    </ListGroup>
  )
}
