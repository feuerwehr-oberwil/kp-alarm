// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { alarmAsks } from '../lib/alarmFirst'
import { ApiError } from '../lib/api'
import { idbDel, idbKeys, idbSet } from '../lib/idb'
import type { CrewPhoneAlarm } from '../lib/native/crewPhone'
import { serverNowIso } from '../lib/serverClock'
import CrewApp from './CrewApp'
import { setInvite, setSignInMark } from './start'

const CHECKS = vi.hoisted(() => ({ notifications: true, loud: true, battery: true, location: true }))
/** what this phone received and allows, and what the page called on it */
const phone = vi.hoisted(() => ({ heard: {} as Record<string, (data: unknown) => void>, alarms: [] as unknown[], checks: {}, watched: false, version: undefined as string | null | undefined, place: true, maker: {}, areas: [] as unknown[], waiting: 0, asked: [] as string[], opened: vi.fn(async (_: { alarmId: string }) => undefined), slow: undefined as Promise<void> | undefined }))
const api = vi.hoisted(() => ({ version: 'v' as string | null, messages: vi.fn(), alarms: vi.fn(async (): Promise<unknown[]> => []), officer: false, away: false, status: vi.fn(), signIn: vi.fn(), testAlarm: vi.fn(), homeArea: vi.fn(), orderForm: vi.fn(), order: vi.fn(), availability: vi.fn() }))
vi.mock('../lib/native/crewPhone', async (original) => {
  // `slow`: it read what it says before the wait
  const state = async () => { const now = read(); await phone.slow; return now }
  const read = () => ({ deviceId: 'd', registered: true, checks: { ...phone.checks, location: phone.place }, sound: 'pager', area: { on: phone.watched, inside: null, version: phone.version }, waiting: phone.waiting, muted: false, ...phone.maker })
  return {
    ...await original<typeof import('../lib/native/crewPhone')>(),
    crewPhone: () => ({
      state, register: async () => undefined, stop: async () => undefined, ask: async ({ what }: { what: string }) => { phone.asked.push(what); phone.place = true; return state() },
      opened: phone.opened, answer: async ({ alarmId, answer }: { alarmId: string; answer: string }) => { phone.alarms = (phone.alarms as { id: string }[]).map((a) => (a.id === alarmId ? { ...a, answer } : a)); return { sent: true } }, setAreas: async ({ areas, version }: { areas: unknown; version?: string | null }) => { phone.watched = !!areas; phone.version = version; phone.areas.push(areas) }, alarms: async () => ({ alarms: phone.alarms }),
      addListener: async (event: string, listener: (data: unknown) => void) => { phone.heard[event] = listener; return { remove: async () => undefined } },
    }),
  }
})
vi.mock('./api', async (original) => ({
  crewApi: {
    ...(await original<typeof import('./api')>()).crewApi, ...api,
    me: async () => ({ person: { id: 'p', name: 'Muster Eva', first_name: 'Eva' }, groups: [], officer: api.officer, rings: true, devices: [{ id: 'd', registered: true }], home_area_version: api.version, next_events: [], messages: [], alarms_open: [], status: { available: !api.away, source: api.away ? 'manual' : 'default', since: null, until: null, absences: [] } }),
  },
}))
vi.mock('./CrewMaps', () => ({ TownMap: () => null, PlaceMap: () => null, AreaMap: () => null }))

const received = (id: string, more: Partial<CrewPhoneAlarm> = {}): CrewPhoneAlarm => ({ id, rev: 1, kind: 'alarm', title: `Alarm ${id}`, address: '', text: '', group: '', lat: null, lng: null, received_at: serverNowIso(), rang: true, ...more })
/** the same from the station */
const told = (id: string, more: object = {}) => ({ id, rev: 1, kind: 'alarm', title: `Alarm ${id}`, address: '', text: '', groups: [], lat: null, lng: null, dispatched_at: serverNowIso(), closed_at: null, open: false, my_answer: null, counts: { coming: 0, not_coming: 0, open: 1 }, coming: null, alarm_groups: null, next_group: null, mine: true, ...more })
const message = (title: string) => ({ id: title, title, text: '', author: 'Muster Max', mine: false, created_at: '2030-01-01T00:00:00Z', choices: [], answer_until: null, read: true, my_choice: null })
const boundary = (version: string, lng: number) => ({ version, area: { type: 'Polygon', coordinates: [[[lng, 47], [lng + 0.1, 47], [lng + 0.1, 47.1], [lng, 47]]] } })
const pause = () => act(() => new Promise((done) => setTimeout(done, 50)))
const past = () => fireEvent.click(screen.getByRole('button', { name: 'Vergangene Alarme' }))
const home = () => screen.findByRole('heading', { name: 'Hallo Eva' })

