// The start in a browser. The phone apps start at native/main.
import { startCrew } from './crewStart'

if (import.meta.env.DEV && new URLSearchParams(location.search).has('phone')) (await import('./crew/standIn')).installCrewPhone()
void startCrew()
