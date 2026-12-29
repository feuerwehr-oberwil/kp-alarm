// The start in the phone apps: first the station, then the member's page.
import '../native/backButton'
import { show } from '../start'
import { currentStation, dropPageData } from './station'

async function start() {
  if (await currentStation()) await (await import('../crewStart')).startCrew()
  else {
    await dropPageData()
    const { StationDoor } = await import('./StationDoor')
    show(<StationDoor />)
  }
}
void start()
