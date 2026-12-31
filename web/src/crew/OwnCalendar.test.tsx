// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setAlarmAsks } from '../lib/alarmFirst'
import { ApiError } from '../lib/api'
import { handOver } from '../lib/download'
import type { CrewPhonePlugin } from '../lib/native/crewPhone'
import { confirmDialog } from '../lib/ui'
import type { CrewApi } from './api'
import { CrewContext, type Crew } from './context'
import { addToCalendar, CalendarRow } from './OwnCalendar'
import type { CrewEvent } from './types'

vi.mock('../lib/ui', async (original) => ({ ...await original<typeof import('../lib/ui')>(), confirmDialog: vi.fn(async () => false) }))
vi.mock('../lib/download', () => ({ handOver: vi.fn(async () => undefined) }))

const newCalendar = vi.fn(async (_replace: boolean) => ({ url: 'https://station.example/api/crew/calendar/geheim.ics' }))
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
  tap('Kalender abonnieren')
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
  // made on another device since
  cleanup()
  newCalendar.mockRejectedValueOnce(new ApiError(409, '', 'calendar_exists'))
  show(false)
  tap('Adresse kopieren')
  await waitFor(() => expect(confirmDialog).toHaveBeenCalledTimes(2))
  expect(newCalendar.mock.calls).toEqual([[false]])
  // no question over an alarm that came meanwhile
  setAlarmAsks(true)
  newCalendar.mockRejectedValueOnce(new ApiError(409, '', 'calendar_exists'))
  tap('Adresse kopieren')
  await waitFor(() => expect(newCalendar).toHaveBeenCalledTimes(2))
  await waitFor(() => expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Adresse kopieren' }).disabled).toBe(false))
  expect(confirmDialog).toHaveBeenCalledTimes(2)
  setAlarmAsks(false)
})

it('keeps the days of the station, in every time zone of the phone', async () => {
  const addEvent = vi.fn<CrewPhonePlugin['addEvent']>(async () => undefined)
  const days = (start: string, end: string) => addToCalendar({ api, phone: { addEvent } as unknown as CrewPhonePlugin }, { uid: 'e', title: '', place: '', note: null, text: '', start, end, all_day: true, cancelled: false, attachments: [] })
  await days('2030-01-08T00:00:00+01:00', '2030-01-09T23:59:00+01:00')
  await days('2030-01-08T00:00:00+01:00', '2030-01-09T00:00:00+01:00')
  await days('2030-01-08T00:00:00+01:00', '2030-01-08T00:00:00+01:00')
  const said = addEvent.mock.calls.map(([o]) => [o.start, o.end].map((at) => new Date(at).toISOString()))
  expect(said).toEqual([['2030-01-08', '2030-01-09'], ['2030-01-08', '2030-01-08'], ['2030-01-08', '2030-01-08']].map((d) => d.map((x) => `${x}T00:00:00.000Z`)))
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
