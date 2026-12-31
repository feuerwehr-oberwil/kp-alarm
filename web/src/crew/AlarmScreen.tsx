// One alarm, readable at arm's length at 3 am: what, where, two big buttons at the thumb. After the answer the
// two give way to who comes – names for an officer, a large map and numbers for the crew. An answer is never
// presence.
import { useState } from 'react'
import { ActionButton } from '../components/ActionButton'
import { Button, IconButton } from '../components/Button'
import { later, Safely } from '../components/Later'
import { ListCard, ListRow } from '../components/ListRow'
import { crewText } from '../config/copy'
import { cx } from '../lib/cx'
import { fillTemplate } from '../lib/format'
import { Icon } from '../lib/icons'
import type { CrewAnswer } from '../lib/native/crewPhone'
import { ApiError } from '../lib/api'
import { confirmDialog, toast } from '../lib/ui'
import { useLate } from '../lib/useLate'
import { isOpen, type CrewAlarm } from './alarms'
import { answerLook, pastAnswer } from './answerLook'
import { AlarmGroups } from './AlarmGroups'
import { attempt, useCrew } from './context'
import { readArea, watched } from './myArea'
import { useFetched } from './useFetched'
import { when } from './words'
import s from './Crew.module.css'

const PlaceMap = later(() => import('./CrewMaps').then((m) => m.PlaceMap))
const AreaMap = later(() => import('./CrewMaps').then((m) => m.AreaMap))

/** The answers take no tap for so long after they appear: the second half of a double tap on «Ändern» would hit one. */
const SETTLE_MS = 600
/** From so many letters a title is set one step smaller, so that the address and the map stay on the screen. */
const LONG_TITLE = 60

