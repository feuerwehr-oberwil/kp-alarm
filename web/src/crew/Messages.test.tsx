// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ApiError } from '../lib/api'
import type { CrewApi } from './api'
import { CrewContext, type Crew } from './context'
import { keepMessage } from './messageDraft'
import { WriteSheet } from './Messages'
import type { MessageIn } from './types'

const send = vi.fn<(body: MessageIn) => Promise<unknown>>()
const state = { looks: 0 }
const crew = { phone: null, store: { get: () => state, subscribe: () => () => undefined }, api: { send, messageGroups: async () => [{ key: 'nord', name: 'Gruppe Nord', people: 8, kind: 'alarm' }] } as unknown as CrewApi } as unknown as Crew
const open = () => render(<CrewContext value={crew}><WriteSheet onClose={() => undefined} onSent={async () => undefined} /></CrewContext>)
const title = () => screen.getByLabelText<HTMLInputElement>('Titel')
const write = async (words: string) => {
  fireEvent.click(await screen.findByRole('button', { name: /Gruppe Nord/ }))
  fireEvent.change(title(), { target: { value: words } })
}
const go = () => fireEvent.click(screen.getByRole('button', { name: 'Senden' }))
const ids = () => send.mock.calls.map(([body]) => body.operation_id)

beforeEach(() => { keepMessage(null); send.mockReset().mockResolvedValue({ recipients: 8 }) })
afterEach(cleanup)

it('keeps the words when the sheet closes, until they are sent', async () => {
  open()
  await write('Kleiderabgabe')
  cleanup()
  open()
  expect(title().value).toBe('Kleiderabgabe')
  await screen.findByRole('button', { name: /Gruppe Nord/, pressed: true })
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
  await screen.findByRole('button', { name: /Gruppe Nord/, pressed: true })
  go()
  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Senden' }).disabled).toBe(false))
  fireEvent.change(title(), { target: { value: 'Kurs am Montag' } })
  go()
  await waitFor(() => expect(send).toHaveBeenCalledTimes(3))
  const [first, second, third] = ids()
  expect(first).toBeTruthy()
  expect(second).toBe(first)
  expect(third).not.toBe(first)
})
