// Whom an alarm by hand rings, and how an order went.
import { newId } from '../lib/ids'
import type { Wire } from '../lib/wire'
import { adminApi } from './api'

export type Member = Wire<'MemberOut'>

export interface Chosen { groups: readonly string[]; people: readonly string[] }

type Phone = Member['devices'][number]

/** A phone speaks up at each start of the app. After this long without a word its state is old. */
const OLD_MS = 30 * 86_400_000

type PhoneWord = 'ready' | 'withSound' | 'unchecked' | 'silent'
const BEST: readonly PhoneWord[] = ['ready', 'withSound', 'unchecked', 'silent']

/** ⚠️ Without a push token (`registered`) no alarm reaches a phone, whatever it allows. An iPhone that is not
 *  loud rings while its ring switch is on. */
function wordOf({ platform, registered, muted, checks, last_seen_at }: Phone, now: number): PhoneWord {
  const { notifications, battery, loud } = checks
  if (!registered || muted || notifications === false || battery === false || (loud === false && platform !== 'ios')) return 'silent'
  if ([notifications, battery, loud].some((c) => c == null) || now - Date.parse(last_seen_at) > OLD_MS) return 'unchecked'
  return loud ? 'ready' : 'withSound'
}

/** What the list says about a person's phones; the best one counts. */
export function phoneWord(m: Member, now = Date.now()): 'off' | 'muted' | 'invited' | 'noPhone' | PhoneWord {
  if (!m.devices.length) return m.invite_open_until ? 'invited' : 'noPhone'
  if (!m.rings) return 'off'
  if (m.muted) return 'muted'
  const words = m.devices.map((d) => wordOf(d, now))
  return BEST.find((w) => words.includes(w)) ?? 'silent'
}

/** A forecast before the server is asked: the phones that are registered and not muted, and how many
 *  people are left out (no phone, or not switched on for alarms, by the station or by themselves). */
export function reach(members: readonly Member[], chosen: Chosen) {
  const meant = members.filter((m) => chosen.people.includes(m.person_id) || m.groups.some((g) => chosen.groups.includes(g)))
  const on = meant.filter((m) => m.rings && !m.muted)
  const phones = on.map((m) => m.devices.filter((d) => d.registered && !d.muted).length)
  return {
    phones: phones.reduce((a, n) => a + n, 0),
    withoutPhone: phones.filter((n) => n === 0).length,
    off: meant.length - on.length,
  }
}

export type Mode = Wire<'AdminOut'>['mode']
export type OrderText = Omit<Wire<'DispatchIn'>, 'external_ref' | 'expected_mode'>
export type Order = Omit<Wire<'DispatchOut'>, 'alarm_id'>

/** How long the same order counts as a retry; later it is a new alarm that must ring. */
const RETRY_MS = 10 * 60_000
/** So long the page still says that there was a first try. */
const KNOWN_MS = 24 * 3_600_000
const UNANSWERED = 'admin.orders'

interface Tried { ref: string; at: number }
const orderKey = (text: OrderText) => JSON.stringify({ ...text, group_keys: [...text.group_keys ?? []].sort(), person_ids: [...text.person_ids ?? []].sort() })

/** Holds them where the device's storage is full or closed: an alarm goes out all the same. */
let here: Record<string, Tried> = {}

/** The orders without an answer, on the device: a reload must not make a second alarm of one. */
function unanswered(): Record<string, Tried> {
  let kept: Record<string, Tried> = {}
  try { kept = JSON.parse(localStorage.getItem(UNANSWERED) ?? '{}') as Record<string, Tried> } catch { /* `here` has this page's */ }
  return Object.fromEntries(Object.entries({ ...kept, ...here }).filter(([, o]) => Date.now() - o.at < KNOWN_MS))
}
function note(key: string, order: Tried | null) {
  const { [key]: _, ...others } = unanswered()
  here = order ? { ...others, [key]: order } : others
  try {
    if (Object.keys(here).length) localStorage.setItem(UNANSWERED, JSON.stringify(here))
    else localStorage.removeItem(UNANSWERED)
  } catch { /* see `here` */ }
}
const isOld = (order: Tried) => Date.now() - order.at > RETRY_MS

/** This order was tried before and nobody knows how it went, and by now it would ring as a new alarm. */
export function ringsAnew(text: OrderText): boolean {
  const order = unanswered()[orderKey(text)]
  return !!order && isOld(order)
}

const underWay = new Map<string, Promise<Wire<'DispatchOut'>>>()

/** ⚠️ One reference per order until the server answered, also when the sheet was closed or the page loaded again
 *  in between: the same order again rings nobody twice, and one that is still under way is not sent a second time. */
export function sendOrder(text: OrderText, expected_mode: Mode): Promise<Wire<'DispatchOut'>> {
  const key = orderKey(text), running = underWay.get(key)
  if (running) return running
  const before = unanswered()[key]
  const order = before && !isOld(before) ? before : { ref: newId(), at: Date.now() }
  note(key, order)
  const sent = adminApi.ring({ ...text, external_ref: order.ref, expected_mode })
    .then((said) => { note(key, null); return said })
    .finally(() => { underWay.delete(key) })
  underWay.set(key, sent)
  return sent
}

/** Which sentence says how it went; never a plain «sent». `repeated`: it went out before, this is the result of then. */
export function outcomeKey(r: Pick<Order, 'mode' | 'outcome' | 'repeated'>): 'notLive' | 'again' | 'none' | 'partial' | 'all' {
  if (r.mode !== 'live') return 'notLive'
  return r.repeated && r.outcome !== 'none' ? 'again' : r.outcome
}