export function AlarmScreen({ alarm, other, onOther, onSeen, onBack, onAnswer }: {
  alarm: CrewAlarm
  /** another one that waits for an answer */
  other?: CrewAlarm
  onOther: (id: string) => void
  /** somebody touched it */
  onSeen: () => void
  onBack: () => void
  onAnswer: (answer: CrewAnswer) => Promise<void>
}) {
  const { state, phone, api, store } = useCrew()
  const [changing, setChanging] = useState(false)
  const C = crewText().alarm
  const { now } = state
  const open = isOpen(alarm, now)
  const ask = open && alarm.mine && (!alarm.answer || changing)
  const settled = useLate(ask, SETTLE_MS)
  const names = !ask && !alarm.test ? alarm.coming : null

  const answer = (a: CrewAnswer) => {
    setChanging(false)
    if (a !== alarm.answer) void attempt(() => onAnswer(a))
  }
  const { rev } = alarm
  const end = async (seen: number) => {
    if (!await confirmDialog({ title: C.endTitle, message: C.endAsk, confirmLabel: C.end, danger: true })) return
    await attempt(async () => {
      await api.endAlarm(alarm.id, seen).catch((e: unknown) => {
        if (!(e instanceof ApiError) || e.code !== 'alarm_reopened') throw e
        toast(C.reopened, { tone: 'warn' })
      })
      await store.refresh()
    })
  }
  const comes = alarm.counts && fillTemplate(alarm.counts.coming === 1 ? C.comesOne : C.comes, { n: alarm.counts.coming })
  const rest = alarm.counts && fillTemplate(C.rest, { no: alarm.counts.not_coming, open: alarm.counts.open })
  return (
    <main className={cx(s.alarm, open && !alarm.test && s.alarmLive)} onPointerDown={onSeen} data-crew-alarm={ask ? 'asking' : open ? 'answered' : 'over'}>
      <header className={s.alarmHead}>
        <IconButton label={crewText().back} onClick={onBack}><Icon id="chevron-left" /></IconButton>
        <span className={cx(s.tag, open && !alarm.test && s.tagLive)}>{alarm.closed ? C.cancelled : !open ? C.over : alarm.test ? C.test : C.alarm}</span>
        <time className={s.clock}>{when(alarm.at, now)}</time>
      </header>
      {other && (
        // a touch of this one says nothing about the alarm under it
        <button type="button" className={s.other} onPointerDown={(e) => e.stopPropagation()} onClick={() => onOther(other.id)}>
          <Icon id="bell" /><span><strong>{C.another}</strong><span className={s.twoLines}>{[other.title, other.address].filter(Boolean).join(', ')}</span></span><Icon id="chevron" />
        </button>
      )}
      <div className={cx(s.alarmBody, !alarm.place && s.noPlace)}>
        <div>
          {alarm.groups.length > 0 && <p className={cx(s.groups, ask && s.twoLines)}>{alarm.groups.join(', ')}</p>}
          <h1 className={ask && !other && alarm.title.length <= LONG_TITLE ? s.alarmTitle : s.pageTitle}>{alarm.title}</h1>
          <p className={s.address}>{alarm.address}</p>
          {alarm.text && alarm.text !== C.testText && <p className={s.lead}>{alarm.text}</p>}
          {alarm.test && open && <p className={s.lead}>{C.testText}</p>}
        </div>
        {alarm.delivery && (alarm.delivery.unreached
          ? <p className="form-warn" role="status">{C.unreached}</p>
          : <p className={s.delivery} role="status">{fillTemplate(C.delivery, { people: alarm.delivery.people, heard: alarm.delivery.heard })}</p>)}
        {!open && <p className={s.note} role="status">{alarm.closed ? C.closedText : alarm.mine ? C.overText : C.orderedOver}</p>}
        {alarm.place ? (
          // without the map the address stands alone, as in an alarm without a place
          <Safely loading={<div className={cx(s.place, names && s.placeSmall)} />} failed={null}>
            <div className={cx(s.place, names && s.placeSmall)}><PlaceMap at={alarm.place} /></div>
          </Safely>
        ) : !alarm.test && <UnknownPlace small={!!names} />}
        {names && names.length > 0 && (
          <ListCard aria-label={C.names}>
            {names.map((name, i) => <ListRow key={`${name}${i}`} className={s.comes} lead={<Icon id="check" />} title={name} />)}
          </ListCard>
        )}
        {open && !ask && !alarm.test && alarm.alarmGroups && alarm.alarmGroups.length > 0 && <AlarmGroups groups={alarm.alarmGroups} next={alarm.nextGroup} />}
        {state.me?.officer && open && !ask && !alarm.test && rev !== null && (
          <section className={s.officers} aria-label={C.officers}>
            <span className="eyebrow">{C.officers}</span>
            <ActionButton variant="danger" run={() => end(rev)}>{C.end}</ActionButton>
          </section>
        )}
      </div>
      <footer className={s.alarmFoot}>
        {alarm.refused ? <p className="form-warn" role="alert">{open ? C.refused : C.refusedOver}</p> : !alarm.test && comes && (
          <div role="status">
            <p className={s.counts}><strong>{comes}</strong> {rest}</p>
            {!state.reached && <p className={s.age}><Icon id="cloud-off" />{fillTemplate(state.unknown ? crewText().age.now : crewText().age.offline, { when: when(new Date(state.at).toISOString(), now) })}</p>}
          </div>
        )}
        {!alarm.mine && <p className={s.note}>{C.orderedText}</p>}
        {ask ? (
          alarm.test ? <button type="button" className={cx(s.answer, s.coming)} disabled={!settled} onClick={() => answer('coming')}>{C.testAnswer}</button> : (
            <>
              <button type="button" className={cx(s.answer, s.coming)} disabled={!settled} onClick={() => answer('coming')}>{C.coming}<small>{alarm.answer === 'coming' ? C.current : C.comingSub}</small></button>
              <button type="button" className={cx(s.answer, s.notComing)} disabled={!settled} onClick={() => answer('not_coming')}>{C.notComing}{alarm.answer === 'not_coming' && <small>{C.current}</small>}</button>
            </>
          )
        ) : alarm.answer && !alarm.test && (!open && !alarm.unsent ? <p className={s.past}>{pastAnswer(alarm)}</p> : (
          <div className={cx(s.said, alarm.unsent ? s.saidUnsent : alarm.answer === 'coming' && s.saidComing)} role="status">
            <Icon id={answerLook(alarm).icon} />
            <span>
              <strong>{alarm.answer === 'coming' ? C.youCome : C.youDont}</strong>
              {alarm.unsent && <small><b>{C.notSent}</b>{phone ? C.unsent : C.unsentBrowser}</small>}
            </span>
            {open && <Button size="lg" onClick={() => setChanging(true)}>{C.change}</Button>}
          </div>
        ))}
      </footer>
    </main>
  )
}

/** In the place of the map: the station's whole area. Nothing where the station has none. */
function UnknownPlace({ small }: { small: boolean }) {
  const { api, state } = useCrew()
  const { data } = useFetched(() => readArea(api, state.me?.home_area_version ?? null))
  const area = data && watched({ home: data.home, own: null })
  return area && (
    <Safely loading={<div className={cx(s.place, small && s.placeSmall)} />} failed={<p className={s.note}>{crewText().alarm.noPlace}</p>}>
      <div className={cx(s.place, small && s.placeSmall)}>
        <AreaMap area={area} />
        <span className={s.unknownPlace}>{crewText().alarm.noPlace}</span>
      </div>
    </Safely>
  )
}
