// @vitest-environment jsdom
import { beforeEach, expect, it, vi } from 'vitest'
import { apiGet } from './api'
import { bootStation, station } from './station'

vi.mock('./api', () => ({ apiGet: vi.fn() }))

const said = (name: string) => ({ name, locale: 'de-CH', logo_url: null, accent: null, center: null })
const HERE = 'https://alarm.example.org'

beforeEach(async () => {
  localStorage.clear()
  vi.mocked(apiGet).mockResolvedValue(said('Feuerwehr Musterdorf'))
  await bootStation(HERE)
})

it('starts with the kept copy while the station hangs, and takes its answer whole at the next start', async () => {
  let answer = (_: unknown) => {}
  vi.mocked(apiGet).mockReturnValue(new Promise((done) => { answer = done }))
  await bootStation(HERE)
  expect(station().name).toBe('Feuerwehr Musterdorf')
  answer(said('Feuerwehr Neudorf'))
  await vi.waitFor(() => expect(localStorage.getItem('station')).toContain('Neudorf'))
  expect([station().name, document.title]).toEqual(['Feuerwehr Musterdorf', 'Feuerwehr Musterdorf'])
  await bootStation(HERE)
  expect([station().name, document.title]).toEqual(['Feuerwehr Neudorf', 'Feuerwehr Neudorf'])
})

it('waits for the fresh answer where it is asked to, and has the kept copy without a network', async () => {
  vi.mocked(apiGet).mockResolvedValue(said('Feuerwehr Neudorf'))
  await bootStation(HERE, true)
  expect(station().name).toBe('Feuerwehr Neudorf')
  vi.mocked(apiGet).mockRejectedValue(new Error('offline'))
  await bootStation(HERE, true)
  expect(station().name).toBe('Feuerwehr Neudorf')
})

it.each([undefined, null, {}, [], { ...said('X'), locale: null }, { ...said('X'), locale: 'constructor' }, { ...said('X'), locale: 'de-#' }, { ...said('X'), center: 'here' }])('neither uses nor keeps an answer that is none of a station (%j)', async (wrong) => {
  vi.mocked(apiGet).mockResolvedValue(wrong)
  await bootStation(HERE, true)
  expect(station().name).toBe('Feuerwehr Musterdorf')
  localStorage.clear()
  await bootStation(HERE)
  expect(station().name).toBe('KP Alarm')
  expect(localStorage.getItem('station')).toBeNull()
  localStorage.setItem('station', JSON.stringify({ address: HERE, config: wrong }))
  await bootStation(HERE)
  expect(station().name).toBe('KP Alarm')
})

it('does not take the copy of another station', async () => {
  vi.mocked(apiGet).mockResolvedValue(said('Feuerwehr Anderswo'))
  await bootStation('https://other.example.org')
  expect(station().name).toBe('Feuerwehr Anderswo')
})
