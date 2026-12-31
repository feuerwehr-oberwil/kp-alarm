// The way of an alarm in four steps – people, intake, phones, answers – and which of them is weak.
import { crewText } from '../config/copy'
import { fillTemplate, formatDate, formatTime } from '../lib/format'
import type { Wire } from '../lib/wire'
import type { AdminData, Member } from './state'
import { adminText } from './text'

export type StepId = 'people' | 'intake' | 'phones' | 'answers'
export interface Step {
  id: StepId
  weak: boolean
  /** nothing went through it yet, so nobody knows */
  unproved?: boolean
  /** the state in a word or two */
  state: string
  big: string
  unit: string
  lines: [string, string | number][]
  /** the button of a weak step */
  action?: string
}

export const FILES = ['roster', 'groups', 'contacts', 'agenda'] as const
export type FileKind = (typeof FILES)[number]
/** The station's files are read about every hour. A day without them is a fault. */
const STALE_MS = 24 * 3_600_000

export const isToday = (at: string, now: number) => new Date(at).toDateString() === new Date(now).toDateString()
/** «vor 6 min», «heute 14:32», «19.12.» */
export function ago(at: string | null, now: number): string {
  const C = adminText().overview
  if (!at) return C.never
  const minutes = Math.floor((now - Date.parse(at)) / 60_000)
  if (minutes < 1) return C.now
  if (minutes < 60) return fillTemplate(C.minutes, { n: minutes })
  return isToday(at, now) ? fillTemplate(C.today, { time: formatTime(new Date(at)) }) : formatDate(new Date(at), { day: '2-digit', month: '2-digit' })
}
export const sourceName = (name: string) => name.charAt(0).toUpperCase() + name.slice(1)
/** `origin` of an alarm that nobody's system sent */
export const BY_HAND = 'by_hand'
export const originName = (origin: string) => (origin === BY_HAND ? adminText().alarms.byHand : sourceName(origin))

/** Why a file, or the index of all, was not taken; undefined = nothing is wrong. */
export function problemText({ code, numbers, group, reason }: Wire<'ReadProblem'>): string | undefined {
  const C = adminText().connections.problem
  if (!code) return reason ?? undefined
  // a server that is newer than this page
  const sentence: string | undefined = C[code === 'unreadable' && numbers?.status ? 'unreadableStatus' : code]
  return sentence ? fillTemplate(sentence, { ...numbers, group: group ?? '', reason: reason ?? '' }) : reason ?? code
}

/** What the list says about a person's phones; the best one counts. */
export function phoneWord(m: Member) {
  if (!m.phone_state) return m.invite_open_until ? 'invited' : 'noPhone'
  return !m.rings ? 'off' : m.muted ? 'muted' : m.phone_state
}

/** An alarm would be heard, on an iPhone perhaps only with the sound on. */
export const isReached = (m: Member) => ['ready', 'shown_only'].includes(phoneWord(m))

type Phone = Member['devices'][number]
const NEEDED = { ios: ['notifications'], android: ['notifications', 'loud', 'battery'], web: [] } as const
/** What the member has to switch on, in the words of their own page. */
export function phoneLacks({ platform, checks, registered }: Phone): string[] {
  const C = crewText().phone
  return [...NEEDED[platform].filter((c) => checks[c] === false).map((c) => C.checks[c]), ...(registered ? [] : [C.registering])]
}
/** The state of one phone, and the reason where it does not ring. */
export function phoneSays(phone: Phone, now: number): string {
  const C = adminText().people, lacks = phoneLacks(phone), { state = 'unknown' } = phone
  if (state !== 'silent' && state !== 'unknown') return C[state]
  if (phone.muted) return C.muted
  if (lacks.length) return fillTemplate(crewText().phone.silentText, { what: lacks.join(', ') })
  if (state === 'silent') return C.missed
  return NEEDED[phone.platform].some((c) => phone.checks[c] == null) ? C.unknown : fillTemplate(C.unheardSince, { when: ago(phone.last_seen_at, now) })
}

