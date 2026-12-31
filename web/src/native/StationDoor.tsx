// The app's first screen: which station does this phone belong to? Nothing is asked of it until
// somebody taps «QR-Code scannen».
import { useEffect, useEffectEvent, useState } from 'react'
import { Button } from '../components/Button'
import { brand } from '../config/brand'
import { stationCopy as C } from '../config/copy/de/station'
import { fillTemplate } from '../lib/format'
import { Icon, IconSprite, type IconId } from '../lib/icons'
import { CREW_PATH, inviteIn } from '../crew/start'
import { useTheme } from '../lib/theme'
import { DoorPage } from '../crew/DoorPage'
import crew from '../crew/Crew.module.css'
import { onOpenLink } from './openLink'
import { StationScan } from './StationScan'
import { askStation, stationAddress, takeStation, type StationAnswer } from './station'
import s from './station.module.css'

type Step = { at: 'doors' } | { at: 'type'; text: string; problem?: string } | { at: 'scan' } | { at: 'searching'; url: string }
  | { at: 'found'; url: string; name: string | null }
const host = (url: string) => new URL(url).host

export function StationDoor() {
  const [step, setStep] = useState<Step>({ at: 'doors' })
  // light or dark by the sun like the pages behind it, or the look changes at the sign-in
  useTheme(null)
  const problem = (reason: Extract<StationAnswer, { ok: false }>['reason'], text: string) =>
    setStep({ at: 'type', text, problem: fillTemplate(C.problem[reason], { host: text }) })

  const search = async (text: string) => {
    const url = stationAddress(text)
    if (!url) return problem('address', text)
    setStep({ at: 'searching', url })
    const answer = await askStation(url).catch(() => ({ ok: false, reason: 'unreachable' }) as const)
    const invite = inviteIn(text)
    // a personal link names its station, and the page behind it asks before it signs anybody in
    if (answer.ok && invite) await connect(answer.url, `${CREW_PATH}#${invite}`)
    else if (answer.ok) setStep({ at: 'found', url: answer.url, name: answer.name })
    else problem(answer.reason, host(url))
  }
  const connect = async (url: string, path: string) => {
    const answer = await takeStation(url, path).catch(() => ({ ok: false, reason: 'unreachable' }) as const)
    if (!answer.ok) problem(answer.reason, host(url))
  }

  const opened = useEffectEvent((link: string) => void search(link))
  useEffect(() => onOpenLink((link) => opened(link)), [])

  if (step.at === 'scan') return <><IconSprite /><StationScan accepts={(text) => !!stationAddress(text)} onCode={(text) => void search(text)} onBack={() => setStep({ at: 'doors' })} onPaste={() => setStep({ at: 'type', text: '' })} /></>
  return (
    <>
      <IconSprite />
      <DoorPage title={step.at === 'found' ? C.found : C.title} text={step.at === 'doors' ? C.intro : undefined}>
        {step.at === 'doors' && (
          <div className={s.doors}>
            <Door icon="link" title={C.link} sub={C.linkSub} onClick={() => setStep({ at: 'type', text: '' })} />
            <Door icon="scan" title={C.scan} sub={C.scanSub} onClick={() => setStep({ at: 'scan' })} />
          </div>
        )}
        {step.at === 'type' && (
          <form className={s.form} onSubmit={(e) => { e.preventDefault(); void search(step.text) }}>
            <label className="ip-field">
              <span>{C.address}</span>
              <input type="text" inputMode="url" autoCapitalize="none" autoCorrect="off" spellCheck={false} enterKeyHint="go" autoFocus
                placeholder={C.addressPlaceholder} value={step.text} onChange={(e) => setStep({ at: 'type', text: e.target.value })} />
            </label>
            {step.problem && <p className="form-warn form-warn-compact" role="alert"><Icon id="warn" /><span className="form-warn-text">{step.problem}</span></p>}
            <Button type="submit" variant="primary" size="lg" block disabled={!step.text.trim()}>{C.search}</Button>
            <Button size="lg" block onClick={() => setStep({ at: 'doors' })}>{C.back}</Button>
          </form>
        )}
        {step.at === 'searching' && <p className={crew.lead} role="status">{C.searching}</p>}
        {step.at === 'found' && (
          <div className={s.form}>
            <div className={s.station}>
              <strong>{step.name ?? brand.name}</strong>
              <span>{host(step.url)}</span>
            </div>
            <Button variant="primary" size="lg" block onClick={() => void connect(step.url, '/')}>{C.connect}</Button>
            <Button size="lg" block onClick={() => setStep({ at: 'doors' })}>{C.other}</Button>
          </div>
        )}
      </DoorPage>
    </>
  )
}

function Door({ icon, title, sub, onClick }: { icon: IconId; title: string; sub: string; onClick: () => void }) {
  return (
    <button type="button" className={s.door} onClick={onClick}>
      <Icon id={icon} />
      <span><strong>{title}</strong><small>{sub}</small></span>
      <Icon id="chevron" />
    </button>
  )
}
