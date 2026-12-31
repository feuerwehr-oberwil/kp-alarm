// The member's own switch for this phone. Off always has an end: after it the phone rings again by itself.
import { crewText } from '../config/copy'
import { fillTemplate } from '../lib/format'
import type { CrewPhoneState } from '../lib/native/crewPhone'
import { attempt, type Crew } from './context'
import { when } from './words'

const HOUR = 3_600_000
const WEEK = 7 * 24 * HOUR

/** 08:00 after this night; before 04:00 the night is still the one of the day before. */
function morning(now: number): number {
  const at = new Date(now)
  if (at.getHours() >= 4) at.setDate(at.getDate() + 1)
  return at.setHours(8, 0, 0, 0)
}

/** What a member can choose, by the phone's clock. ⚠️ Two weeks is the limit of the phone and the station too. */
export const silences = (now: number) => {
  const C = crewText().settings
  return [
    { title: C.ringOffHours, until: now + 2 * HOUR },
    { title: C.ringOffMorning, until: morning(now), fixed: true },
    { title: C.ringOffWeek, until: now + WEEK },
    { title: C.ringOffWeeks, until: now + 2 * WEEK },
  ]
}

/** `until` in ms since 1970; null = it rings again. False when the phone did not take it. */
export const silence = ({ phone, store }: Crew, until: number | null) => attempt(async () => {
  if (!phone) return
  store.setPhone(await phone.setMuted(until === null ? { muted: false } : { muted: true, until }))
  await store.refresh()
})

/** The choice of `silences` with this index, from a list made at `seen`: a duration counts from now, «morgen» stays the one that stood there. */
export function choose(crew: Crew, choice: number, seen: number) {
  const now = Date.now(), before = silences(seen)[choice]
  return silence(crew, before.fixed && before.until > now ? before.until : silences(now)[choice].until)
}

/** `template` with the end of the silence as `{when}`. */
export const withEnd = (template: string, phone: CrewPhoneState, now: number) =>
  fillTemplate(template, { when: when(new Date(phone.mutedUntil ?? now).toISOString(), now) })