beforeEach(async () => {
  api.alarms.mockResolvedValue([])
  Object.assign(phone, { alarms: [], checks: CHECKS, watched: true, version: undefined, place: true, maker: {}, areas: [], waiting: 0, asked: [], slow: undefined })
  Object.assign(api, { version: 'v', officer: false, away: false })
  api.status.mockReset().mockResolvedValue({ available: true, source: 'manual', since: null, until: null, absences: [] })
  api.messages.mockResolvedValue([message('Kurs')])
  api.homeArea.mockResolvedValue(boundary('v', 8))
  await Promise.all(['crew.kept', 'crew.homeArea', 'crew.ownArea', 'crew.areaGiven', ...await idbKeys('crew.putAway.') ?? []].map(idbDel))
})
afterEach(() => { cleanup(); setInvite(''); setSignInMark(null) })

// Android sends no data with it, the iPhone the sender's own id
it.each([{}, { id: 'of-the-sender' }])('a tap on a message opens the Mitteilungen (%o)', async (data) => {
  render(<CrewApp />)
  await home()
  act(() => phone.heard.message(data))
  await screen.findByRole('heading', { name: 'Mitteilungen' })
  await screen.findByText('Kurs')
})

it('keeps the unanswered alarm on the screen when another one arrives, and shows that one above it', async () => {
  phone.alarms = [received('A')]
  render(<CrewApp />)
  await screen.findByRole('heading', { name: 'Alarm A' })
  phone.alarms = [received('B'), received('A')]
  act(() => phone.heard.alarm({ id: 'B' }))
  await screen.findByRole('button', { name: /Weiterer Alarm.*Alarm B/ })
  expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Alarm A')
})

it('says that the station refused an answer, never shows it as given, and lets the member answer again', async () => {
  phone.alarms = [received('A', { answer: 'coming', refused: true })]
  render(<CrewApp />)
  await screen.findByText('Die Feuerwehr hat deine Antwort nicht angenommen. Bitte antworte nochmals.')
  await waitFor(() => expect(screen.getByRole('button', { name: /^Ich komme(?! nicht)/ })).toHaveProperty('disabled', false))
  expect(screen.getByRole('button', { name: /^Ich komme nicht/ })).toHaveProperty('disabled', false)
  expect(screen.queryByText(/noch nicht gesendet/)).toBeNull()
})

it('shows an answer that still waits as given and not sent yet', async () => {
  Object.assign(phone, { alarms: [received('A', { answer: 'coming' })], waiting: 1 })
  render(<CrewApp />)
  fireEvent.click((await screen.findAllByText('Alarm A'))[0])
  await screen.findByText('Du kommst')
  screen.getByText('Noch nicht gesendet.')
  expect(screen.queryByText(/nicht angenommen/)).toBeNull()
})

const answers = async (title: string) => {
  await screen.findByRole('heading', { name: title })
  const button = await screen.findByRole('button', { name: /^Ich komme(?! nicht)/ })
  await waitFor(() => expect(button).toHaveProperty('disabled', false))
  fireEvent.click(button)
}

it('an unanswered alarm comes before a personal link, which waits until the answer', async () => {
  phone.alarms = [received('A')]
  setSignInMark('m')
  setInvite('einladung')
  api.signIn.mockRejectedValue(new ApiError(410, ''))
  render(<CrewApp />)
  await answers('Alarm A')
  fireEvent.click(await screen.findByRole('button', { name: 'Anmelden' }))
  // refused: the signed-in member has their page again
  await screen.findByText('Du kommst')
  expect(api.signIn).toHaveBeenCalledWith('einladung')
})

it('an alarm put aside still has to be answered before the link is used', async () => {
  phone.alarms = [received('A')]
  setInvite('einladung')
  render(<CrewApp />)
  await screen.findByRole('heading', { name: 'Alarm A' })
  expect(alarmAsks()).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: 'Zurück' }))
  await screen.findByText(/^Beantworte zuerst den offenen Alarm/)
  expect(screen.queryByRole('button', { name: 'Anmelden' })).toBeNull()
  expect(alarmAsks()).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: 'Alarm ansehen' }))
  await screen.findByRole('heading', { name: 'Alarm A' })
  expect(alarmAsks()).toBe(true)
})

it('nothing lies over an unanswered alarm: a question closes, a sheet waits and comes back', async () => {
  render(<CrewApp />)
  await home()
  fireEvent.click(screen.getByRole('button', { name: 'Einstellungen' }))
  fireEvent.click(await screen.findByRole('button', { name: /^Datenschutz/ }))
  const sheet = await screen.findByRole('dialog')
  fireEvent.click(screen.getByRole('button', { name: 'Abmelden', hidden: true }))
  await screen.findByRole('alertdialog')
  phone.alarms = [received('A')]
  act(() => phone.heard.alarm({ id: 'A' }))
  await screen.findByRole('heading', { name: 'Alarm A' })
  await waitFor(() => { expect(screen.queryByRole('alertdialog')).toBeNull(); expect(screen.queryByRole('dialog')).toBeNull() })
  fireEvent.click(screen.getByRole('button', { name: 'Zurück' }))
  expect(await screen.findByRole('dialog')).toBe(sheet)
  expect(screen.queryByRole('alertdialog')).toBeNull()
})

