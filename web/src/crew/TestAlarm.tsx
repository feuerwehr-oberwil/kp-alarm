import { useEffect, useState } from 'react'
import { Button } from '../components/Button'
import { crewText } from '../config/copy'
import { ApiError } from '../lib/api'
import { onIphone, type CrewPhoneState } from '../lib/native/crewPhone'
import { useLate } from '../lib/useLate'
import { useCrew } from './context'
import s from './Crew.module.css'

/** The station rings this phone after 10 s. One that hears nothing for this long says so. */
const SILENT_MS = 30_000
/** So long after the phone was opened an alarm still counts as one of the locked phone: it opens the phone itself, or the member
 *  does, and the page hears of it a moment later. */
const OPENED_MS = 5_000

/** The proof that this phone rings: the alarm goes the whole way through the station. What it says and its button come
 *  apart, so that the button can stand in the foot of a sheet. `toLock`: it counts only when the phone was locked meanwhile, as at
 *  night: an open phone shows an alarm also where a locked one stays silent. */
export function useTestAlarm(deviceId: string | undefined, toLock = false) {
  const { api, state } = useCrew()
  /** the tests this phone had before; null = none was started here */
  const [before, setBefore] = useState<readonly string[] | null>(null)
  const [problem, setProblem] = useState('')
  /** the page is out of sight, or was a moment ago */
  const [locked, setLocked] = useState(false)
  const T = crewText().test
  // ⚠️ only what this phone itself received: the station lists a test also while the phone stays silent
  const here = state.alarms.filter((a) => a.test && a.received)
  const heard = before && here.find((a) => !before.includes(a.id))
  const missing = useLate(!!before && !heard, SILENT_MS)

  const waiting = !!before && !heard
  useEffect(() => {
    if (!waiting) return
    let opened: ReturnType<typeof setTimeout> | undefined
    const look = () => {
      clearTimeout(opened)
      if (document.hidden) setLocked(true)
      else opened = setTimeout(() => setLocked(false), OPENED_MS)
    }
    document.addEventListener('visibilitychange', look)
    return () => { clearTimeout(opened); document.removeEventListener('visibilitychange', look) }
  }, [waiting])

  const start = async () => {
    if (!deviceId) return
    setProblem('')
    setLocked(false)
    setBefore(here.map((a) => a.id))
    try { await api.testAlarm(deviceId) } catch (e) {
      const { status, code } = e instanceof ApiError ? e : { status: 0, code: undefined }
      setBefore(null)
      setProblem(code === 'crew_sender_mode' ? T.notLive : status === 409 ? T.noToken : status === 503 ? T.off : status === 429 ? T.tooMany : crewText().offline)
    }
  }
  const proven = !!heard?.received?.rang && (locked || !toLock)
  const ready = toLock ? [T.lockText, onIphone() && T.lockIphone].filter(Boolean).join(' ') : onIphone() ? T.iphoneText : T.text
  const said = problem || (heard ? (!heard.received?.rang ? T.arrivedSilent : !proven ? T.notLocked : onIphone() ? T.iphoneArrived : T.arrived) : missing ? T.missing : before ? (toLock ? T.lockNow : T.coming) : ready)
  return {
    heard: !!heard, proven,
    said: <p className={s.lead} role="status">{said}</p>,
    button: <Button variant={proven ? 'secondary' : 'primary'} size="lg" block disabled={waiting && !missing} onClick={() => void start()}>{T.start}</Button>,
  }
}

export function TestAlarm({ phone }: { phone: CrewPhoneState }) {
  const { said, button } = useTestAlarm(phone.deviceId)
  return <div className={s.stack}>{said}{button}</div>
}
