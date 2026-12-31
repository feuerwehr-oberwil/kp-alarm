// The words of an alarm by hand, before and after it went out.
import { crewText } from '../config/copy'
import { fillTemplate } from '../lib/format'
import type { Mode } from './ring'

export const phoneCount = (n: number) => (n === 1 ? crewText().ring.phoneOne : fillTemplate(crewText().ring.phones, { n }))

/** Who does not hear it: without a phone, not switched on, and left out as away. */
export function leftOut(without: number, off: number, away = 0) {
  const C = crewText().ring
  return [without > 0 && fillTemplate(C.without, { n: without }), off > 0 && fillTemplate(C.off, { n: off }), away > 0 && fillTemplate(C.away, { n: away })].filter(Boolean).join(' · ')
}

/** What to say before the order, so that nobody trusts a trial. */
export const silence = (mode: Mode) => (mode === 'live' ? '' : mode === 'off' ? crewText().ring.senderOff : crewText().ring.notLive)