it('asks before a new sign-in costs an answer that still waits, and uses no invite after a no', async () => {
  phone.waiting = 1
  setSignInMark('m')
  setInvite('einladung')
  api.signIn.mockReset()
  render(<CrewApp />)
  fireEvent.click(await screen.findByRole('button', { name: 'Anmelden' }))
  await screen.findByText(/noch nicht bei der Feuerwehr sind: 1/)
  fireEvent.click(screen.getByRole('button', { name: 'Abbrechen' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Anmelden' })).toHaveProperty('disabled', false))
  expect(api.signIn).not.toHaveBeenCalled()
})

it('a second link that comes during a sign-in stays, and can be used', async () => {
  phone.waiting = 0
  setInvite('einladung')
  api.signIn.mockReset()
  api.signIn.mockImplementation(async (invite: string) => { if (invite === 'einladung') act(() => setInvite('zweite')) })
  render(<CrewApp />)
  fireEvent.click(await screen.findByRole('button', { name: 'Anmelden' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Anmelden' })).toHaveProperty('disabled', false))
  fireEvent.click(screen.getByRole('button', { name: 'Anmelden' }))
  await waitFor(() => expect(api.signIn).toHaveBeenLastCalledWith('zweite'))
})

it.each([
  ['a fresh one counts, with its tone', { rang: true }, /angekommen und hat geklingelt/],
  ['a fresh one counts, and the missing tone is said', { rang: false }, /angekommen, aber ohne Ton/],
])('the test alarm is this phone\'s own receipt: %s', async (_, more, said) => {
  phone.alarms = [received('old', { kind: 'test', answer: 'coming' })]
  render(<CrewApp />)
  await home()
  fireEvent.click(screen.getByRole('button', { name: 'Einstellungen' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Testalarm starten' }))
  // the station lists it while this phone got nothing
  api.alarms.mockResolvedValue([{ ...received('new'), kind: 'test', dispatched_at: serverNowIso(), closed_at: null, groups: [], my_answer: 'coming', counts: { coming: 0, not_coming: 0, open: 0 }, coming: null, alarm_groups: null, next_group: null }])
  const before = api.alarms.mock.calls.length
  act(() => phone.heard.answer({ alarmId: 'old', answer: 'coming', sent: true }))
  await waitFor(() => expect(api.alarms.mock.calls.length).toBeGreaterThan(before))
  await act(async () => { await Promise.all(api.alarms.mock.results.map((r) => r.value)) })
  expect(screen.getByText(/Gleich klingelt es/)).toBeTruthy()
  phone.alarms = [received('new', { kind: 'test', answer: 'coming', ...more }), ...phone.alarms]
  act(() => phone.heard.state({}))
  await screen.findByText(said)
})

it.each([
  ['asks for the place and turns the area on', false, 'Erlauben', ['location']],
  ['turns the area on again after a new sign-in, without a question about what is allowed', true, 'Einschalten', []],
])('the set-up %s', async (_, place, button, asked) => {
  Object.assign(phone, { watched: false, place })
  render(<CrewApp />)
  await home()
  phone.checks = { ...CHECKS, battery: false }
  act(() => phone.heard.state({}))
  fireEvent.click(await screen.findByRole('button', { name: 'Beheben' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Später' }))
  await screen.findByRole('heading', { name: 'Von selbst verfügbar' })
  screen.getByText('Gespeichert wird nur: im Gebiet ja oder nein. Dein Standort bleibt auf dem Telefon.')
  fireEvent.click(screen.getByRole('button', { name: button }))
  await screen.findByRole('heading', { name: 'Testalarm' })
  expect(phone).toMatchObject({ asked, watched: true })
})

/** The set-up, past its step for the battery. */
const pastBattery = async () => {
  render(<CrewApp />)
  await home()
  phone.checks = { ...CHECKS, battery: false }
  act(() => phone.heard.state({}))
  fireEvent.click(await screen.findByRole('button', { name: 'Beheben' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Später' }))
}

it('the set-up opens the list of a Samsung, and the member says when it is done', async () => {
  phone.maker = { samsung: true }
  await pastBattery()
  await screen.findByRole('heading', { name: 'Auf Samsung: nie in den Stand-by' })
  expect(screen.queryByRole('button', { name: 'Weiter' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Einstellungen öffnen' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Weiter' }))
  await screen.findByRole('heading', { name: 'Testalarm' })
  expect(phone.asked).toEqual(['maker'])
})

it('the test at the end of the set-up counts only on a locked phone', async () => {
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
  await pastBattery()
  const arrives = (id: string) => { phone.alarms = [received(id, { kind: 'test', answer: 'coming' }), ...phone.alarms]; act(() => phone.heard.state({})) }
  fireEvent.click(await screen.findByRole('button', { name: 'Testalarm starten' }))
  await screen.findByText(/^Sperre das Telefon jetzt/)
  arrives('open')
  await screen.findByText(/war nicht gesperrt/)
  const turns = (out: boolean) => { hidden.mockReturnValue(out); fireEvent(document, new Event('visibilitychange')) }
  // locked for a moment, and open again long before the alarm
  fireEvent.click(screen.getByRole('button', { name: 'Testalarm starten' }))
  await screen.findByText(/^Sperre das Telefon jetzt/)
  vi.useFakeTimers()
  turns(true)
  turns(false)
  act(() => { vi.advanceTimersByTime(6_000) })
  vi.useRealTimers()
  arrives('open again')
  await screen.findByText(/war nicht gesperrt/)
  // the alarm opens the locked phone, or the member does to see it
  fireEvent.click(screen.getByRole('button', { name: 'Testalarm starten' }))
  await screen.findByText(/^Sperre das Telefon jetzt/)
  turns(true)
  turns(false)
  arrives('locked')
  await screen.findByText(/angekommen und hat geklingelt/)
  screen.getByRole('button', { name: 'Fertig' })
  hidden.mockRestore()
})

it('the settings say what the place check does before the system asks, and ask nothing after a no', async () => {
  Object.assign(phone, { place: false })
  render(<CrewApp />)
  await home()
  fireEvent.click(screen.getByRole('button', { name: 'Einstellungen' }))
  const row = await screen.findByRole('button', { name: /^Standort «Immer».*fehlt/ })
  fireEvent.click(row)
  await screen.findByText(/auch wenn sie geschlossen ist oder nicht benutzt wird/)
  fireEvent.click(screen.getByRole('button', { name: 'Abbrechen' }))
  expect(phone.asked).toEqual([])
  fireEvent.click(row)
  fireEvent.click(await screen.findByRole('button', { name: 'Erlauben' }))
  await waitFor(() => expect(phone.asked).toEqual(['location']))
})

it.each([
  ['the phone watches a new boundary of the station', null, 1],
  ['the phone keeps the area that the member drew', [[[7, 47], [7.1, 47], [7.1, 47.1]]], 0],
])('%s', async (_, own, given) => {
  phone.version = 'v'
  if (own) await idbSet('crew.ownArea', own)
  render(<CrewApp />)
  await home()
  api.version = 'w'
  api.homeArea.mockClear().mockResolvedValue(boundary('w', 9))
  // two looks at once give it once
  act(() => { phone.heard.alarm({ id: 'x' }); phone.heard.alarm({ id: 'x' }) })
  await waitFor(() => expect(api.homeArea).toHaveBeenCalled())
  await waitFor(() => expect(phone.areas).toHaveLength(given))
  // a further look gives nothing twice
  act(() => phone.heard.alarm({ id: 'x' }))
  await act(() => new Promise((done) => setTimeout(done, 50)))
  expect(phone.areas).toHaveLength(given)
  if (given) expect(phone.areas[0]).toMatchObject({ type: 'MultiPolygon', coordinates: [[[[9, 47], [9.1, 47], [9.1, 47.1], [9, 47]]]] })
})

it('an area drawn while the new boundary loads stays', async () => {
  phone.version = 'v'
  render(<CrewApp />)
  await home()
  api.version = 'w'
  let arrive = (_: ReturnType<typeof boundary>) => {}
  api.homeArea.mockClear().mockReturnValue(new Promise((done) => { arrive = done }))
  act(() => phone.heard.alarm({ id: 'x' }))
  await waitFor(() => expect(api.homeArea).toHaveBeenCalled())
  await act(() => new Promise((done) => setTimeout(done, 50)))
  await idbSet('crew.ownArea', [[7, 47], [7.1, 47], [7.1, 47.1]])
  await act(async () => { arrive(boundary('w', 9)); await new Promise((done) => setTimeout(done, 50)) })
  expect(phone.areas).toHaveLength(0)
})

it('a tap on «off» while a new boundary is on its way to the phone wins', async () => {
  phone.version = 'v'
  render(<CrewApp />)
  await home()
  fireEvent.click(screen.getByRole('button', { name: 'Einstellungen' }))
  const off = within(await screen.findByRole('group', { name: 'Von selbst verfügbar' })).getByRole('button', { name: 'Aus' })
  api.version = 'w'
  let load = (_: ReturnType<typeof boundary>) => {}
  api.homeArea.mockClear().mockReturnValue(new Promise((done) => { load = done }))
  act(() => phone.heard.alarm({ id: 'x' }))
  await waitFor(() => expect(api.homeArea).toHaveBeenCalled())
  await pause()
  // the update reads «on» from the phone, and the member taps before it writes
  let answer = () => {}
  phone.slow = new Promise((done) => { answer = done })
  load(boundary('w', 9))
  await pause()
  // what the phone says after the tap comes later still
  let after = () => {}
  phone.slow = new Promise((done) => { after = done })
  fireEvent.click(off)
  await pause()
  answer()
  await pause()
  after()
  await pause()
  expect(phone.areas.at(-1)).toBeNull()
  expect(phone.watched).toBe(false)
})

it('the newest boundary counts when another one comes while the first still loads', async () => {
  phone.version = 'v'
  render(<CrewApp />)
  await home()
  api.version = 'w'
  let load = (_: ReturnType<typeof boundary>) => {}
  api.homeArea.mockClear().mockReturnValue(new Promise((done) => { load = done }))
  act(() => phone.heard.alarm({ id: 'x' }))
  await waitFor(() => expect(api.homeArea).toHaveBeenCalled())
  await pause()
  api.version = 'x'
  act(() => phone.heard.alarm({ id: 'x' }))
  await pause()
  api.homeArea.mockResolvedValue(boundary('x', 10))
  load(boundary('w', 9))
  await waitFor(() => expect(phone.areas).toHaveLength(1))
  await pause()
  expect(phone.areas).toMatchObject([{ coordinates: [[[[10, 47], [10.1, 47], [10.1, 47.1], [10, 47]]]] }])
})

it.each([
  ['a boundary that the station removed ends on the phone', { version: 'v' }, false],
  ['a removed boundary leaves the area that the member drew', { own: [[[7, 47], [7.1, 47], [7.1, 47.1]]] }, true],
])('%s', async (_, { version, own }: { version?: string; own?: number[][][] }, watched) => {
  phone.version = version
  if (own) await idbSet('crew.ownArea', own)
  api.version = null
  render(<CrewApp />)
  await home()
  await pause()
  expect(phone.watched).toBe(watched)
  expect(phone.areas).toEqual(watched ? [] : [null])
})

it('keeps the off switch while the phone watches an area that nobody here knows', async () => {
  api.version = null
  render(<CrewApp />)
  await home()
  fireEvent.click(screen.getByRole('button', { name: 'Einstellungen' }))
  fireEvent.click(within(await screen.findByRole('group', { name: 'Von selbst verfügbar' })).getByRole('button', { name: 'Aus' }))
  await waitFor(() => expect(phone.watched).toBe(false))
})

it('promises «back by itself» only while the phone may look where it is', async () => {
  phone.place = false
  render(<CrewApp />)
  await home()
  fireEvent.click(screen.getByRole('button', { name: 'Abwesend' }))
  await screen.findByText('Bis ich es ändere')
  expect(screen.queryByText(/von selbst wieder verfügbar/)).toBeNull()
})

it('the open list shows a message that arrives meanwhile', async () => {
  render(<CrewApp />)
  await home()
  act(() => phone.heard.message({}))
  await screen.findByText('Kurs')
  api.messages.mockResolvedValue([message('Strasse gesperrt'), message('Kurs')])
  act(() => phone.heard.message({}))
  await screen.findByText('Strasse gesperrt')
})

it('the open list loads again also when the station did not answer the rest', async () => {
  render(<CrewApp />)
  await home()
  act(() => phone.heard.message({}))
  await screen.findByText('Kurs')
  api.messages.mockResolvedValue([message('Strasse gesperrt'), message('Kurs')])
  api.alarms.mockRejectedValue(new ApiError(503, ''))
  act(() => phone.heard.alarm({ id: 'x' }))
  await screen.findByText('Strasse gesperrt')
})

it('the open list loads again at once when the page comes back, while the station still hangs with the rest', async () => {
  render(<CrewApp />)
  await home()
  act(() => phone.heard.message({}))
  await screen.findByText('Kurs')
  await pause()
  api.messages.mockClear().mockResolvedValue([message('Strasse gesperrt'), message('Kurs')])
  api.alarms.mockReturnValue(new Promise(() => undefined))
  act(() => { document.dispatchEvent(new Event('visibilitychange')) })
  await screen.findByText('Strasse gesperrt')
  expect(api.messages).toHaveBeenCalledTimes(1)
})

it('a look during the request after coming back asks for the open list once more after it, not beside it', async () => {
  render(<CrewApp />)
  await home()
  act(() => phone.heard.message({}))
  await screen.findByText('Kurs')
  await pause()
  let answer = (_: unknown) => {}
  api.messages.mockClear().mockReturnValue(new Promise((done) => { answer = done }))
  act(() => { document.dispatchEvent(new Event('visibilitychange')) })
  act(() => phone.heard.alarm({ id: 'x' }))
  act(() => phone.heard.message({}))
  await pause()
  expect(api.messages).toHaveBeenCalledTimes(1)
  api.messages.mockResolvedValue([message('Strasse gesperrt'), message('Kurs')])
  answer([message('Kurs')])
  await screen.findByText('Strasse gesperrt')
  await pause()
  expect(api.messages).toHaveBeenCalledTimes(2)
})

it('says beside the counts of an alarm that they are old', async () => {
  api.alarms.mockResolvedValue([told('A', { my_answer: 'coming', counts: { coming: 3, not_coming: 0, open: 2 } })])
  render(<CrewApp />)
  await home()
  past()
  fireEvent.click((await screen.findAllByText('Alarm A'))[0])
  const counts = (await screen.findByText('3 kommen')).closest('[role=status]')
  expect(counts?.textContent).not.toMatch(/Keine Verbindung/)
  api.alarms.mockRejectedValue(new ApiError(0, ''))
  act(() => phone.heard.alarm({ id: 'A' }))
  await waitFor(() => expect(counts?.textContent).toMatch(/3 kommen.*Keine Verbindung · Stand \d\d:\d\d\sUhr/))
})

it('a double tap on «Ändern» does not hit the answer that comes to the same place', async () => {
  phone.alarms = [received('A', { answer: 'coming' })]
  render(<CrewApp />)
  fireEvent.click((await screen.findAllByText('Alarm A'))[0])
  fireEvent.click(await screen.findByRole('button', { name: 'Ändern' }))
  expect(screen.getByRole('button', { name: /^Ich komme nicht/ })).toHaveProperty('disabled', true)
  await waitFor(() => expect(screen.getByRole('button', { name: /^Ich komme nicht/ })).toHaveProperty('disabled', false))
})

it('tells the phone that somebody saw the alarm only after a touch, not because it stands there', async () => {
  phone.opened.mockClear()
  phone.alarms = [received('A')]
  render(<CrewApp />)
  const title = await screen.findByRole('heading', { name: 'Alarm A' })
  await pause()
  expect(phone.opened).not.toHaveBeenCalled()
  fireEvent.pointerDown(title)
  expect(phone.opened).toHaveBeenCalledWith({ alarmId: 'A' })
})

it('a tap on «Weiterer Alarm» tells the phone nothing about the alarm under it', async () => {
  phone.opened.mockClear()
  phone.alarms = [received('B'), received('A')]
  render(<CrewApp />)
  await screen.findByRole('heading', { level: 1 })
  const other = await screen.findByRole('button', { name: /Weiterer Alarm/ })
  const id = /Alarm ([AB])$/.exec(other.textContent ?? '')?.[1]
  fireEvent.pointerDown(other)
  fireEvent.click(other)
  expect(phone.opened.mock.calls).toEqual([[{ alarmId: id }]])
})

it('says also of an alarm that is over when its answer is not sent', async () => {
  Object.assign(phone, { alarms: [received('A', { kind: 'ended', answer: 'coming' })], waiting: 1 })
  render(<CrewApp />)
  await home()
  past()
  expect(screen.getByRole('button', { name: /Alarm A/ }).textContent).toMatch(/Du kommst – noch nicht gesendet/)
})

it('an alarm that somebody just ended shows the own answer as past, on its page and in the list', async () => {
  phone.alarms = [received('A', { answer: 'coming' })]
  render(<CrewApp />)
  fireEvent.click(await screen.findByRole('button', { name: /Du kommst.*Alarm A/ }))
  await screen.findByText('Du kommst')
  phone.alarms = [received('A', { answer: 'coming', rev: 2, kind: 'ended' })]
  act(() => phone.heard.alarm({ id: 'A' }))
  await screen.findByText('Deine Antwort: Ich komme')
  expect(screen.queryByText('Du kommst')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Zurück' }))
  past()
  expect((await screen.findByRole('button', { name: /Alarm A/ })).textContent).toMatch(/Deine Antwort: Ich komme · /)
})

it('a phone that gives no version back still stops to watch a boundary that the station removed, after a restart too', async () => {
  await idbSet('crew.areaGiven', 'v')
  api.version = null
  render(<CrewApp />)
  await home()
  await waitFor(() => expect(phone.areas).toEqual([null]))
})

it('a tapped notice about the Termine opens the Termine', async () => {
  render(<CrewApp />)
  await home()
  act(() => phone.heard.message({ page: 'events' }))
  await screen.findByRole('heading', { name: 'Alle Termine' })
})

it('shows nobody but an officer what is for officers', async () => {
  const { unmount } = render(<CrewApp />)
  await home()
  for (const name of ['Alarm auslösen', 'Mitteilung schreiben', 'Wer ist da']) expect(screen.queryByRole('button', { name })).toBeNull()
  unmount()
  api.officer = true
  await idbDel('crew.kept')
  render(<CrewApp />)
  await home()
  for (const name of ['Alarm auslösen', 'Mitteilung schreiben', 'Wer ist da']) screen.getByRole('button', { name })
})

it('an alarm that the officer only ordered asks no answer from them, stands at the top while it runs and can be ended', async () => {
  api.officer = true
  api.alarms.mockResolvedValue([told('A', { mine: false, open: true })])
  render(<CrewApp />)
  await home()
  fireEvent.click(await screen.findByRole('button', { name: /Von dir ausgelöst.*Alarm A/ }))
  await screen.findByText(/Er ging nicht an dich/)
  screen.getByRole('button', { name: 'Alarm beenden' })
  expect(screen.queryByRole('button', { name: /Ich komme/ })).toBeNull()
})

const FORM = { mode: 'live', other_alarm_system: '', groups: [{ key: 'g', name: 'Gruppe 1', short: null, kind: 'alarm', people: 1, phones: 1, without_phone: 0 }], people: [{ person_id: 'q', name: 'Muster Max', groups: ['g'], rings: true, phones: 1, available: true }] }

it('says on an alarm by hand how many phones confirmed it, and plainly when it reached none', async () => {
  api.officer = true
  api.alarms.mockResolvedValue([told('A', { mine: false, open: true, delivery: { people: 12, heard: 9, unreached: false } }), told('B', { mine: false, open: true, delivery: { people: 2, heard: 0, unreached: true } })])
  render(<CrewApp />)
  await home()
  fireEvent.click(await screen.findByRole('button', { name: /Von dir ausgelöst.*Alarm A/ }))
  await screen.findByText('12 alarmiert · bei 9 hat sich das Telefon gemeldet')
  fireEvent.click(screen.getByRole('button', { name: 'Zurück' }))
  fireEvent.click(await screen.findByRole('button', { name: /Von dir ausgelöst.*Alarm B/ }))
  await screen.findByText('Dieser Alarm hat kein Telefon erreicht.')
})

it('closes «Wer ist da» and the form when the member is no officer any more', async () => {
  api.orderForm.mockResolvedValue(FORM)
  api.availability.mockResolvedValue({ groups: [], people: [{ person_id: 'q', name: 'Muster Max', available: true, until: null }] })
  for (const [open, shown] of [['Wer ist da', 'Muster Max'], ['Alarm auslösen', 'Person suchen']]) {
    api.officer = true
    await idbDel('crew.kept')
    const { unmount } = render(<CrewApp />)
    await home()
    fireEvent.click(await screen.findByRole('button', { name: open }))
    const there = () => screen.queryByText(shown) ?? screen.queryByPlaceholderText(shown)
    await waitFor(() => expect(there()).not.toBeNull())
    api.officer = false
    // a refresh, and nothing else
    act(() => phone.heard.answer({ alarmId: 'x' }))
    await waitFor(() => expect(there()).toBeNull())
    unmount()
  }
})

it('keeps the result of an order until «Wer kommt» can open the alarm', async () => {
  api.officer = true
  api.orderForm.mockResolvedValue(FORM)
  api.order.mockResolvedValue({ alarm_id: 'A', mode: 'live', phones: 1, without_phone: 0, not_on_list: 0, away: 0, repeated: false, outcome: 'all' })
  render(<CrewApp />)
  await home()
  fireEvent.click(await screen.findByRole('button', { name: 'Alarm auslösen' }))
  for (const name of ['Gruppe 1 · 1', 'Vorlagen', 'Nachalarm']) fireEvent.click(await screen.findByRole('button', { name }))
  api.alarms.mockRejectedValue(new ApiError(0, ''))
  fireEvent.click(screen.getByRole('button', { name: '1 Telefon alarmieren' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Alarmieren' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Wer kommt' }))
  await screen.findByText('Keine Verbindung. Bitte später nochmals versuchen.')
  screen.getByText('An 1 Telefon gesendet.')
  api.alarms.mockResolvedValue([told('A', { mine: false, open: true })])
  fireEvent.click(screen.getByRole('button', { name: 'Wer kommt' }))
  await screen.findByText(/Er ging nicht an dich/)
})

it('marks a test in the past alarms, and shows the kept ones without a connection', async () => {
  api.alarms.mockResolvedValue([told('A', { my_answer: 'coming' }), told('T', { kind: 'test' })])
  const { unmount } = render(<CrewApp />)
  await home()
  await pause()
  unmount()
  api.alarms.mockRejectedValue(new ApiError(0, ''))
  render(<CrewApp />)
  await home()
  past()
  screen.getByText(/Deine Antwort: Ich komme/)
  screen.getByText('Testalarm')
  await screen.findByText(/Keine Verbindung · Stand/)
})

it('says that there was no alarm yet', async () => {
  render(<CrewApp />)
  await home()
  past()
  await screen.findByText('Noch kein Alarm')
})

it('changes nothing until «Abwesend» knows until when, and takes «Verfügbar» at once', async () => {
  const { unmount } = render(<CrewApp />)
  await home()
  const choice = (name: string) => screen.getByRole('button', { name, pressed: name === (api.away ? 'Abwesend' : 'Verfügbar') })
  choice('Verfügbar')
  fireEvent.click(screen.getByRole('button', { name: 'Abwesend' }))
  fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Schliessen' }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(api.status).not.toHaveBeenCalled()
  choice('Verfügbar')
  unmount()
  api.away = true
  await idbDel('crew.kept')
  render(<CrewApp />)
  await home()
  choice('Abwesend')
  fireEvent.click(screen.getByRole('button', { name: 'Verfügbar' }))
  await waitFor(() => expect(api.status).toHaveBeenCalledWith(expect.objectContaining({ available: true, until: null, source: 'manual' })))
})

it('the way back shows the start page where it was left, and a page opened again begins at its start', async () => {
  phone.alarms = [received('old', { kind: 'ended' })]
  render(<CrewApp />)
  await home()
  const scroller = () => screen.getByRole('main')
  scroller().scrollTop = 420
  past()
  await screen.findByRole('heading', { name: 'Vergangene Alarme' })
  expect(scroller().scrollTop).toBe(0)
  scroller().scrollTop = 90
  fireEvent.click(screen.getByRole('button', { name: 'Meine Seite' }))
  await home()
  expect(scroller().scrollTop).toBe(420)
  past()
  await screen.findByRole('heading', { name: 'Vergangene Alarme' })
  expect(scroller().scrollTop).toBe(0)
})

it('the settings stand where they were left for the own area', async () => {
  render(<CrewApp />)
  await home()
  fireEvent.click(screen.getByRole('button', { name: 'Einstellungen' }))
  const row = await screen.findByRole('button', { name: 'Gebiet anpassen' })
  screen.getByRole('main').scrollTop = 130
  fireEvent.click(row)
  await waitFor(() => expect(screen.queryByRole('heading', { name: 'Einstellungen' })).toBeNull())
  act(() => { window.dispatchEvent(new Event('native-back', { cancelable: true })) })
  await screen.findByRole('heading', { name: 'Einstellungen' })
  const page = screen.getByRole('main')
  expect(page.scrollTop).toBe(130)
  // the browser stands elsewhere while the page is short; a late row puts it right, but not after a touch
  const late = async () => { page.scrollTop = 40; page.firstElementChild!.append(document.createElement('i')); await pause(); return page.scrollTop }
  expect(await late()).toBe(130)
  fireEvent.pointerDown(page)
  expect(await late()).toBe(40)
})

/** runs, and the station has the answer */
const coming = (...ids: string[]) => {
  phone.alarms = ids.map((id) => received(id, { rev: 2, answer: 'coming' }))
  api.alarms.mockResolvedValue(ids.map((id) => told(id, { my_answer: 'coming' })))
}

it('an answered alarm goes from the start page with the ✕, also for the next start, until it is answered anew', async () => {
  coming('A')
  render(<CrewApp />)
  const hide = () => screen.findByRole('button', { name: '«Alarm A» ausblenden' }), card = () => screen.queryByRole('button', { name: /Du kommst.*Alarm A/ })
  fireEvent.click(await hide())
  expect(card()).toBeNull()
  fireEvent.click(await screen.findByRole('button', { name: 'Rückgängig' }))
  fireEvent.click(await hide())
  await pause()
  cleanup()
  render(<CrewApp />)
  await home()
  await pause()
  expect(card()).toBeNull()
  past()
  fireEvent.click(await screen.findByRole('button', { name: /Alarm A.*Deine Antwort: Ich komme/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Ändern' }))
  api.alarms.mockResolvedValue([told('A', { my_answer: 'not_coming' })])
  const no = await screen.findByRole<HTMLButtonElement>('button', { name: /Ich komme nicht/ })
  await waitFor(() => expect(no.disabled).toBe(false))
  fireEvent.click(no)
  fireEvent.click(screen.getByRole('button', { name: 'Zurück' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Meine Seite' }))
  await screen.findByRole('button', { name: /Du kommst nicht.*Alarm A/ })
})

it('two alarms put away one after the other have an undo each', async () => {
  coming('A', 'B')
  render(<CrewApp />)
  for (const name of ['A', 'B']) fireEvent.click(await screen.findByRole('button', { name: `«Alarm ${name}» ausblenden` }))
  fireEvent.click((await screen.findAllByRole('button', { name: 'Rückgängig' })).at(-2)!)
  await screen.findByRole('button', { name: /Du kommst.*Alarm A/ })
  expect(screen.queryByRole('button', { name: /Du kommst.*Alarm B/ })).toBeNull()
})

it('the open list of running alarms keeps the two that are left of three', async () => {
  coming('A', 'B', 'C')
  render(<CrewApp />)
  fireEvent.click(await screen.findByRole('button', { name: /3 laufende Einsätze/ }))
  fireEvent.click(await screen.findByRole('button', { name: '«Alarm A» ausblenden' }))
  await screen.findByRole('heading', { name: '2 laufende Einsätze' })
  expect(screen.getAllByRole('button', { name: /Du kommst/ })).toHaveLength(2)
})
