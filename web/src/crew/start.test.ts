// @vitest-environment jsdom
import { afterEach, expect, it } from 'vitest'
import { CHANGING, ENDING, incomingInvite, inviteIn, isMemberPhone, setSignInMark, takeInvite } from './start'

afterEach(() => setSignInMark(null))

it('finds the invite in a personal link, and in nothing else', () => {
  const secret = 'Ab3-_'.repeat(8)
  expect(inviteIn(` https://alarm.beispiel.ch/crew#${secret}\n`)).toBe(secret)
  for (const text of ['', 'alarm.beispiel.ch', 'https://alarm.beispiel.ch/crew', `https://alarm.beispiel.ch/l/${secret}`]) expect(inviteIn(text), text).toBeNull()
})

it('is no member\'s phone while a sign-in or a sign-out is under way', () => {
  for (const mark of [ENDING, CHANGING]) { setSignInMark(mark); expect(isMemberPhone(), mark).toBe(false) }
})

it('takes the invite out of the address and keeps it for the page', () => {
  history.replaceState(null, '', '/crew#geheim')
  takeInvite()
  expect([location.pathname, location.hash, incomingInvite()]).toEqual(['/crew', '', 'geheim'])
  history.replaceState(null, '', '/karte#stelle')
  takeInvite()
  expect([location.hash, incomingInvite()]).toEqual(['#stelle', 'geheim'])
})
