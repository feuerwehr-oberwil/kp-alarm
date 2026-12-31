// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { handOver } from '../lib/download'
import type { CrewPhonePlugin } from '../lib/native/crewPhone'
import { confirmDialog } from '../lib/ui'
import type { CrewApi } from './api'
import { CrewContext, type Crew } from './context'
import { addToCalendar, CalendarRow } from './OwnCalendar'
import type { CrewEvent } from './types'

vi.mock('../lib/ui', async (original) => ({ ...await original<typeof import('../lib/ui')>(), confirmDialog: vi.fn(async () => false) }))
vi.mock('../lib/download', () => ({ handOver: vi.fn(async () => undefined) }))

const newCalendar = vi.fn(async () => ({ url: 'https://station.example/api/crew/calendar/geheim.ics' }))
const eventsFile = vi.fn(async () => new Blob())
const api = { newCalendar, eventsFile } as unknown as CrewApi
const copied = vi.fn(async () => undefined)
const show = (has_calendar: boolean) => {
  const state = { me: { has_calendar } }
  render(<CrewContext value={{ api, state, phone: null, store: { get: () => state, subscribe: () => () => undefined, refresh: async () => undefined } } as unknown as Crew}><CalendarRow /></CrewContext>)
  fireEvent.click(screen.getByRole('button', { name: /In meinen Kalender/ }))
}
const tap = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

beforeEach(() => { vi.clearAllMocks(); Object.defineProperty(navigator, 'clipboard', { value: { writeText: copied }, configurable: true }) })
afterEach(cleanup)

it('makes one address and copies the same one again', async () => {
  show(false)
  tap('Adresse kopieren')
  await screen.findByText(/geheim\.ics/)
  await waitFor(() => expect(copied).toHaveBeenCalledOnce())
  tap('Adresse kopieren')
  await waitFor(() => expect(copied).toHaveBeenCalledTimes(2))
  expect(newCalendar).toHaveBeenCalledOnce()
})

it('ends no address that is in use without a word', async () => {
  show(true)
  tap('Adresse kopieren')
  await waitFor(() => expect(confirmDialog).toHaveBeenCalled())
  expect(newCalendar).not.toHaveBeenCalled()
})

it('gives a Termin to the calendar of the phone, and as a file where none opens', async () => {
  const event = { uid: 'e1', title: 'Übung', place: 'Lindenweg 4', note: 'Fahrerin', text: 'Tenue Brandschutz', start: '2030-01-08T19:00:00+01:00', end: '2030-01-08T21:00:00+01:00', all_day: false, cancelled: false, attachments: [] } satisfies CrewEvent
  const addEvent = vi.fn<CrewPhonePlugin['addEvent']>(async () => undefined)
  const phone = { addEvent } as unknown as CrewPhonePlugin
  await addToCalendar({ api, phone }, event)
  expect(addEvent).toHaveBeenCalledWith({ title: 'Übung', place: 'Lindenweg 4', notes: 'Fahrerin\n\nTenue Brandschutz', start: 1894125600000, end: 1894132800000, allDay: false })
  expect(handOver).not.toHaveBeenCalled()
  addEvent.mockRejectedValue(new Error('No calendar'))
  await addToCalendar({ api, phone }, event)
  expect(eventsFile).toHaveBeenCalledWith('e1')
  expect(handOver).toHaveBeenCalledWith(expect.any(Blob), 'Übung.ics')
})
