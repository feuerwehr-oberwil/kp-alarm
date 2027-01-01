// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { onIphone, type CrewPhonePlugin, type CrewPhoneState } from '../lib/native/crewPhone'
import { CrewContext, type Crew } from './context'
import { silence, silences } from './mute'
import { MuteSheet } from './MuteSheet'
import { Setup } from './Setup'

vi.mock('../lib/native/crewPhone', async (original) => ({ ...await original<typeof import('../lib/native/crewPhone')>(), onIphone: vi.fn(() => false) }))

const state = { checks: { notifications: true, loud: false, battery: true, location: true }, area: { on: true, inside: null } } as CrewPhoneState
function crew() {
  const kept = { phone: state, me: null, alarms: [] }
  const phone = { setMuted: vi.fn(async ({ muted }: { muted: boolean }) => ({ ...state, muted })), ask: vi.fn() }
  const store = { get: () => kept, subscribe: () => () => undefined, setPhone: vi.fn(), refresh: vi.fn(async () => undefined) }
  return { phone, store, crew: { api: {}, phone: phone as unknown as CrewPhonePlugin, store } as unknown as Crew }
}

afterEach(cleanup)

afterEach(() => vi.useRealTimers())

it('switches the alarms off only with an end, and on without a question', async () => {
  vi.useFakeTimers({ now: new Date(2030, 0, 10, 21, 30), toFake: ['Date'] })
  const { phone, store, crew: c } = crew()
  const onClose = vi.fn()
  render(<CrewContext.Provider value={c}><MuteSheet onClose={onClose} /></CrewContext.Provider>)
  fireEvent.click(screen.getByRole('button', { name: 'Doch nicht – weiter klingeln' }))
  expect(phone.setMuted).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: /^Bis morgen/ }))
  await waitFor(() => expect(onClose).toHaveBeenCalledTimes(2))
  expect(phone.setMuted).toHaveBeenLastCalledWith({ muted: true, until: new Date(2030, 0, 11, 8).getTime() })
  expect(store.setPhone).toHaveBeenLastCalledWith(expect.objectContaining({ muted: true }))
  await silence(c, null)
  expect(phone.setMuted).toHaveBeenLastCalledWith({ muted: false })
})

it('counts from the tap, also when the sheet stood open for hours', async () => {
  vi.useFakeTimers({ now: new Date(2030, 0, 10, 12), toFake: ['Date'] })
  const { phone, crew: c } = crew()
  render(<CrewContext.Provider value={c}><MuteSheet onClose={vi.fn()} /></CrewContext.Provider>)
  vi.setSystemTime(new Date(2030, 0, 10, 15))
  fireEvent(document, new Event('visibilitychange'))
  fireEvent.click(screen.getByRole('button', { name: /^2 Stunden.*17:00/ }))
  await waitFor(() => expect(phone.setMuted).toHaveBeenLastCalledWith({ muted: true, until: new Date(2030, 0, 10, 17).getTime() }))
})

it('«morgen» stays the morning that stood there, also when the tap comes after 04:00', async () => {
  vi.useFakeTimers({ now: new Date(2030, 0, 10, 3, 59), toFake: ['Date'] })
  const { phone, crew: c } = crew()
  render(<CrewContext.Provider value={c}><MuteSheet onClose={vi.fn()} /></CrewContext.Provider>)
  vi.setSystemTime(new Date(2030, 0, 10, 4, 1))
  fireEvent.click(screen.getByRole('button', { name: /^Bis morgen/ }))
  await waitFor(() => expect(phone.setMuted).toHaveBeenLastCalledWith({ muted: true, until: new Date(2030, 0, 10, 8).getTime() }))
})

it('never offers more than two weeks, and «morgen» at night is the same day', () => {
  const night = new Date(2030, 0, 10, 2).getTime(), all = silences(night).map((one) => one.until)
  expect(Math.max(...all) - night).toBe(14 * 24 * 3_600_000)
  expect(all[1]).toBe(new Date(2030, 0, 10, 8).getTime())
})

it('offers an iPhone no «Erlauben» for what only Apple allows, and asks for the Apple Watch, which no app can read', () => {
  vi.mocked(onIphone).mockReturnValue(true)
  render(<CrewContext.Provider value={crew().crew}><Setup onDone={() => undefined} /></CrewContext.Provider>)
  expect(screen.getByRole('heading').textContent).toBe('Klingelt nur, wenn der Ton an ist')
  expect(screen.queryByRole('button', { name: 'Erlauben' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Weiter' }))
  expect(screen.getByRole('heading').textContent).toBe('Trägst du eine Apple Watch?')
  expect(screen.queryByRole('button', { name: 'Einstellungen öffnen' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Weiter' }))
  expect(screen.getByRole('heading').textContent).toBe('Testalarm')
})
