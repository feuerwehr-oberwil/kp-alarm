// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ApiError, apiGet, apiPost } from '../lib/api'
import { confirmDialog } from '../lib/ui'
import { keepDraft, type Mode } from '../ring/ring'
import { RingSheet, WhoComes, type Shown } from './RingSheet'
import { AdminContext, type Admin } from './state'

vi.mock('../lib/api', async (original) => ({ ...await original<typeof import('../lib/api')>(), apiGet: vi.fn(), apiPost: vi.fn() }))
vi.mock('../lib/ui', async (original) => ({ ...await original<typeof import('../lib/ui')>(), confirmDialog: vi.fn(async () => true) }))

const phone = { id: 'd', platform: 'android', app_version: '1', checks: {}, registered: true, muted: false, rings: true, last_seen_at: '2030-01-01T00:00:00Z' }
const data = {
  me: { mode: 'live' },
  groups: [{ key: 'g1', name: 'Gruppe 1', short: null, kind: 'alarm', people: 2 }],
  people: [
    { person_id: 'a', name: 'Muster Anna', groups: ['g1'], rings: true, available: true, devices: [phone] },
    { person_id: 'b', name: 'Beispiel Beat', groups: ['g1'], rings: true, available: true, devices: [] },
  ],
}
const said = { alarm_id: 'x1', mode: 'live', phones: 1, without_phone: 1, not_on_list: 0, repeated: false, outcome: 'partial' }
const sent = () => vi.mocked(apiPost).mock.calls.map(([, body]) => body as { external_ref: string; expected_mode: string })
const onShow = vi.fn()

/** What the server says of one alarm, and the list with its title. */
const answersAre = (answers: object, alarm?: object) => vi.mocked(apiGet).mockImplementation(async (url) => (url.includes('/answers') ? { rev: 1, comparisons: [], not_rung: [], mode: 'live', people: [], ...answers } : [{ ...FIRE, ...alarm }]))

