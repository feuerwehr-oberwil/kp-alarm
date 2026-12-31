// Whether an alarm waits for an answer on the screen. ⚠️ Nothing may lie over it then: also not what somebody began before it
// and what only ends now, like the question after a request.
let asks = false

/** Told by the page that shows the alarm (../crew/CrewApp). */
export const setAlarmAsks = (now: boolean) => { asks = now }
/** Ask it after every wait, before something new comes on the screen. */
export const alarmAsks = () => asks
