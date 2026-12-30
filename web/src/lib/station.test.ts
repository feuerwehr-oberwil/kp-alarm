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

it('starts with the kept copy while the station hangs, and takes its answer when it comes', async () => {
  let answer = (_: unknown) => {}
  vi.mocked(apiGet).mockReturnValue(new Promise((done) => { answer = done }))
  await bootStation(HERE)
  expect(station().name).toBe('Feuerwehr Musterdorf')
  answer(said('Feuerwehr Neudorf'))
  await vi.waitFor(() => expect(document.title).toBe('Feuerwehr Neudorf'))
})

it('does not take the copy of another station', async () => {
  vi.mocked(apiGet).mockResolvedValue(said('Feuerwehr Anderswo'))
  await bootStation('https://other.example.org')
  expect(station().name).toBe('Feuerwehr Anderswo')
})
