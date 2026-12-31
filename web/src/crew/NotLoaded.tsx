import { ActionButton } from '../components/ActionButton'
import { crewText, words } from '../config/copy'
import { Icon } from '../lib/icons'
import s from './Crew.module.css'

/** Over a list that could not be asked for. `some`: what stands under it can be old, or only a part. */
export const NotLoaded = ({ some, onAgain }: { some: boolean; onAgain: () => Promise<void> }) => (
  <div className={s.notLoaded}>
    <p className="form-warn" role="alert"><Icon id="cloud-off" /><span className="form-warn-text">{some ? crewText().age.partial : crewText().offline}</span></p>
    <ActionButton run={onAgain}>{words().retry}</ActionButton>
  </div>
)
