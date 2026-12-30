import { bootStation } from '../lib/station'
import { show } from '../start'
import { AdminApp } from './AdminApp'
import { loadAdminText } from './text'

/** The admin page. ⚠️ Only in the server's build: the phone apps never load this folder. */
export async function startAdmin() {
  // the sign-in link's secret leaves the address before anything else runs, so that no history or log has it
  const secret = location.hash.slice(1)
  // the link in a notice about an alarm names it
  const alarm = new URLSearchParams(location.search).get('alarm')
  if (secret || alarm) history.replaceState(null, '', location.pathname)
  await bootStation()
  await loadAdminText()
  show(<AdminApp secret={secret} alarm={alarm} />)
}