beforeEach(() => {
  localStorage.clear()
  onShow.mockReset()
  vi.mocked(apiGet).mockReset()
  vi.mocked(apiPost).mockReset()
  vi.mocked(confirmDialog).mockClear()
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

const ring = async () => fireEvent.click(await screen.findByRole('button', { name: '1 Telefon alarmieren' }))
/** The sheet with one group and the title «Ablösung»; `address` tells the orders of two tests apart. */
function compose(address: string, mode: Mode = 'live') {
  keepDraft('alarm', null)
  const { unmount } = render(<AdminContext value={{ data: { ...data, me: { mode } } } as unknown as Admin}><RingSheet test={false} onShow={onShow} onClose={() => undefined} /></AdminContext>)
  fireEvent.click(screen.getByRole('button', { name: 'Gruppe 1 · 2' }))
  fireEvent.click(screen.getByRole('button', { name: 'Vorlagen' }))
  fireEvent.click(screen.getByRole('button', { name: 'Ablösung' }))
  fireEvent.change(screen.getByLabelText('Adresse'), { target: { value: address } })
  return unmount
}

const FIRE: Shown = { id: 'x1', title: 'Brand', kind: 'alarm', address: 'Lindenweg 1', dispatched_at: new Date().toISOString() }
const openPerson = vi.fn()
const whoComes = (alarm = FIRE) => render(<AdminContext value={{ data, openPerson } as unknown as Admin}><WhoComes alarm={alarm} onAnother={() => undefined} onClose={() => undefined} /></AdminContext>)

it('says who is left out before the order, and hands on how it went', async () => {
  vi.mocked(apiPost).mockResolvedValue(said)
  compose('Lindenweg 7')
  expect(screen.getByText('1 ohne Telefon')).toBeTruthy()
  await ring()
  await waitFor(() => expect(onShow).toHaveBeenCalledWith(expect.objectContaining({ id: 'x1', order: expect.objectContaining({ outcome: 'partial' }) })))
})

it('repeats an unanswered order under its reference, and makes a new one for a changed order', async () => {
  vi.mocked(apiPost).mockRejectedValue(new ApiError(0, ''))
  compose('Lindenweg 8')
  await ring()
  await screen.findByText(/Kein Telefon klingelt zweimal/)
  await ring()
  await waitFor(() => expect(sent()).toHaveLength(2))
  await waitFor(() => expect(screen.getByRole('button', { name: '1 Telefon alarmieren' })).toHaveProperty('disabled', false))
  fireEvent.click(screen.getByRole('button', { name: 'Vorlagen' }))
  fireEvent.click(screen.getByRole('button', { name: 'Nachalarm' }))
  await ring()
  await waitFor(() => expect(sent()).toHaveLength(3))
  const [first, second, third] = sent().map((b) => b.external_ref)
  expect(second).toBe(first)
  expect(third).not.toBe(first)
})

it('says «perhaps sent» when the database did not answer, and repeats under the same reference', async () => {
  vi.mocked(apiPost).mockRejectedValueOnce(new ApiError(503, '', 'unknown')).mockResolvedValue({ ...said, repeated: true })
  compose('Lindenweg 9')
  await ring()
  await screen.findByText(/^Vielleicht gesendet/)
  await ring()
  await waitFor(() => expect(onShow).toHaveBeenCalled())
  const [first, second] = sent()
  expect(second.external_ref).toBe(first.external_ref)
})

it('sends a test as a test, and tells where it arrived instead of who comes', async () => {
  vi.mocked(apiPost).mockResolvedValue(said)
  const groups = [{ ...data.groups[0], kind: 'test' }]
  const { unmount } = render(<AdminContext value={{ data: { ...data, groups } } as unknown as Admin}><RingSheet test onShow={onShow} onClose={() => undefined} /></AdminContext>)
  await ring()
  await waitFor(() => expect(onShow).toHaveBeenCalled())
  expect(sent()[0]).toMatchObject({ kind: 'test', group_keys: ['g1'] })
  unmount()
  // an iPhone that says «rang» only got the notice
  answersAre({ counts: { coming: 1, not_coming: 0, open: 1 }, people: [{ person_id: 'a', name: 'Muster Anna', answer: 'coming', sign: 'answered' }, { person_id: 'b', name: 'Beispiel Beat', answer: null, received: true, rang: true, sign: 'shown' }] }, { kind: 'test' })
  whoComes(vi.mocked(onShow).mock.calls[0][0])
  expect(await screen.findByText('1 gehört · 0 klingelten · 2 von 2 angekommen')).toBeTruthy()
  expect(screen.getByRole('button', { name: /Beispiel Beat/ }).textContent).toContain('angekommen')
  expect(screen.queryByText(/Wer kommt|kommen ·/)).toBeNull()
})

it('keeps that reference over a reload for ten minutes, then says that it is a new alarm', async () => {
  vi.mocked(apiPost).mockRejectedValue(new ApiError(0, ''))
  const close = compose('Lindenweg 5')
  await ring()
  await screen.findByText(/innert 10 Minuten/)
  close()
  vi.resetModules()
  const reloaded = await import('../ring/ring')
  const { external_ref, expected_mode, ...text } = sent()[0]
  await expect(reloaded.sendOrder((body) => apiPost('', body), text as never, 'live')).rejects.toThrow()
  expect(sent()[1]).toMatchObject({ external_ref, expected_mode })

  const later = Date.now() + 11 * 60_000
  vi.spyOn(Date, 'now').mockImplementation(() => later)
  vi.mocked(confirmDialog).mockClear()
  compose('Lindenweg 5')
  await ring()
  await waitFor(() => expect(sent()).toHaveLength(3))
  expect(vi.mocked(confirmDialog).mock.calls[0][0].message).toMatch(/neuer Alarm.*zweites Mal/)
  expect(sent()[2].external_ref).not.toBe(external_ref)
})

it('sends the alarm also where the storage of the device is full', async () => {
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new DOMException('full', 'QuotaExceededError') })
  vi.mocked(apiPost).mockResolvedValue(said)
  compose('Lindenweg 6')
  await ring()
  await waitFor(() => expect(onShow).toHaveBeenCalled())
})

it('does not send an order twice that is still under way', async () => {
  let answer = (_: unknown) => {}
  vi.mocked(apiPost).mockReturnValue(new Promise((done) => { answer = done }))
  const close = compose('Lindenweg 2')
  await ring()
  await waitFor(() => expect(apiPost).toHaveBeenCalledTimes(1))
  close()
  compose('Lindenweg 2')
  await ring()
  answer(said)
  await waitFor(() => expect(onShow).toHaveBeenCalled())
  expect(apiPost).toHaveBeenCalledTimes(1)
})

it('asks again with the new mode when the server runs differently than shown, and sends what was confirmed', async () => {
  vi.mocked(apiPost).mockRejectedValueOnce(new ApiError(409, '', 'crew_sender_mode')).mockResolvedValue(said)
  vi.mocked(apiGet).mockImplementation(async (url) => (url.endsWith('/people') ? [] : { mode: 'live' }))
  compose('Lindenweg 3', 'shadow')
  expect(screen.getByText('Probebetrieb: Kein Telefon klingelt.')).toBeTruthy()
  await ring()
  await waitFor(() => expect(onShow).toHaveBeenCalled())
  const asked = vi.mocked(confirmDialog).mock.calls.map(([o]) => o.message)
  expect(asked).toEqual([expect.stringMatching(/Probebetrieb: Kein Telefon klingelt/), expect.stringMatching(/läuft jetzt anders.*nicht zurückrufen/)])
  expect(sent().map((b) => b.expected_mode)).toEqual(['shadow', 'live'])
})

