// Whether this phone would ring, and if not, why – the pill on «Meine Seite» and the card under it.
import type { IconId } from '../lib/icons'
import type { CrewCheck, CrewExtraCheck, CrewPhoneState, CrewUnknown } from '../lib/native/crewPhone'
import type { CrewState } from './store'

/** What the phone must allow, in the order the set-up asks for it. */
const CHECKS: { id: CrewCheck | CrewExtraCheck; icon: IconId; unknown?: false }[] = [
  { id: 'notifications', icon: 'bell' }, { id: 'loud', icon: 'speaker' }, { id: 'time_sensitive', icon: 'clock' }, { id: 'battery', icon: 'battery' }, { id: 'unused', icon: 'device' }, { id: 'location', icon: 'locate' },
]
/** Those that this phone has: an iPhone has no switch for the background, and an older app does not know every one. */
export const checksOf = (phone: CrewPhoneState, iphone: boolean) => CHECKS.filter(({ id }) => phone.checks[id] !== undefined && !(iphone && id === 'battery'))

/** What the set-up must ask, because this phone cannot tell it. */
export const unknownOf = (phone: CrewPhoneState, iphone: boolean): { id: CrewUnknown; icon: IconId; unknown: true }[] =>
  iphone ? [{ id: 'watch', icon: 'clock', unknown: true }] : phone.samsung ? [{ id: 'samsung', icon: 'battery', unknown: true }] : phone.xiaomi ? [{ id: 'xiaomi', icon: 'battery', unknown: true }] : []

export type PhoneReady =
  | { is: 'rings' }
  /** all is in order, but no alarm ever came to it: only a test proves that it rings */
  | { is: 'untested' }
  | { is: 'browser' }
  /** the station has not switched this member on */
  | { is: 'notListed' }
  /** the member switched the alarms off on this phone: it comes before every other reason */
  | { is: 'muted'; phone: CrewPhoneState }
  /** nothing speaks against it, but the phone or the station did not confirm it lately */
  | { is: 'unchecked' }
  /** an iPhone that rings while its ring switch is on */
  | { is: 'withSound' }
  | { is: 'silent'; checks: CrewCheck[]; registered: boolean }

/** The location is not among them: without it the phone rings all the same. */
const NEEDED: CrewCheck[] = ['notifications', 'loud', 'battery']

/** The page asks each minute, so an older word of the station means that it was not asked. */
const OLD_MS = 5 * 60_000

/** ⚠️ Never «klingelt» on a guess: that needs the word of the phone and of the station, both fresh. */
export function phoneReady({ me, phone, phoneRead, reached, at, now }: Pick<CrewState, 'me' | 'phone' | 'phoneRead' | 'reached' | 'at' | 'now'>, inApp: boolean, iphone: boolean): PhoneReady {
  if (!inApp) return { is: 'browser' }
  if (!me || !phone) return { is: 'unchecked' }
  if (phone.muted) return { is: 'muted', phone }
  const missing = NEEDED.filter((c) => !phone.checks[c])
  // the station's word counts too: Google or Apple may have ended the push token since
  const known = me.devices.find((d) => d.id === phone.deviceId)
  const registered = phone.registered && known?.registered !== false
  const checks = missing.filter((c) => !(iphone && c === 'loud'))
  if (checks.length || !registered) return { is: 'silent', checks, registered }
  if (!me.rings) return { is: 'notListed' }
  if (!known || !phoneRead || !reached || now - at > OLD_MS) return { is: 'unchecked' }
  return { is: missing.length ? 'withSound' : known.last_rang_at === null ? 'untested' : 'rings' }
}
