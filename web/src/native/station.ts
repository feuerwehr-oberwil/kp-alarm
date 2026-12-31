// The station the app belongs to: which one, the way in and the way out. The app's own part `Station` keeps
// the address; every `/api` of the page goes there.
import { registerPlugin, type PluginListenerHandle } from '@capacitor/core'

export type StationAnswer = { ok: true; url: string; name: string | null } | { ok: false; reason: 'address' | 'unreachable' | 'other' }

/** What the phone has to bring, the same on Android and iPhone. */
export interface StationPlugin {
  current(): Promise<{ url: string | null; name: string | null }>
  /** Asks `url` for `/api/config`: `unreachable` = nobody answers, `other` = an answer that is not this app's.
   *  `take`: the app belongs to it from now on and starts its page again at `path`. */
  choose(o: { url: string; take: boolean; path?: string }): Promise<StationAnswer>
  /** Every trace of the station on the phone goes: cookies, alarms, key. Then the page starts again. */
  leave(): Promise<void>
  /** The link that opened the app (./openLink), once; null = none. */
  takeLink(): Promise<{ link: string | null }>
  /** A link came: `takeLink` has it. */
  addListener(event: 'link', heard: () => void): Promise<PluginListenerHandle>
}
const plugin = registerPlugin<StationPlugin>('Station')
export const linkFromBrowser = { take: () => plugin.takeLink(), listen: (heard: () => void) => plugin.addListener('link', heard) }

let url = ''
/** The host of the station; '' in a browser, which stands at its address anyway. */
export const stationHost = () => (url ? new URL(url).host : '')

export async function currentStation(): Promise<string | null> {
  const now = await plugin.current()
  url = now.url ?? ''
  return now.url
}
export const askStation = (at: string) => plugin.choose({ url: at, take: false })
/** At `path`: a member's personal link opens there. */
export const takeStation = (at: string, path = '/') => plugin.choose({ url: at, take: true, path })

/** The origin in what was typed or scanned: a bare host, or any link of the station. Plain http only for a
 *  server on the same machine. */
export function stationAddress(text: string): string | null {
  const typed = text.trim()
  if (!typed) return null
  try {
    const at = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(typed) ? typed : `https://${typed}`)
    // a mail address, or «station.ch@elsewhere» in a link: not what it looks like
    if (at.username || at.password) return null
    if (['localhost', '127.0.0.1'].includes(at.hostname)) return /^https?:$/.test(at.protocol) ? at.origin : null
    return at.protocol === 'https:' && at.hostname.includes('.') ? at.origin : null
  } catch { return null }
}

export async function leaveStation() {
  await dropPageData()
  await plugin.leave()
}

/** What the page itself keeps of a station. An open connection holds a database until its page is gone, so the
 *  start calls this again before it asks for the next station. */
export async function dropPageData() {
  localStorage.clear()
  sessionStorage.clear()
  const databases = await indexedDB.databases()
  await Promise.all(databases.map(({ name }) => name && new Promise<void>((done) => {
    const gone = indexedDB.deleteDatabase(name)
    gone.onsuccess = gone.onerror = gone.onblocked = () => done()
  })))
}
