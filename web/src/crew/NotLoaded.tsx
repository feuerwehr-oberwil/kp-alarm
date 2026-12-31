import { useBusy } from '../components/ActionButton'
import { ShellLoader } from '../components/ShellLoader'
import { crewText, words } from '../config/copy'
import { Icon } from '../lib/icons'
import s from './Crew.module.css'

/** Over a list that could not be asked for, with the way to ask again in the box. `some`: what stands under it can be
 *  old, or only a part. The words name no cause: no network and a fault of the station look the same here. */
export function NotLoaded({ some, onAgain }: { some: boolean; onAgain: () => Promise<void> }) {
  const { busy, go } = useBusy(onAgain)
  return (
    <div className={`form-warn ${s.notLoaded}`}>
      <Icon id="cloud-off" />
      <span className="form-warn-text" role="alert">{some ? crewText().age.partial : words().broken}</span>
      <button type="button" className="form-warn-act" disabled={busy} aria-busy={busy || undefined} onClick={go}>{busy && <ShellLoader />}{words().retry}</button>
    </div>
  )
}
