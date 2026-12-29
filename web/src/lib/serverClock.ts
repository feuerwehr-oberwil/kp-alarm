// The station's clock. Every answer brings the server's time, so «now» is the same on every phone,
// also on one whose clock is wrong. Without an answer yet it is the device's own.

/** device − server in ms. The smallest measured value counts: a slow answer only ever makes it larger. */
let ahead: number | null = null

/** `iso`: the answer's Date header, whole seconds. A request sent and answered within the same second
 *  says less than a second, so a small difference is no difference. */
export function noteServerTime(iso: string | null, receivedAt: number, sentAt: number): void {
  const server = iso ? Date.parse(iso) : NaN
  if (!Number.isFinite(server)) return
  // the server's instant lies in [server, server + 1 s), stamped between sending and receiving
  const least = sentAt - server - 1000, most = receivedAt - server
  if (ahead === null) ahead = least <= 0 && most >= 0 ? 0 : most
  // outside what this answer allows: one of the two clocks was set
  else if (ahead < least || ahead > most) ahead = most
}

export const serverNow = () => Date.now() - (ahead ?? 0)
export const serverNowIso = () => new Date(serverNow()).toISOString()
/** Tests only. */
export const resetServerClock = () => { ahead = null }
