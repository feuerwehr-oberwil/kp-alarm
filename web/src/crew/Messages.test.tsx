// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ApiError } from '../lib/api'
import type { CrewApi } from './api'
import { CrewContext, type Crew } from './context'
import { keepMessage } from './messageDraft'
import { WriteSheet } from './Messages'
import { SIGN_IN } from './start'
import type { MessageIn } from './types'

const closes = vi.fn()
const send = vi.fn<(body: MessageIn) => Promise<unknown>>()
const NORD = { key: 'nord', name: 'Gruppe Nord', people: 8, kind: 'alarm' }, SUED = { key: 'sued', name: 'Gruppe Süd', people: 6, kind: 'alarm' }
let groups = [NORD]
const state = { looks: 0 }
const crew = { phone: null, store: { get: () => state, subscribe: () => () => undefined }, api: { send, messageGroups: async () => groups } as unknown as CrewApi } as unknown as Crew
const open = () => render(<CrewContext value={crew}><WriteSheet onClose={closes} onSent={async () => undefined} /></CrewContext>)
const title = () => screen.getByLabelText<HTMLInputElement>('Titel')
const unfold = () => fireEvent.click(screen.getByRole('button', { name: /^An / }))
const write = async (words: string) => {
  if (!screen.queryByRole('group', { name: 'An' })) unfold()
  fireEvent.click(await screen.findByRole('button', { name: 'Gruppe Nord · 8' }))
  fireEvent.change(title(), { target: { value: words } })
}
const go = () => fireEvent.click(screen.getByRole('button', { name: 'Senden' }))
const ids = () => send.mock.calls.map(([body]) => body.operation_id)

beforeEach(() => { localStorage.clear(); keepMessage(null); groups = [NORD]; send.mockReset().mockResolvedValue({ recipients: 8 }) })
afterEach(cleanup)

it('keeps the words when the sheet closes, until they are sent', async () => {
  open()
  await write('Kleiderabgabe')
  cleanup()
  open()
  expect(title().value).toBe('Kleiderabgabe')
  await screen.findByRole('button', { name: /^An .*Gruppe Nord$/ })
  go()
  await waitFor(() => expect(send).toHaveBeenCalledOnce())
  await waitFor(() => { cleanup(); open(); expect(title().value).toBe('') })
})

it('sends the same words again under the same id after a lost answer, and other words under another', async () => {
  send.mockRejectedValue(new ApiError(0, ''))
  open()
  await write('Kurs')
  go()
  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Senden' }).disabled).toBe(false))
  cleanup()
  open()
  await screen.findByRole('button', { name: /^An .*Gruppe Nord$/ })
  go()
  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Senden' }).disabled).toBe(false))
  fireEvent.change(title(), { target: { value: 'Kurs am Montag' } })
  go()
  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Senden' }).disabled).toBe(false))
  // emptied, closed, and written once more
  fireEvent.change(title(), { target: { value: '' } })
  unfold()
  fireEvent.click(screen.getByRole('button', { name: 'Gruppe Nord · 8' }))
  cleanup()
  open()
  await write('Kurs')
  go()
  await waitFor(() => expect(send).toHaveBeenCalledTimes(4))
  const [first, second, third, fourth] = ids()
  expect(first).toBeTruthy()
  expect([second, fourth]).toEqual([first, first])
  expect(third).not.toBe(first)
})

it('keeps what somebody wrote while the words before were on their way', async () => {
  let arrives = (_: unknown) => {}
  send.mockReturnValue(new Promise((done) => { arrives = done }))
  open()
  await write('Kurs')
  go()
  await waitFor(() => expect(send).toHaveBeenCalledOnce())
  cleanup()
  open()
  fireEvent.change(title(), { target: { value: 'Kurs am Montag' } })
  closes.mockClear()
  await act(async () => arrives({ recipients: 8 }))
  expect(closes).not.toHaveBeenCalled()
  cleanup()
  open()
  expect(title().value).toBe('Kurs am Montag')
})

it('shows and keeps nothing for another sign-in', async () => {
  localStorage.setItem(SIGN_IN, 'eva')
  open()
  await write('Kurs')
  localStorage.setItem(SIGN_IN, 'max')
  fireEvent.change(title(), { target: { value: 'Kurs am Montag' } })
  cleanup()
  open()
  expect(title().value).toBe('')
})

it('asks the same groups again after a lost answer, and lets a gone one go once the station says no', async () => {
  groups = [NORD, SUED]
  send.mockRejectedValueOnce(new ApiError(0, '')).mockRejectedValueOnce(new ApiError(422, ''))
  open()
  fireEvent.click(await screen.findByRole('button', { name: /Gruppe Süd/ }))
  await write('Kurs')
  const enabled = () => waitFor(() => expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Senden' }).disabled).toBe(false))
  go()
  await enabled()
  cleanup()
  groups = [NORD]
  open()
  await screen.findByRole('button', { name: /^An .*Gruppe Nord$/ })
  go()
  await enabled()
  go()
  await waitFor(() => expect(send).toHaveBeenCalledTimes(3))
  expect(send.mock.calls.map(([body]) => body.group_keys)).toEqual([['sued', 'nord'], ['sued', 'nord'], ['nord']])
  const [first, second, third] = ids()
  expect([second === first, third === first]).toEqual([true, false])
})
