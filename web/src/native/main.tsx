// The start in the phone apps: first the station, then the member's page.
import '../native/backButton'
import { show } from '../start'
import { currentStation, dropPageData } from './station'

async function start() {
  const address = await currentStation()
  if (address) await (await import('../crewStart')).startCrew(address)
  else {
    await dropPageData()
    const { StationDoor } = await import('./StationDoor')
    show(<StationDoor />)
  }
}
void start()
