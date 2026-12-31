import CrewApp from './crew/CrewApp'
import { crewText } from './config/copy'
import { inviteIn, setInvite, takeInvite } from './crew/start'
import { bootStation } from './lib/station'
import { toast } from './lib/ui'
import { show } from './start'

/** «Meine Seite», in a browser and in the phone apps. `address`: the station an app belongs to. */
export async function startCrew(address?: string) {
  // ⚠️ first: the invite leaves the address before anything else runs
  takeInvite()
  await bootStation(address)
  show(<CrewApp />)
  if (!address) return
  const [{ onOpenLink }, { stationAddress }] = await Promise.all([import('./native/openLink'), import('./native/station')])
  onOpenLink((link) => {
    const invite = inviteIn(link)
    if (invite && stationAddress(link) === address) setInvite(invite)
    else toast(crewText().door[invite ? 'otherStation' : 'linkWrong'], { tone: 'fail' })
  })
}