it('says how old the answers are as soon as the server does not answer, and stops when it does', async () => {
  answersAre({ counts: { coming: 3, not_coming: 0, open: 1 } })
  whoComes()
  await screen.findByText('3 kommen · 0 nicht · 1 offen')
  expect(screen.queryByText(/Keine Verbindung/)).toBeNull()
  const later = Date.now() + 10_000
  vi.spyOn(Date, 'now').mockImplementation(() => later)
  const look = () => fireEvent(document, new Event('visibilitychange'))
  vi.mocked(apiGet).mockRejectedValueOnce(new ApiError(0, ''))
  look()
  await screen.findByText(/^Keine Verbindung · Stand \d\d:\d\d Uhr$/)
  vi.mocked(Date.now).mockImplementation(() => later + 10_000)
  look()
  await waitFor(() => expect(screen.queryByText(/Keine Verbindung/)).toBeNull())
})

it('does not promise answers while the server was never reached', async () => {
  vi.mocked(apiGet).mockRejectedValue(new ApiError(0, ''))
  whoComes()
  await screen.findByText('Server nicht erreichbar')
  expect(screen.queryByText('Die Antworten erscheinen hier.')).toBeNull()
})

it('asks with the names of the groups, the number of phones and who is left out', async () => {
  vi.mocked(apiPost).mockResolvedValue(said)
  compose('Lindenweg 10')
  await ring()
  expect(vi.mocked(confirmDialog).mock.calls[0][0]).toMatchObject({ title: 'Gruppe 1 alarmieren?', lead: '1 Telefon · 1 ohne Telefon', message: expect.not.stringMatching(/laut|stumm/) })
  await waitFor(() => expect(onShow).toHaveBeenCalled())
})

it('keeps the words of a closed form for ten minutes, until they are dropped', () => {
  const close = compose('Lindenweg 11')
  const reopen = (after: number) => {
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })
    const at = Date.now() + after
    vi.spyOn(Date, 'now').mockReturnValue(at)
    cleanup()
    render(<AdminContext value={{ data } as unknown as Admin}><RingSheet test={false} onShow={onShow} onClose={() => undefined} /></AdminContext>)
    return (screen.getByLabelText('Adresse') as HTMLInputElement).value
  }
  expect(reopen(9 * 60_000)).toBe('Lindenweg 11')
  expect(reopen(11 * 60_000)).toBe('')
  close()
  cleanup()
  compose('Lindenweg 12')
  expect(reopen(0)).toBe('Lindenweg 12')
  fireEvent.click(screen.getByRole('button', { name: 'Verwerfen' }))
  expect((screen.getByLabelText('Adresse') as HTMLInputElement).value).toBe('')
  expect(reopen(0)).toBe('')
})

it('names first whom the alarm did not reach, with the reason, and opens the person', async () => {
  answersAre({ counts: { coming: 0, not_coming: 0, open: 2 }, not_rung: [{ person_id: 'b', name: 'Beispiel Beat', reason: 'no_phone' }], people: [{ answer: null, sign: 'nothing', person_id: 'b', name: 'Beispiel Beat' }, { answer: null, sign: 'shown', person_id: 'a', name: 'Muster Anna' }] })
  whoComes()
  fireEvent.click(await screen.findByRole('button', { name: '1 nicht erreicht' }))
  fireEvent.click(screen.getByRole('button', { name: /Beispiel Beat.*kein Telefon/ }))
  expect(openPerson).toHaveBeenCalledWith('b')
})

it('ends the alarm under the title and address of the revision that it shows', async () => {
  vi.mocked(apiPost).mockResolvedValue(undefined)
  answersAre({ rev: 2, counts: { coming: 0, not_coming: 0, open: 1 } }, { title: 'Brand gross', address: 'Lindenweg 9' })
  whoComes()
  await screen.findByText('Lindenweg 9')
  fireEvent.click(screen.getByRole('button', { name: 'Alarm beenden' }))
  await waitFor(() => expect(apiPost).toHaveBeenCalledWith(expect.stringContaining('/alarms/x1/end'), { rev: 2 }))
  expect(vi.mocked(confirmDialog).mock.calls[0][0].title).toBe('Brand gross, Lindenweg 9')
  // the title is asked for after the revision, so it is never the older one
  expect(vi.mocked(apiGet).mock.calls.slice(0, 2).map(([url]) => url.includes('/answers'))).toEqual([true, false])
})

it('shows who was left out as away apart from whom the alarm did not reach', async () => {
  answersAre({ counts: { coming: 0, not_coming: 0, open: 1 }, not_rung: [{ person_id: 'b', name: 'Beispiel Beat', reason: 'away' }], people: [{ answer: null, sign: 'shown', person_id: 'a', name: 'Muster Anna' }] })
  whoComes()
  fireEvent.click(await screen.findByRole('button', { name: '1 abwesend, nicht alarmiert' }))
  expect(screen.getByRole('button', { name: /Beispiel Beat/ }).textContent).toContain('abwesend')
  expect(screen.queryByText(/nicht erreicht/)).toBeNull()
})
