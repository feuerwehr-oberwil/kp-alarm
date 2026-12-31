// The way in: the personal link of the station (`/crew#<invite>`, by mail or as a QR code). ⚠️ The invite
// works once and only a tap uses it: a mail scanner opens links too.
import { lazy, Suspense, useState } from 'react'
import { Button } from '../components/Button'
import { NoticePage } from '../components/NoticePage'
import { Splash } from '../components/Splash'
import { brand } from '../config/brand'
import { crewText, words } from '../config/copy'
import { ApiError, isRefusedStatus } from '../lib/api'
import { fillTemplate } from '../lib/format'
import { Icon } from '../lib/icons'
import { station } from '../lib/station'
import { confirmDialog, toast } from '../lib/ui'
import { AppRows } from '../native/AppRows'
import { attempt, useCrew } from './context'
import { byMail, LinkByMail } from './LinkByMail'
import { inviteIn, personalLink } from './start'
import s from './Crew.module.css'

const StationScan = lazy(() => import('../native/StationScan').then((m) => ({ default: m.StationScan })))

/** The store that this device can use; both where it is no phone. */
const isAndroid = /android/i.test(navigator.userAgent)
// an iPad calls itself a Mac
const isApple = /iphone|ipad/i.test(navigator.userAgent) || (/macintosh/i.test(navigator.userAgent) && navigator.maxTouchPoints > 1)

/** `invite` = the one of the personal link somebody opened, '' = none. `onAlarm`: one still waits for an answer, and nobody
 *  signs in before it. `onBack`: a member is there, and their page too. */
export function Door({ invite, onInvite, onAlarm, onIn, onBack }: { invite: string; onInvite: (invite: string) => void; onAlarm?: () => void; onIn: () => void; onBack?: () => void }) {
  const { state, store, phone } = useCrew()
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState('')
  const C = crewText()
  const { play_store_url: play, app_store_url: apple } = station()
  const stores = [play && !isApple && { url: play, label: C.door.getAndroid }, apple && !isAndroid && { url: apple, label: C.door.getApple }].filter((store) => !!store)

  if (!invite) {
    if (state.out || state.unknown || onBack) {
      return (
        <NoticePage role="status" warn={false} title={onBack ? C.door.againTitle : C.door.noLinkTitle} hint={[problem, phone ? C.door.noLinkApp : C.door.noLink]}>
          {phone && <LinkField onInvite={onInvite} />}
          {byMail() ? <><h2 className={s.mailTitle}>{C.door.mail}</h2><LinkByMail /></> : <p className="cv-hint">{C.door.askLink}</p>}
          {onBack && <Button size="lg" block onClick={onBack}>{C.back}</Button>}
          <AppRows />
        </NoticePage>
      )
    }
    if (state.reached) return <Splash />
    const L = words().offline
    return <NoticePage title={L.title} hint={L.hint} onRetry={() => void store.refresh()} />
  }

  const signIn = async () => {
    setBusy(true)
    setProblem('')
    try {
      const left = await store.signIn(invite)
      if (left) {
        if (!await confirmDialog({ title: C.door.waitingTitle, message: fillTemplate(C.door.waitingAsk, { n: left }), confirmLabel: C.door.waitingGo, danger: true })) return setBusy(false)
        await store.signIn(invite, true)
      }
      onInvite('')
      onIn()
    } catch (e) {
      setBusy(false)
      if (!(e instanceof ApiError)) return setProblem(C.failed)
      if (!isRefusedStatus(e.status)) return setProblem(phone && store.get().me ? C.door.unchanged : C.offline)
      setProblem(C.door.used)
      onInvite('')
      // whoever was signed in before still is, and sees their page again
      if (store.get().me) toast(C.door.used, { tone: 'fail' })
    }
  }
  return (
    <main className={s.door}>
      <img src={station().logo_url ?? '/icons/icon-192.png'} alt="" width="64" height="64" />
      <h1 className={s.pageTitle}>{phone ? C.door.title : C.door.appTitle}</h1>
      <p className={s.lead}>{station().name}</p>
      {problem && <p className="form-warn" role="alert">{problem}</p>}
      {onAlarm ? (
        <>
          <p className={s.lead}>{C.door.alarmFirst}</p>
          <Button variant="primary" size="lg" block onClick={onAlarm}>{C.door.alarmShow}</Button>
        </>
      ) : phone ? (
        <>
          <p className={s.lead}>{C.door.text}</p>
          <Button variant="primary" size="lg" block disabled={busy} onClick={() => void signIn()}>{busy ? C.door.signingIn : C.door.signIn}</Button>
        </>
      ) : (
        <>
          <ol className={s.steps}>{C.door.appSteps.map((step) => <li key={step}>{fillTemplate(step, { app: brand.name })}</li>)}</ol>
          {stores.map(({ url, label }) => <a key={url} className="ip-btn lg block primary" href={url}>{label}</a>)}
          <Button variant={stores.length ? 'secondary' : 'primary'} size="lg" block onClick={() => void attempt(async () => { await navigator.clipboard.writeText(personalLink(invite)); toast(C.settings.copied, { tone: 'success' }) })}>{C.door.copyLink}</Button>
          <Button size="lg" block disabled={busy} onClick={() => void signIn()}>{busy ? C.door.signingIn : C.door.browser}</Button>
          <p className="ip-hint">{C.door.browserNote} <a href="/datenschutz">{C.settings.privacy}</a></p>
        </>
      )}
      {onBack && <Button size="lg" block disabled={busy} onClick={onBack}>{C.back}</Button>}
    </main>
  )
}

/** In the app a tapped link opens the browser, so the app takes it itself: pasted, or from the QR code. */
function LinkField({ onInvite }: { onInvite: (invite: string) => void }) {
  const [text, setText] = useState('')
  const [scanning, setScanning] = useState(false)
  const [wrong, setWrong] = useState(false)
  const C = crewText().door
  const take = (link: string) => {
    const invite = inviteIn(link)
    setScanning(false)
    setWrong(!invite)
    if (invite) onInvite(invite)
  }
  if (scanning) return <Suspense><StationScan accepts={(link) => !!inviteIn(link)} onCode={take} onBack={() => setScanning(false)} onPaste={() => setScanning(false)} /></Suspense>
  return (
    <form className={s.stack} onSubmit={(e) => { e.preventDefault(); take(text) }}>
      <label className="ip-field">
        <span>{C.link}</span>
        <input type="text" inputMode="url" autoCapitalize="none" autoCorrect="off" spellCheck={false} enterKeyHint="go" value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      {wrong && <p className="form-warn form-warn-compact" role="alert"><Icon id="warn" /><span className="form-warn-text">{C.linkWrong}</span></p>}
      <Button type="submit" variant="primary" size="lg" block disabled={!text.trim()}>{C.linkGo}</Button>
      <Button size="lg" block onClick={() => setScanning(true)}><Icon id="scan" />{C.linkScan}</Button>
    </form>
  )
}
