import CrewApp from './crew/CrewApp'
import { takeInvite } from './crew/start'
import { bootStation } from './lib/station'
import { show } from './start'

/** «Meine Seite», in a browser and in the phone apps. */
export async function startCrew() {
  // ⚠️ first: the invite leaves the address before anything else runs
  takeInvite()
  await bootStation()
  show(<CrewApp />)
}
