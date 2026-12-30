// What the phone watches: the one place that writes it. The member's last tap counts, the station's boundary only
// follows when no tap waits, and nothing of a member is written after their sign-out.
import type { CrewPhonePlugin } from '../lib/native/crewPhone'
import { withTimeout } from '../lib/withTimeout'
import type { CrewApi } from './api'
import type { Area } from './area'
import { forgetArea, giveArea, keepOwn, ownArea, readArea, type AreaState } from './myArea'
import type { CrewState } from './store'

/** What the member wants and the phone does not have yet. Absent = as it is. */
interface Wish { on?: boolean; /** null = the station's boundary again */ own?: Area | null }

interface Around {
  api: CrewApi
  phone: CrewPhonePlugin
  /** longest wait for one word of the phone */
  limitMs: number
  get: () => CrewState
  /** reads the phone into the state */
  askPhone: () => Promise<void>
  refresh: () => Promise<void>
  /** the page still belongs to the sign-in of this device */
  ours: () => boolean
}

export function createAreaWatch({ api, phone: whole, limitMs, get, askPhone, refresh, ours }: Around) {
  const phone: Pick<CrewPhonePlugin, 'state' | 'setAreas'> = {
    state: () => withTimeout(whole.state(), limitMs),
    setAreas: (o) => withTimeout(whole.setAreas(o), limitMs),
  }
  const homeVersion = () => get().me?.home_area_version ?? null
  /** what `giveArea` told the phone last, for a build that does not give the version back */
  let given: string | null = null
  const give = async (known: AreaState) => {
    const done = await giveArea(phone, known)
    if (done) given = known.own ? null : known.home?.version ?? null
    return done
  }
  const end = async () => { await phone.setAreas({ areas: null }); given = null }
  /** The phone watches a boundary of the station, and another one than this version (null = the station has none). */
  const watchesOther = async (version: string | null) =>
    (get().phone?.area.version ?? given) !== version && !await ownArea()

  /** moves with each tap and each sign-in or sign-out: whoever holds an older one writes nothing */
  let turn = 0
  let wish: Wish | null = null
  /** what became of the last tap; an older one that it overtook has the same end */
  let latest: Promise<boolean> = Promise.resolve(false)

  let line: Promise<unknown> = Promise.resolve()
  function alone<T>(write: () => Promise<T>): Promise<T> {
    const next = line.then(write)
    line = next.catch(() => undefined)
    return next
  }

  async function write(mine: number, { on, own }: Wish, known: AreaState): Promise<boolean> {
    if (mine !== turn) return false
    const watches = on ?? (await phone.state()).area.on
    if (mine !== turn) return false
    // the phone first: the page must not show a shape that the phone refused
    if (on === false) await end()
    const watched = on === false || !watches || await give(known).catch((e: unknown) => {
      // it may have taken the shape without saying so: back to what the page shows
      if (own !== undefined) void (get().phone?.area.on ? restore() : alone(async () => { if (mine === turn) await end() })).catch(() => undefined)
      throw e
    })
    // back to a boundary that the station removed meanwhile
    if (!watched && on === undefined && !homeVersion()) await end()
    if (mine !== turn) return false
    if (own !== undefined) await keepOwn(own)
    return watched
  }

  /** False = there is no shape to watch, or the member is out. */
  function change(tap: Wish): Promise<boolean> {
    const mine = ++turn
    const want = wish = { ...wish, ...tap }
    const run = async () => {
      try {
        const own = want.own === undefined ? await ownArea() : want.own
        // ⚠️ only the station's own shape may wait for the network
        const home = own || want.on === false ? null : (await readArea(api, homeVersion())).home
        const done = await alone(() => write(mine, want, { own, home }))
        if (mine === turn) {
          await askPhone()
          // the phone's new word may change the member's status; nobody waits for the network here
          void refresh().catch(() => undefined)
          return done
        }
      } catch (e) {
        if (mine === turn) throw e
      } finally {
        if (mine === turn) wish = null
      }
      return latest
    }
    return (latest = run())
  }

  /** The member is out or another one comes in. After it no write of before runs or follows. */
  function halt(): Promise<unknown> {
    turn++
    wish = null
    latest = Promise.resolve(false)
    return line
  }

  /** The phone watches again what is kept here: after a shape that it did not confirm, and after it let go for a
   *  sign-in that failed. */
  async function restore() {
    const mine = turn
    const known = await readArea(api, homeVersion())
    await alone(async () => { if (mine === turn) await give(known) })
  }

  let following = false
  /** The station moved or removed its boundary: a phone that watches it follows. */
  async function follow() {
    // the one that runs looks at the newest version itself
    if (following) return
    following = true
    try {
      let mine: number, version: string | null
      do {
        mine = turn; version = homeVersion()
        if (wish || !get().me || !get().phone?.area.on || !await watchesOther(version)) continue
        const { home } = await readArea(api, version)
        if (version && home?.version !== version) continue
        await alone(async () => {
          await askPhone()
          const other = await watchesOther(version)
          const now = get()
          if (!other || mine !== turn || !ours() || !now.phoneRead || !now.phone?.area.on || version !== homeVersion()) return
          if (home) await give({ home, own: null })
          else await end()
          await askPhone()
        })
      } while (mine !== turn || version !== homeVersion())
    } finally { following = false }
  }

  return {
    /** False = there is no shape yet: the station has none and the member drew none. */
    turnOn: () => change({ on: true }),
    /** The phone then says «available» once more by itself. */
    turnOff: () => change({ on: false }),
    /** Keeps what the member drew, null = back to the station's. Without a boundary of the station the phone also
     *  starts to watch: whoever draws an area then wants it on. */
    save: (own: Area | null) => change(own && !homeVersion() ? { own, on: true } : { own }),
    follow,
    restore,
    halt,
    forget() { void halt(); return alone(forgetArea) },
  }
}
