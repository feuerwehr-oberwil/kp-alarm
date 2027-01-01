// One alarm out of its two sources: what the phone received (there at once, without the station) and
// what the station says (who comes, and what another phone of this member answered).
import type { AnswerTo, CrewAnswer, CrewPhoneAlarm } from '../lib/native/crewPhone'
import type { AlarmGroup, ServerAlarm } from './types'

/** An answer given in a browser that the station has not taken yet. The phone app has a queue of its own. */
/** What the member had before them: the words, and whether as a test. An entry of an older page has neither. */
export interface PendingAnswer extends Partial<AnswerTo> { alarmId: string; answer: CrewAnswer; at: string }

export interface CrewAlarm {
  id: string
  /** of the station's word, null = it has not told yet: whoever ends the alarm names what they saw */
  rev: number | null
  test: boolean
  title: string
  address: string
  text: string
  groups: string[]
  place: [number, number] | null
  /** the source's time, to show and to sort by; its clock may be wrong */
  at: string
  /** the station ended it */
  closed: boolean
  /** ms; after it nobody waits for an answer. 0 = the station says that it is over */
  openUntil: number
  /** false: this officer ordered it and did not get it, so it asks nothing from them */
  mine: boolean
  answer: CrewAnswer | null
  /** of the newest word about it, from the station or a push */
  latest: number
  /** the station has the answer that stands here, or does not know the alarm */
  canPutAway: boolean
  /** the member put it away from «Meine Seite», and it did not change since */
  away: boolean
  /** the answer is on this phone only */
  unsent: boolean
  /** the station did not take the last answer given here; `answer` is what it has instead */
  refused: boolean
  /** this phone's own receipt, null = the push did not reach it */
  received: { rang: boolean; at: string } | null
  /** null = the station has not told yet */
  counts: ServerAlarm['counts'] | null
  /** names, for an officer only */
  coming: string[] | null
  /** for an officer only */
  alarmGroups: AlarmGroup[] | null
  /** key of the group to call next: a hint by the station's own rule, null = none */
  nextGroup: string | null
  /** of an alarm by hand, for an officer only */
  delivery: ServerAlarm['delivery'] | null
}

/** As long as the station waits for an answer when nobody ends the alarm. The page needs it only without the station's word of now. */
const OPEN_MS = { alarm: 6 * 3_600_000, test: 10 * 60_000 }

export const isOpen = (a: CrewAlarm, now: number) => !a.closed && now < a.openUntil

/** The alarm that must be on the screen: open and without an answer, the newest first. */
export const asking = (alarms: readonly CrewAlarm[], now: number) => alarms.filter((a) => isOpen(a, now) && a.mine && !a.answer)

/** How an alarm was when the member put it away. ⚠️ An answer from another phone changes `answer` and not `latest`. */
export type Seen = Pick<CrewAlarm, 'latest' | 'answer'>
/** What the member put away, by id; null = brought back. */
export type PutAway = Readonly<Record<string, Seen | null>>

/** So long after its push an alarm may still be on its way into the station's list. */
const ON_ITS_WAY_MS = 10 * 60_000

/** So many answered alarms stand as one card. */
const JOIN_FROM = 3

/** The running alarms that ask nothing from the member: with an answer, or only ordered by them. ⚠️ One whose answer the station does not have yet always has its own card. A heard
 *  test has nothing more to say. */
export function answered(alarms: readonly CrewAlarm[], now: number): { single: CrewAlarm[]; joined: CrewAlarm[] } {
  const all = alarms.filter((a) => isOpen(a, now) && (a.answer || !a.mine) && !a.test && !a.away)
  const sent = all.filter((a) => !a.unsent)
  return sent.length < JOIN_FROM ? { single: all, joined: [] } : { single: all.filter((a) => a.unsent), joined: sent }
}

/** What the station said last, and when: its alarms, and the ids of those that still wait for an answer. */
export interface StationWord { alarms: readonly ServerAlarm[]; open: ReadonlySet<string>; at: number }

/** Newest first. ⚠️ Whether an alarm is open is the station's word, never reckoned from the source's time. `waiting`: the phone still holds answers the station has not taken. `refused`: ids of
 *  alarms whose last answer from here it will never take. `putAway`: an alarm that changed since is back. */
export function mergeAlarms(station: StationWord, phone: readonly CrewPhoneAlarm[], pending: readonly PendingAnswer[], waiting: boolean, refused: readonly string[] = [], putAway: PutAway = {}): CrewAlarm[] {
  const one = (s: ServerAlarm | undefined, p: CrewPhoneAlarm | undefined): CrewAlarm | null => {
    // ⚠️ the texts and the end come from the higher `rev`: a push may be ahead of the station or behind it
    const ahead = !!p && (!s || p.rev > s.rev)
    const text = ahead ? p : s
    if (!text) return null
    // an alarm never turns into a test: whoever says it is real, the station or the phone, knows more
    const test = s?.kind !== 'alarm' && p?.kind !== 'alarm' && (s ?? p)?.kind === 'test'
    // ⚠️ «Gehört» for the test is no answer to the real alarm, whoever still has it
    const given = pending.find((a) => a.alarmId === text.id && (test || !a.test))?.answer
    const no = !given && (!!p?.refused || refused.includes(text.id))
    const own = no || (!test && p?.kind === 'test' && p.answer_test !== false) ? undefined : p?.answer
    const theirs = !test && s?.kind === 'test' ? null : s?.my_answer
    const kept = given ?? (waiting && own !== theirs ? own : undefined)
    // the last word counts so long when the station is out of reach since
    const from = s && (station.open.has(s.id) || (s.mine === false && s.open)) ? station.at : ahead ? Date.parse(p.received_at) : null
    const answer = kept ?? theirs ?? own ?? null, latest = Math.max(s?.rev ?? 0, p?.rev ?? 0)
    // an alarm of another station or of a practice: its answer waits for ever
    const unknown = !s && !!p && !station.open.has(p.id) && station.at > Date.parse(p.received_at) + ON_ITS_WAY_MS
    // ⚠️ the station's own word: the phone may not have said yet that its answer still waits
    const canPutAway = !!answer && (theirs === answer || unknown)
    const seen = putAway[text.id]
    return {
      id: text.id,
      rev: s?.rev ?? null,
      test,
      openUntil: from === null ? 0 : from + OPEN_MS[test ? 'test' : 'alarm'],
      title: text.title, address: text.address, text: text.text,
      groups: s?.groups ?? (p?.group ? [p.group] : []),
      place: text.lat !== null && text.lng !== null ? [text.lng, text.lat] : null,
      at: s?.dispatched_at ?? p?.received_at ?? '',
      closed: ahead ? p.kind === 'ended' : !!s?.closed_at,
      mine: s?.mine ?? true,
      answer,
      latest,
      canPutAway,
      away: canPutAway && !!seen && seen.answer === answer && seen.latest >= latest,
      unsent: !!kept,
      refused: no,
      received: p ? { rang: p.rang, at: p.received_at } : null,
      counts: s?.counts ?? null,
      coming: s?.coming ?? null,
      alarmGroups: s?.alarm_groups ?? null,
      nextGroup: s?.next_group ?? null,
      delivery: s?.delivery ?? null,
    }
  }
  const ids = new Set([...station.alarms, ...phone].map((a) => a.id))
  return [...ids].flatMap((id) => one(station.alarms.find((a) => a.id === id), phone.find((a) => a.id === id)) ?? [])
    .sort((a, b) => Date.parse(b.at) - Date.parse(a.at))
}
