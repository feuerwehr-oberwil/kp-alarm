// The app's camera screen for a QR code with a link: the station's on the first start (StationDoor),
// a member's personal one (crew/Door).
import { Button, IconButton } from '../components/Button'
import { stationCopy as C } from '../config/copy/de/station'
import { cx } from '../lib/cx'
import { Icon } from '../lib/icons'
import { useQrCamera } from '../lib/useQrCamera'
import s from './station.module.css'

/** `accepts` says which links count: any of the station or a member's personal one. `onPaste`: the way without a camera. */
export function StationScan({ accepts, onCode, onBack, onPaste }: { accepts: (link: string) => boolean; onCode: (text: string) => void; onBack: () => void; onPaste: () => void }) {
  const { videoRef, phase } = useQrCamera((texts) => {
    const link = texts.find((text) => /^https?:\/\//i.test(text) && accepts(text))
    if (link) onCode(link)
  })
  const blind = phase === 'denied' || phase === 'nocam'
  const state = phase === 'starting' ? C.scanStarting : phase === 'denied' ? C.scanDenied : phase === 'nocam' ? C.scanNoCamera : ''
  return (
    <div className={cx(s.scan, blind && s.scanBlind)}>
      <div className={s.scanHead}>
        <IconButton label={C.back} variant="secondary" onClick={onBack}><Icon id="chevron-left" /></IconButton>
        <h1 className={s.title}>{C.scanTitle}</h1>
      </div>
      <video ref={videoRef} className={s.video} hidden={blind} playsInline muted />
      <p className={s.scanText} role="status">{state || C.scanHint}</p>
      {blind && <Button variant="primary" size="lg" className={s.scanPaste} onClick={onPaste}>{C.link}</Button>}
    </div>
  )
}
