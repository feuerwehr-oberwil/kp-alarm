// The way in: the personal link of the station (`/crew#<invite>`, by mail or as a QR code). ⚠️ The invite
// works once and only a tap uses it: a mail scanner opens links too.
import { useState } from 'react'
import { Button } from '../components/Button'
import { later, Safely } from '../components/Later'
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
import { DoorPage } from './DoorPage'
import { byMail, LinkByMail } from './LinkByMail'
import { appLink, incomingInvite, inviteIn, personalLink } from './start'
import s from './Crew.module.css'

const StationScan = later(() => import('../native/StationScan').then((m) => m.StationScan))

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

  const copyLink = (said: string) => void attempt(async () => { await navigator.clipboard.writeText(personalLink(invite)); toast(said, { tone: 'success' }) })
  const ownStore = isAndroid ? play : apple

  if (!invite) {
    if (state.out || state.unknown || onBack) {
      return (
        <DoorPage title={onBack ? C.door.againTitle : C.door.noLinkTitle} text={phone ? C.door.noLinkApp : C.door.noLink} problem={problem}>
          {phone && <LinkField onInvite={onInvite} />}
          {byMail() ? <><h2 className={s.mailTitle}>{C.door.mail}</h2><LinkByMail /></> : <p className={s.lead}>{C.door.askLink}</p>}
          {onBack && <Button size="lg" block onClick={onBack}>{C.back}</Button>}
          <AppRows />
        </DoorPage>
      )
    }
    if (state.reached) return <Splash />
    const L = words().offline
    return <NoticePage title={L.title} hint={L.hint} onRetry={() => void store.refresh()} />
  }

  // another link can have come in meanwhile: that one stays
  const still = () => incomingInvite() === invite
  const signIn = async () => {
    setBusy(true)
    setProblem('')
    try {
      const left = await store.signIn(invite)
      if (left) {
        if (!await confirmDialog({ title: C.door.waitingTitle, message: fillTemplate(C.door.waitingAsk, { n: left }), confirmLabel: C.door.waitingGo, danger: true })) return setBusy(false)
        await store.signIn(invite, true)
      }
      if (still()) onInvite('')
      setBusy(false)
      onIn()
    } catch (e) {
      setBusy(false)
      if (!(e instanceof ApiError)) return setProblem(C.failed)
      if (!isRefusedStatus(e.status)) return setProblem(phone && store.get().me ? C.door.unchanged : C.offline)
      if (still()) {
        setProblem(C.door.used)
        onInvite('')
      }
      // whoever was signed in before still is, and sees their page again
      if (store.get().me) toast(C.door.used, { tone: 'fail' })
    }
  }
  const browserOnly = async () => {
    if (await confirmDialog({ title: C.door.browser, message: C.door.browserNote, confirmLabel: C.door.browser })) await signIn()
  }
  // on the phone itself: one tap brings the link into the app
  if (!phone && !onAlarm && (isAndroid || isApple)) {
    return (
      <DoorPage title={C.door.twoSteps} text={station().name} problem={problem}>
        <section className={s.doorStep}><h2>{C.door.stepApp}</h2>{ownStore
          ? <a className="ip-btn lg block primary" href={ownStore}>{fillTemplate(C.door.getApp, { app: brand.name })}</a>
          : <p className={s.lead}>{fillTemplate(C.door.askApp, { app: brand.name })}</p>}</section>
        <section className={s.doorStep}><h2>{C.door.stepBack}</h2><a className="ip-btn lg block go" href={appLink(personalLink(invite), isAndroid)}>{C.door.openApp}</a></section>
        <div className={s.doorOther}>
          <Button variant="quiet" onClick={() => copyLink(C.door.linkCopied)}>{C.door.openFails}</Button>
          <Button variant="quiet" disabled={busy} onClick={() => void browserOnly()}>{busy ? C.door.signingIn : C.door.browserLink}</Button>
          <a className="ip-hint" href="/datenschutz">{C.settings.privacy}</a>
        </div>
        {onBack && <Button size="lg" block disabled={busy} onClick={onBack}>{C.back}</Button>}
      </DoorPage>
    )
  }
  return (
    <DoorPage title={phone ? C.door.title : C.door.appTitle} text={[station().name, onAlarm ? C.door.alarmFirst : phone ? C.door.text : '']} problem={problem}>
      {onAlarm ? <Button variant="primary" size="lg" block onClick={onAlarm}>{C.door.alarmShow}</Button>
        : phone ? <Button variant="primary" size="lg" block disabled={busy} onClick={() => void signIn()}>{busy ? C.door.signingIn : C.door.signIn}</Button> : (
        <>
          <ol className={s.steps}>{C.door.appSteps.map((step) => <li key={step}>{fillTemplate(step, { app: brand.name })}</li>)}</ol>
          {stores.map(({ url, label }) => <a key={url} className="ip-btn lg block primary" href={url}>{label}</a>)}
          <Button variant={stores.length ? 'secondary' : 'primary'} size="lg" block onClick={() => copyLink(C.settings.copied)}>{C.door.copyLink}</Button>
          <Button size="lg" block disabled={busy} onClick={() => void signIn()}>{busy ? C.door.signingIn : C.door.browser}</Button>
          <p className="ip-hint">{C.door.browserNote} <a href="/datenschutz">{C.settings.privacy}</a></p>
        </>
      )}
      {onBack && <Button size="lg" block disabled={busy} onClick={onBack}>{C.back}</Button>}
    </DoorPage>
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
  const typed = (
    <form className={s.stack} onSubmit={(e) => { e.preventDefault(); take(text) }}>
      <label className="ip-field">
        <span>{C.link}</span>
        <input type="text" inputMode="url" autoCapitalize="none" autoCorrect="off" spellCheck={false} enterKeyHint="go" value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      {wrong && <p className="form-warn form-warn-compact" role="alert"><Icon id="warn" /><span className="form-warn-text">{C.linkWrong}</span></p>}
      <Button type="submit" variant="primary" size="lg" block disabled={!text.trim()}>{C.linkGo}</Button>
      {!scanning && <Button size="lg" block onClick={() => setScanning(true)}><Icon id="scan" />{C.linkScan}</Button>}
    </form>
  )
  if (!scanning) return typed
  return (
    <Safely failed={<><p className="form-warn" role="alert">{words().broken}</p>{typed}</>}>
      <StationScan accepts={(link) => !!inviteIn(link)} onCode={take} onBack={() => setScanning(false)} onPaste={() => setScanning(false)} />
    </Safely>
  )
}
