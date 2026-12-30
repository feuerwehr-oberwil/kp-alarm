import { privacy } from '../config/copy/de/privacy'
import { bootStation, station } from '../lib/station'
import { useTheme } from '../lib/theme'
import { show } from '../start'
import PrivacyText from './PrivacyText'
import s from './Privacy.module.css'

function Page() {
  useTheme(station().center)
  return <main className={s.page}><h1>{privacy.title}</h1><PrivacyText /></main>
}

/** `/datenschutz`, for everybody and without a sign-in: the stores ask for its address. */
export async function startPrivacy() {
  // who answers for the data must be right, so this page waits for the station's own word
  await bootStation(undefined, true)
  show(<Page />)
}