function people({ people: all, overview: { people: door } }: AdminData, now: number): Step {
  const T = adminText(), C = T.overview.people
  const files = FILES.flatMap((kind) => (door.files[kind] ? [{ kind, ...door.files[kind] }] : []))
  const held = files.filter((f) => f.state === 'held')
  const unclear = files.reduce((n, f) => n + (f.unclear ?? 0), 0)
  const stale = door.configured && (!door.last_success || now - Date.parse(door.last_success) > STALE_MS)
  const problem = !door.configured ? C.none
    : held.length ? (held.length === 1 ? C.held : fillTemplate(C.heldMore, { n: held.length }))
    : files.some((f) => f.state === 'refused') ? C.refused
    : stale ? fillTemplate(C.stale, { when: ago(door.last_success, now) })
    : !all.length ? C.empty
    : unclear ? fillTemplate(C.unclear, { n: unclear }) : null
  return {
    id: 'people', weak: !!problem, state: problem ?? T.overview.ready, big: String(all.length), unit: C.unit,
    lines: files.map((f) => [T.people.fileKind[f.kind], f.state === 'applied' || f.state === 'unchanged' ? ago(door.last_success, now) : T.people.fileState[f.state]]),
    action: held.length === 1 ? fillTemplate(C.check, { file: T.people.fileKind[held[0].kind] }) : C.look,
  }
}

function intake({ alarms, overview: { sources, last_alarm: last } }: AdminData, now: number): Step {
  const T = adminText().overview, C = T.intake
  const today = last && isToday(last.dispatched_at, now)
  const unproved = sources.length > 0 && sources.every((s) => !s.last_at)
  return {
    id: 'intake', weak: !sources.length, unproved, state: !sources.length ? C.none : unproved ? C.unproved : T.ready,
    big: !last ? '–' : today ? formatTime(new Date(last.dispatched_at)) : ago(last.dispatched_at, now), unit: !last ? C.unitNone : today ? C.unitToday : C.unit,
    lines: [...sources.map((s): [string, string] => [sourceName(s.name), ago(s.last_at, now)]), [originName(BY_HAND), ago(alarms.find((a) => a.origin === BY_HAND)?.dispatched_at ?? null, now)]],
    action: T.people.look,
  }
}

function phones({ me, people: all, overview: { last_push: push } }: AdminData): Step {
  const T = adminText(), C = T.overview.phones
  const words = all.map(phoneWord)
  const count = (...which: (typeof words)[number][]) => words.filter((w) => which.includes(w)).length
  const reached = count('ready', 'shown_only'), without = all.length - reached
  // «timeout» and «failed» are of the way to Google; a dead token is one phone's own matter
  const broken = push?.outcome === 'failed' || push?.outcome === 'timeout'
  const problem = me.mode !== 'live' ? T.shell.mode[me.mode] : broken ? C.failed : without ? fillTemplate(C.without, { n: without }) : null
  const some = (word: string, n: number): [string, number][] => (n ? [[word, n]] : [])
  return {
    id: 'phones', weak: !!problem, state: problem ?? T.overview.ready, big: String(reached), unit: fillTemplate(C.unit, { total: all.length }),
    lines: [[C.invited, count('invited')], [C.silent, count('silent')], [C.off, count('off', 'muted')], ...some(C.unchecked, count('unknown')), ...some(C.noPhone, count('noPhone'))],
    action: broken && me.mode === 'live' ? T.overview.people.look : without ? fillTemplate(C.look, { n: without }) : undefined,
  }
}

function answers({ overview: { last_alarm: last } }: AdminData): Step {
  const T = adminText().overview, C = T.answers
  const seconds = last?.first_answer_at ? Math.max(0, Math.round((Date.parse(last.first_answer_at) - Date.parse(last.dispatched_at)) / 1000)) : null
  // it went to phones, and not one of them said that it came
  const unheard = last?.mode === 'live' && last.phones > 0 && !last.received && seconds === null
  return {
    id: 'answers', weak: unheard, unproved: !unheard && seconds === null, state: unheard ? C.unheard : !last ? T.intake.unitNone : seconds === null ? C.unitNone : T.ready,
    big: seconds === null ? '–' : seconds < 100 ? fillTemplate(C.seconds, { n: seconds }) : fillTemplate(C.minutes, { n: Math.round(seconds / 60) }), unit: seconds === null ? C.unitNone : C.unit,
    lines: last ? [[C.coming, last.counts.coming], [C.notComing, last.counts.not_coming], [C.open, last.counts.open]] : [],
    action: T.people.look,
  }
}

export const wayOf = (data: AdminData): Step[] => [people(data, data.at), intake(data, data.at), phones(data), answers(data)]
export type LastAlarm = Wire<'StationAlarm'>

/** How many come, for one and for many. */
export const comeText = (n: number) => (n === 1 ? adminText().overview.comeOne : fillTemplate(adminText().overview.come, { n }))
