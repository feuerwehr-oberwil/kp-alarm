// The member's sign-in as the page keeps it, and the personal link that starts one.

export const CREW_PATH = '/crew'
/** One made-up id per sign-in, the same for every tab: what the page keeps belongs to it (./store). */
export const SIGN_IN = 'crew.signIn'
/** Signed out here, and the station or the phone's part does not know it yet: that is tried again. */
export const ENDING = 'ending'
/** A tab hands in an invite right now: whose session the next request carries is open. */
export const CHANGING = 'changing'

/** The invite in a member's personal link, typed or scanned; null = no such link. */
export const inviteIn = (text: string) => /\/crew#([\w-]{20,})\s*$/.exec(text)?.[1] ?? null
export const personalLink = (invite: string) => `${location.origin}${CREW_PATH}#${invite}`

export const signInMark = () => localStorage.getItem(SIGN_IN)
export function setSignInMark(mark: string | null) {
  if (mark) localStorage.setItem(SIGN_IN, mark)
  else localStorage.removeItem(SIGN_IN)
}
export const isMemberPhone = () => ![null, ENDING, CHANGING].includes(signInMark())

let invite = ''
const waitsForInvite = new Set<() => void>()
/** The invite of the personal link somebody opened, '' = none (any more). */
export const incomingInvite = () => invite
export function setInvite(next: string) {
  invite = next
  waitsForInvite.forEach((l) => l())
}
/** ⚠️ Before the first render, and when a link opens in this tab: the invite leaves the address, so that no
 *  history, log or shared address has it. Only this page's memory does. */
export function takeInvite() {
  if (location.pathname !== CREW_PATH || location.hash.length < 2) return
  const taken = location.hash.slice(1)
  history.replaceState(null, '', CREW_PATH)
  setInvite(taken)
}
export function onInvite(listener: () => void) {
  waitsForInvite.add(listener)
  window.addEventListener('hashchange', takeInvite)
  return () => { waitsForInvite.delete(listener); window.removeEventListener('hashchange', takeInvite) }
}
