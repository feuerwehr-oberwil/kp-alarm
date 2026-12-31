// Whom an alarm by hand rings, and how an order went. For the admin page and the officers' form.
import { ApiError } from '../lib/api'
import { newId } from '../lib/ids'
import type { Wire } from '../lib/wire'

/** Somebody the form can alarm. */
export type Candidate = Wire<'TargetPerson'>

export interface Chosen { groups: readonly string[]; people: readonly string[]; available_only?: boolean }

/** A forecast before the server is asked: the phones that ring, how many people are left out because they have no
 *  phone or are not switched on for alarms (by the station or by themselves), and how many as away. ⚠️ Whom the order
 *  names is never left out as away. */
export function reach(all: readonly Candidate[], chosen: Chosen) {
  const meant = all.filter((m) => chosen.people.includes(m.person_id) || m.groups.some((g) => chosen.groups.includes(g)))
  const away = meant.filter((m) => chosen.available_only && !m.available && !chosen.people.includes(m.person_id))
  const called = meant.filter((m) => !away.includes(m))
  const on = called.filter((m) => m.rings)
  return {
    phones: on.reduce((n, m) => n + m.phones, 0),
    withoutPhone: on.filter((m) => !m.phones).length,
    off: called.length - on.length,
    away: away.filter((m) => m.rings).length,
  }
}

export type Mode = Wire<'DispatchIn'>['expected_mode']
export type OrderText = Omit<Wire<'DispatchIn'>, 'external_ref' | 'expected_mode'>
export type Order = Omit<Wire<'DispatchOut'>, 'alarm_id'>
export type Post = (body: Wire<'DispatchIn'>) => Promise<Wire<'DispatchOut'>>

export interface Draft { to: readonly string[]; people: readonly string[]; availableOnly: boolean; title: string; address: string; note: string }
/** How long a form that was closed before it was sent keeps its words. */
const DRAFT_MS = 10 * 60_000
/** Only in this page's memory. */
const drafts: { alarm?: Draft & { at: number }; test?: Draft & { at: number } } = {}
export function keptDraft(slot: 'alarm' | 'test'): Draft | null {
  const kept = drafts[slot]
  if (!kept || Date.now() - kept.at >= DRAFT_MS) return null
  const { at: _, ...draft } = kept
  return draft
}
export function keepDraft(slot: 'alarm' | 'test', draft: Draft | null) {
  if (draft) drafts[slot] = { ...draft, at: Date.now() }
  else delete drafts[slot]
}

/** How long the same order counts as a retry; later it is a new alarm that must ring. */
const RETRY_MS = 10 * 60_000
/** So long the page still says that there was a first try. */
const KNOWN_MS = 24 * 3_600_000
const UNANSWERED = 'admin.orders'

/** `refused`: the server knew nothing of it and sent nothing the last time it answered */
interface Tried { ref: string; at: number; refused?: true }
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

/** This order was tried within the last minutes and nobody knows how it went: to send it again asks for that first try. */
export function asksAgain(text: OrderText): boolean {
  const order = unanswered()[orderKey(text)]
  return !!order && !order.refused && !isOld(order)
}

const underWay = new Map<string, Promise<Wire<'DispatchOut'>>>()

/** ⚠️ One reference per order until the server answered, also when the sheet was closed or the page loaded again
 *  in between: the same order again rings nobody twice, and one that is still under way is not sent a second time. */
export function sendOrder(post: Post, text: OrderText, expected_mode: Mode): Promise<Wire<'DispatchOut'>> {
  const key = orderKey(text), running = underWay.get(key)
  if (running) return running
  const before = unanswered()[key]
  const order = before && !isOld(before) ? { ref: before.ref, at: before.at } : { ref: newId(), at: Date.now() }
  note(key, order)
  const sent = post({ ...text, external_ref: order.ref, expected_mode })
    .then((said) => { note(key, null); return said }, (e: unknown) => {
      // the server looked for this reference first: nothing was ever sent under it
      if (e instanceof ApiError && e.code === 'nobody_available') note(key, null)
      if (e instanceof ApiError && e.code === 'crew_sender_mode') note(key, { ...order, refused: true })
      throw e
    })
    .finally(() => { underWay.delete(key) })
  underWay.set(key, sent)
  return sent
}

/** Which sentence says how it went; never a plain «sent». `repeated`: it went out before, this is the result of then. */
export function outcomeKey(r: Pick<Order, 'mode' | 'outcome' | 'repeated'>): 'notLive' | 'again' | 'none' | 'partial' | 'all' {
  if (r.mode !== 'live') return 'notLive'
  return r.repeated && r.outcome !== 'none' ? 'again' : r.outcome
}

/** For the end of a sign-in: the next member on this phone reads nothing of it. */
export function forgetOrders() {
  keepDraft('alarm', null)
  keepDraft('test', null)
  here = {}
  try { localStorage.removeItem(UNANSWERED) } catch { /* nothing is kept there */ }
}
