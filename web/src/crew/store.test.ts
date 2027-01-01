// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../lib/api'
import { idbDel, idbKeys } from '../lib/idb'
import type { CrewPhoneAlarm, CrewPhonePlugin, CrewPhoneState } from '../lib/native/crewPhone'
import { serverNowIso } from '../lib/serverClock'
import { crewApi, type CrewApi } from './api'
import type { Me, ServerAlarm } from './types'
import { CHANGING, isMemberPhone, setSignInMark, SIGN_IN, signInMark } from './start'
import { fakeLocks } from './oneAtATime.test-utils'
import { createCrewStore } from './store'

/** Answered: nobody signs in while one waits for an answer. */
const alarm = (more: Partial<ServerAlarm> = {}): ServerAlarm => ({
  id: 'a', rev: 1, kind: 'alarm', title: 'Brand', address: '', text: '', lat: null, lng: null, groups: [], dispatched_at: serverNowIso(), closed_at: null, my_answer: 'coming',
  counts: { coming: 0, not_coming: 0, open: 1 }, coming: null, alarm_groups: null, next_group: null, ...more,
})
const open = async () => [alarm({ my_answer: null })]
const me = { person: { id: 'p', name: 'Muster Eva' }, alarms_open: [alarm()] } as unknown as Me
const station = (more: Partial<CrewApi> = {}) => ({ me: async () => me, alarms: async () => [alarm()], signIn: async () => undefined, signOut: async () => undefined, ...more }) as unknown as CrewApi
/** what the station itself says to a session that ended */
const signedOut = async () => { throw new ApiError(401, 'Nicht angemeldet', 'signed_out') }
/** the station's requests, answered by whatever stands before it */
const answersWith = (status: number, body: string) => vi.stubGlobal('fetch', vi.fn(async () => new Response(body, { status })))
const unreached = async () => { throw new ApiError(0, '') }
const other = { person: { id: 'q', name: 'Beispiel Max' }, alarms_open: [alarm()] } as unknown as Me
const PHONE: CrewPhoneState = { deviceId: 'd', registered: true, checks: { notifications: true, loud: true, battery: true, location: true }, sound: 'pager', area: { on: false, inside: null }, waiting: 0, muted: false }
const received: CrewPhoneAlarm = { id: 'a', rev: 1, kind: 'alarm', title: 'Brand', address: '', text: '', group: '', lat: null, lng: null, received_at: serverNowIso(), rang: true, answer: 'coming' }

function phonePart(more: Partial<CrewPhonePlugin> = {}) {
  const heard: Record<string, (o: never) => void> = {}
  const part = {
    state: async () => PHONE, alarms: async () => ({ alarms: [received] }), register: async () => undefined, chooseSound: async () => undefined, stop: vi.fn(async () => undefined), answer: vi.fn(async (): Promise<{ sent: boolean; refused?: boolean }> => ({ sent: true })),
    addListener: async (event: string, listener: (o: never) => void) => { heard[event] = listener; return { remove: async () => undefined } }, ...more,
  }
  return { part: part as unknown as CrewPhonePlugin & typeof part, heard }
}

const queued = async () => (await idbKeys('crew.pending.')) ?? []
const hidden = async () => (await idbKeys('crew.putAway.')) ?? []
const hangs = () => new Promise<never>(() => undefined)
const listened = vi.spyOn(window, 'addEventListener')

beforeEach(async () => {
  localStorage.clear()
  await Promise.all(['crew.kept', 'crew.owed', ...await queued(), ...await hidden()].map(idbDel))
})
// each store stands for a tab: those of the test before are closed
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.mocked(AbortSignal.timeout).mockRestore?.()
  for (const [event, listener] of listened.mock.calls) if (event === 'storage') window.removeEventListener(event, listener as EventListener)
  listened.mockClear()
})

describe('what the member\'s part knows', () => {
  it('has the alarm from the phone before the station answers', async () => {
    const store = createCrewStore(station({ me: () => new Promise(() => undefined) }), phonePart().part)
    store.subscribe(() => undefined)
    void store.refresh()
    await vi.waitFor(() => expect(store.get()).toMatchObject({ ready: true, me: null, alarms: [{ id: 'a', counts: null }] }))
  })

  it('never puts the status back with a read that began before the station confirmed a tap', async () => {
    const status = (available: boolean) => ({ available }) as Me['status']
    let list = async () => [alarm()]
    const store = createCrewStore(station({ me: async () => ({ ...me, status: status(false) }), alarms: () => list() }), null)
    await store.refresh()
    let answer = (_: ServerAlarm[]) => undefined as void
    list = () => new Promise((done) => { answer = done })
    const read = store.refresh()
    await new Promise((done) => setTimeout(done, 20))
    await store.changeStatus(async () => status(true))
    answer([alarm()])
    await read
    expect(store.get().me?.status.available).toBe(true)
  })

  it('opens from what it kept, and says that the station was not reached', async () => {
    await createCrewStore(station(), null).refresh()
    const later = createCrewStore(station({ me: unreached }), null)
    await later.refresh()
    expect(later.get()).toMatchObject({ me, reached: false, out: false, alarms: [{ id: 'a' }] })
    expect(later.get().at).toBeGreaterThan(0)
  })

  it('ends on a 401 with everything of the member gone, and on nothing else', async () => {
    setSignInMark('m')
    const { part } = phonePart()
    const refuse = (status: number) => async () => { throw new ApiError(status, '') }
    const store = createCrewStore(station({ me: refuse(503) }), part)
    await store.refresh()
    expect([store.get().out, isMemberPhone()]).toEqual([false, true])
    expect(part.stop).not.toHaveBeenCalled()

    const ended = createCrewStore(station({ me: signedOut }), part)
    await ended.refresh()
    expect(ended.get()).toMatchObject({ out: true, me: null })
    expect([vi.mocked(part.stop).mock.calls.length, isMemberPhone()]).toEqual([1, false])
  })

  it.each([
    ['the station', '{"detail":{"code":"signed_out","message":"Nicht angemeldet"}}', true],
    ['a proxy', 'Unauthorized', false], ['a proxy with JSON', '{"detail":"Unauthorized"}', false], ['a login page', '<html><body>Login</body></html>', false],
  ])('a 401 of /me from %s ends the sign-in and the ringing only if it is the station\'s own', async (_, body, ends) => {
    setSignInMark('m')
    answersWith(401, body)
    const { part } = phonePart()
    const store = createCrewStore(station({ me: crewApi.me, signOut: crewApi.signOut }), part)
    await store.refresh()
    expect(part.stop).toHaveBeenCalledTimes(ends ? 1 : 0)
    expect([store.get().out, isMemberPhone(), store.get().reached]).toEqual([ends, !ends, ends])
  })

  it('keeps everything and lets the phone ring when the station does not know the sign-in', async () => {
    setSignInMark('m')
    const { part } = phonePart()
    const api = station()
    const store = createCrewStore(api, part)
    await store.refresh()
    api.me = async () => { throw new ApiError(401, '', 'session_unknown') }
    await store.refresh()
    expect(part.stop).not.toHaveBeenCalled()
    expect(store.get()).toMatchObject({ out: false, unknown: true, me, alarms: [{ id: 'a' }] })
    // a used link must not make it silent either
    api.signIn = async () => { throw new ApiError(410, '') }
    await expect(store.signIn('used')).rejects.toMatchObject({ status: 410 })
    expect(part.stop).not.toHaveBeenCalled()
    api.signIn = async () => { api.me = async () => me; return new Response() }
    expect(await store.signIn('new')).toBe(0)
    expect(store.get()).toMatchObject({ unknown: false, me })
  })

  it('stays signed in when another route says «Nicht angemeldet» and /me does not', async () => {
    setSignInMark('m')
    const { part } = phonePart()
    const store = createCrewStore(station({ alarms: signedOut }), part)
    await store.refresh()
    expect(part.stop).not.toHaveBeenCalled()
    expect(store.get()).toMatchObject({ out: false, reached: false })
  })

  it('takes the sign-out as heard only from the station itself', async () => {
    const store = createCrewStore(station({ signOut: crewApi.signOut }), null)
    await store.refresh()
    answersWith(401, 'Unauthorized')
    await store.signOut()
    expect(store.get()).toMatchObject({ out: true, ending: true })
    answersWith(401, '{"detail":{"code":"signed_out","message":"Nicht angemeldet"}}')
    await store.refresh()
    expect(store.get()).toMatchObject({ out: true, ending: false })
  })

  it('a refusal from before the sign-in does not end the new session', async () => {
    let refuse = (_: ApiError) => {}
    const first = new Promise<Me>((_, reject) => { refuse = reject })
    const answers = [() => first, async () => me]
    const store = createCrewStore(station({ me: () => (answers.shift() ?? (async () => me))() }), null)
    const old = store.refresh()
    await vi.waitFor(() => expect(answers).toHaveLength(1))
    await store.signIn('invite')
    refuse(new ApiError(401, 'Nicht angemeldet', 'signed_out'))
    await old
    expect(store.get()).toMatchObject({ out: false, me })
  })

  it('lets the phone go before the next member signs in, and registers it after', async () => {
    const done: string[] = []
    const note = (what: string) => async () => { done.push(what) }
    const { part } = phonePart({ stop: note('stop'), register: note('register') })
    await createCrewStore(station({ signIn: note('signIn') as never }), part).signIn('invite')
    expect(done).toEqual(['stop', 'signIn', 'register'])
  })

  it('hands in no invite while the phone still holds the member before', async () => {
    setSignInMark('m')
    const signIn = vi.fn()
    const store = createCrewStore(station({ signIn }), phonePart({ stop: async () => { throw new Error('not all of it is gone') } }).part)
    await store.refresh()
    await expect(store.signIn('invite')).rejects.toThrow('not all of it is gone')
    expect(signIn).not.toHaveBeenCalled()
    expect(store.get()).toMatchObject({ out: false, me })
  })

  it.each([0, 401, 503])('never lets the phone go while the station does not answer (%i)', async (status) => {
    const signIn = vi.fn()
    const { part } = phonePart()
    const api = station({ signIn })
    const store = createCrewStore(api, part)
    await store.refresh()
    const mark = signInMark()
    api.me = async () => { throw new ApiError(status, '') }
    await expect(store.signIn('invite')).rejects.toMatchObject({ status: 0 })
    expect(part.stop).not.toHaveBeenCalled()
    expect(signIn).not.toHaveBeenCalled()
    expect([signInMark(), store.get().out, store.get().me]).toEqual([mark, false, me])
  })

  it('lets the phone ring again at once when the sign-in fails, and as it was before once the station confirms the member', async () => {
    const register = vi.fn(async () => undefined), setMuted = vi.fn(async () => PHONE)
    const { part } = phonePart({ state: async () => ({ ...PHONE, muted: true }), register, setMuted })
    const api = station({ signIn: async () => { api.me = unreached; throw new ApiError(0, '') } })
    const store = createCrewStore(api, part)
    await store.refresh()
    register.mockClear()
    await expect(store.signIn('lost')).rejects.toThrow()
    expect([register.mock.calls.length, setMuted.mock.calls.length]).toEqual([1, 0])
    api.me = async () => me
    await store.refresh()
    expect(setMuted).toHaveBeenCalledWith({ muted: true })
  })

  it('gives a stalled sign-in ten seconds, then the phone rings again without waiting for the station', async () => {
    const limits: { ms: number; end: () => void }[] = []
    vi.spyOn(AbortSignal, 'timeout').mockImplementation((ms) => { const c = new AbortController(); limits.push({ ms, end: () => c.abort() }); return c.signal })
    vi.stubGlobal('fetch', vi.fn((_: string, { signal }: RequestInit) => new Promise((__, reject) => signal?.addEventListener('abort', () => reject(new Error('aborted'))))))
    const register = vi.fn(async () => undefined)
    const { part } = phonePart({ register })
    const api = station({ signIn: crewApi.signIn })
    const store = createCrewStore(api, part)
    await store.refresh()
    register.mockClear()
    const signing = store.signIn('invite')
    await vi.waitFor(() => expect(limits).toHaveLength(1))
    expect([limits[0].ms, vi.mocked(part.stop).mock.calls.length, register.mock.calls.length]).toEqual([10_000, 1, 0])
    api.me = hangs
    limits[0].end()
    await vi.waitFor(() => expect(register).toHaveBeenCalledOnce())
    await expect(signing).rejects.toMatchObject({ status: 0 })
    expect(store.get()).toMatchObject({ out: false, me })
  })

  it('changes no sign-in while an alarm waits for an answer', async () => {
    const signIn = vi.fn()
    const { part } = phonePart({ alarms: async () => ({ alarms: [{ ...received, answer: undefined }] }) })
    const store = createCrewStore(station({ alarms: open, signIn }), part)
    await store.refresh()
    await expect(store.signIn('invite')).rejects.toMatchObject({ status: 0 })
    expect(part.stop).not.toHaveBeenCalled()
    expect(signIn).not.toHaveBeenCalled()
  })

  it.each([['the same member', me, 1], ['another member', other, 0]])('signs the phone on again after the app was closed in the middle of a sign-in: %s', async (_, now, muted) => {
    const { part } = phonePart({ state: async () => ({ ...PHONE, muted: true, sound: 'horn' }) })
    const api = station({ signIn: hangs })
    const store = createCrewStore(api, part)
    await store.refresh()
    void store.signIn('invite')
    await vi.waitFor(() => expect(part.stop).toHaveBeenCalled())

    api.me = async () => now
    const register = vi.fn(async () => undefined), setMuted = vi.fn(async () => PHONE), chooseSound = vi.fn(async () => undefined)
    const next = createCrewStore(api, phonePart({ register, setMuted, chooseSound }).part)
    await next.refresh()
    expect(register).toHaveBeenCalledOnce()
    expect(setMuted).toHaveBeenCalledTimes(muted)
    expect(chooseSound.mock.calls).toEqual(muted ? [[{ id: 'horn' }]] : [])
    expect(isMemberPhone()).toBe(true)
  })

  it('is the new member when the station took the invite and only its answer got lost', async () => {
    const setMuted = vi.fn()
    const { part } = phonePart({ state: async () => ({ ...PHONE, muted: true }), setMuted })
    const api = station({ signIn: async () => { api.me = async () => other; throw new ApiError(0, '') } })
    const store = createCrewStore(api, part)
    await store.refresh()
    await store.signIn('invite')
    expect(store.get()).toMatchObject({ out: false, me: other })
    expect(setMuted).not.toHaveBeenCalled()
  })

  it('signs out here at once without a network, and tells the station later', async () => {
    const signOut = vi.fn(async (): Promise<Response> => { throw new ApiError(0, '') })
    const store = createCrewStore(station({ signOut }), null)
    await store.refresh()
    await store.signOut()
    expect(store.get()).toMatchObject({ out: true, ending: true, me: null, alarms: [] })
    expect(isMemberPhone()).toBe(false)
    // the next start does not take the session up again, it ends it
    signOut.mockResolvedValue(new Response())
    const later = createCrewStore(station({ signOut }), null)
    await later.refresh()
    expect(later.get()).toMatchObject({ out: true, ending: false, me: null })
    expect(signInMark()).toBeNull()
  })

  it('shows nothing that the phone says only after the sign-out', async () => {
    let say = (_: { alarms: CrewPhoneAlarm[] }) => {}
    const { part, heard } = phonePart()
    const store = createCrewStore(station(), part)
    await store.refresh()
    part.alarms = () => new Promise((done) => { say = done })
    heard.state({} as never)
    await store.signOut()
    say({ alarms: [received] })
    await new Promise((done) => setTimeout(done))
    expect(store.get()).toMatchObject({ out: true, alarms: [] })
  })

  it('says to the station which words the answer was given to', async () => {
    const answer = vi.fn(async () => alarm({ my_answer: 'coming' }))
    const store = createCrewStore(station({ answer, alarms: open }), null)
    await store.refresh()
    await store.answer('a', 'coming', { rev: 7, test: false })
    expect(answer).toHaveBeenCalledWith('a', expect.objectContaining({ answer: 'coming', rev: 7, test: false }))
  })

  it('never sends a waiting answer as the member who signed in after, in this tab or another', async () => {
    const answer = vi.fn(async (): Promise<ServerAlarm> => { throw new ApiError(0, '') })
    const api = station({ answer, alarms: open })
    const store = createCrewStore(api, null)
    await store.refresh()
    await store.answer('a', 'not_coming')
    expect(answer).toHaveBeenCalledOnce()
    // the cookie is another member's although nothing here says so
    api.me = async () => other
    await store.refresh()
    expect(answer).toHaveBeenCalledOnce()
    expect(store.get()).toMatchObject({ me: other, alarms: [{ answer: null }] })
  })

  it('keeps the answer that another tab put there, and takes away only the one the station took', async () => {
    let answer: CrewApi['answer'] = unreached
    const api = station({ alarms: async () => [alarm(), alarm({ id: 'b' })], answer: (...a) => answer(...a) })
    const old = createCrewStore(api, null), tab = createCrewStore(api, null)
    await old.refresh()
    await tab.refresh()
    await tab.answer('a', 'coming')
    await old.answer('b', 'not_coming')
    expect(await queued()).toHaveLength(2)
    answer = async (id) => { if (id === 'b') throw new ApiError(0, ''); return alarm({ my_answer: 'coming' }) }
    await old.refresh()
    expect(await queued()).toEqual([expect.stringContaining('.b.')])
  })

  it('keeps every alarm that two tabs put away, until the sign-out', async () => {
    const api = station({ alarms: async () => [alarm(), alarm({ id: 'b' })] })
    const old = createCrewStore(api, null), tab = createCrewStore(api, null)
    await old.refresh()
    await tab.refresh()
    for (const [store, id] of [[tab, 'a'], [old, 'b']] as const) store.putAway(store.get().alarms.find((a) => a.id === id)!, true)
    await vi.waitFor(async () => expect(await hidden()).toHaveLength(2))
    const again = createCrewStore(api, null)
    await again.refresh()
    expect(again.get().alarms.map((a) => a.away)).toEqual([true, true])
    // this tab was open before, and does not know that the other one put «a» away
    await old.answer('a', 'coming').catch(() => undefined)
    await vi.waitFor(async () => expect(await hidden()).toEqual(['crew.putAway.b']))
    await again.signOut()
    expect(await hidden()).toEqual([])
  })

  it('shows an alarm at once although the device does not say what was put away', async () => {
    const all = vi.spyOn(IDBObjectStore.prototype, 'getAllKeys').mockImplementation(() => ({}) as IDBRequest<IDBValidKey[]>)
    const store = createCrewStore(station({ me: hangs }), phonePart().part)
    store.subscribe(() => undefined)
    await vi.waitFor(() => expect(store.get()).toMatchObject({ ready: true, alarms: [{ id: 'a' }] }))
    all.mockRestore()
  })

  it('leaves the new sign-in of another tab alone when a refusal of before comes late', async () => {
    let refuse = (_: ApiError) => {}
    const api = station()
    const store = createCrewStore(api, null)
    await store.refresh()
    let asked = false
    api.me = () => new Promise((_, reject) => { asked = true; refuse = reject })
    const old = store.refresh()
    await vi.waitFor(() => expect(asked).toBe(true))
    setSignInMark('next')
    refuse(new ApiError(401, 'Nicht angemeldet', 'signed_out'))
    await old
    expect(signInMark()).toBe('next')
  })

  it.each(['this tab', 'another tab'])('ends the old session once, and before the next sign-in (%s)', async (where) => {
    vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { locks: fakeLocks() }))
    const done: string[] = []
    let ended = () => {}
    const signOut = vi.fn(() => new Promise<Response>((ok) => { ended = () => { done.push('ended'); ok(new Response()) } }))
    const api = station({ signOut, signIn: async () => { done.push('signIn'); return new Response() } })
    const store = createCrewStore(api, null), tab = where === 'this tab' ? store : createCrewStore(api, null)
    await store.refresh()
    const out = store.signOut()
    await vi.waitFor(() => expect(signOut).toHaveBeenCalled())
    const retry = store.refresh(), next = tab.signIn('invite')
    await new Promise((go) => setTimeout(go, 20))
    expect([signOut.mock.calls.length, done]).toEqual([1, []])
    ended()
    await Promise.all([out, retry, next])
    expect([signOut.mock.calls.length, done]).toEqual([1, ['ended', 'signIn']])
    expect(tab.get()).toMatchObject({ out: false, me })
  })

  it('says how many answers wait before it uses an invite, and the same member keeps them in a browser', async () => {
    let answer: CrewApi['answer'] = unreached
    const signIn = vi.fn(async () => new Response())
    const store = createCrewStore(station({ signIn, answer: (...a) => answer(...a) }), null)
    await store.refresh()
    await store.answer('a', 'coming')
    expect(await store.signIn('invite')).toBe(1)
    expect(signIn).not.toHaveBeenCalled()
    expect(await store.signIn('invite', true)).toBe(0)
    expect(store.get().alarms[0]).toMatchObject({ answer: 'coming', unsent: true })
    const sent = vi.fn(async () => alarm({ my_answer: 'coming' }))
    answer = sent
    await store.refresh()
    expect(sent).toHaveBeenCalledOnce()
    expect(await queued()).toEqual([])
  })

  it('gives the answers of the member before to nobody else', async () => {
    const answer = vi.fn(unreached)
    const api = station({ answer, signIn: async () => { api.me = async () => other; return new Response() } })
    const store = createCrewStore(api, null)
    await store.refresh()
    await store.answer('a', 'coming')
    const before = answer.mock.calls.length
    await store.signIn('invite', true)
    expect([answer.mock.calls.length, await queued()]).toEqual([before, []])
  })

  it('on a phone lets its queue go out before the invite, and says what is left', async () => {
    let waiting = 1
    const { part } = phonePart({ state: async () => ({ ...PHONE, waiting }) })
    const signIn = vi.fn(async () => new Response())
    const store = createCrewStore(station({ signIn }), part)
    await store.refresh()
    expect(await store.signIn('invite')).toBe(1)
    expect(part.stop).not.toHaveBeenCalled()
    expect(signIn).not.toHaveBeenCalled()
    part.register = async () => { waiting = 0 }
    expect(await store.signIn('invite')).toBe(0)
    expect(signIn).toHaveBeenCalledOnce()
  })

  it.each(['at the start', 'later'])('shows the station\'s alarms while the phone\'s part hangs (%s)', async (when) => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const { part } = phonePart({ alarms: async () => ({ alarms: [] }) })
    const api = station({ alarms: async () => [] })
    const store = createCrewStore(api, part)
    if (when === 'later') await store.refresh()
    Object.assign(part, { state: hangs, alarms: hangs })
    api.alarms = async () => [alarm()]
    void store.refresh()
    await vi.waitFor(async () => { await vi.advanceTimersByTimeAsync(3_000); expect(store.get()).toMatchObject({ ready: true, phoneRead: false, alarms: [{ id: 'a' }] }) })
  })

  it('asks the station while the phone still thinks, and shows its word only after the phone\'s', async () => {
    const { part } = phonePart()
    const api = station()
    const store = createCrewStore(api, part)
    await store.refresh()
    let say = (_: CrewPhoneState) => {}
    part.state = () => new Promise((done) => { say = done })
    const asked = vi.fn(async () => [alarm({ title: 'Brand gross' })])
    api.alarms = asked
    const read = store.refresh()
    await vi.waitFor(() => expect(asked).toHaveBeenCalledOnce())
    expect(store.get().alarms[0].title).toBe('Brand')
    say(PHONE)
    await read
    expect(asked).toHaveBeenCalledOnce()
    expect(store.get().alarms[0].title).toBe('Brand gross')
  })

  it('asks the station again when an answer left the lock screen meanwhile', async () => {
    const { part } = phonePart()
    let has: ServerAlarm['my_answer'] = 'coming'
    const asked = vi.fn(async () => [alarm({ my_answer: has })])
    const store = createCrewStore(station({ alarms: asked }), part)
    await store.refresh()
    asked.mockClear()
    let say = () => {}
    const later = new Promise<void>((done) => { say = done })
    part.alarms = async () => { await later; return { alarms: [{ ...received, answer: 'not_coming' }] } }
    const read = store.refresh()
    await vi.waitFor(() => expect(asked).toHaveBeenCalledOnce())
    has = 'not_coming'
    say()
    await read
    expect(asked).toHaveBeenCalledTimes(2)
    expect(store.get().alarms[0].answer).toBe('not_coming')
  })

  it.each(['with its old word', 'without an answer'])('keeps the newer word of the station when an older look ends after it (%s)', async (how) => {
    const { part } = phonePart({ alarms: async () => ({ alarms: [] }) })
    const api = station({ alarms: async () => [] })
    const store = createCrewStore(api, part)
    await store.refresh()
    const say: ((state: CrewPhoneState) => void)[] = []
    part.state = () => new Promise((done) => { say.push(done) })
    if (how === 'without an answer') api.alarms = unreached
    const older = store.refresh()
    await vi.waitFor(() => expect(say).toHaveLength(1))
    api.alarms = async () => [alarm()]
    const newer = store.refresh()
    await vi.waitFor(() => expect(say).toHaveLength(2))
    say[1](PHONE)
    await newer
    say[0](PHONE)
    await older
    expect(store.get()).toMatchObject({ reached: true, alarms: [{ id: 'a' }] })
  })

  it('shows the list that knows the answer it just sent, also after another look with an older one', async () => {
    const lists: ((list: ServerAlarm[]) => void)[] = []
    let sent = () => {}
    const api = station({ answer: unreached })
    const store = createCrewStore(api, null)
    await store.refresh()
    await store.answer('a', 'coming')
    api.answer = () => new Promise((done) => { sent = () => done(alarm({ my_answer: 'coming' })) })
    const older = store.refresh()
    await new Promise((done) => setTimeout(done, 20))
    api.alarms = () => new Promise((done) => { lists.push(done) })
    api.me = async () => ({ ...me, officer: true })
    const other = store.refresh()
    await vi.waitFor(() => expect(lists).toHaveLength(1))
    sent()
    await vi.waitFor(() => expect(lists).toHaveLength(2))
    lists[0]([alarm({ my_answer: null })])
    await other
    expect(store.get().me?.officer).toBe(true)
    lists[1]([alarm({ my_answer: 'coming' })])
    await older
    expect(store.get()).toMatchObject({ me: { officer: true }, alarms: [{ id: 'a', answer: 'coming' }] })
  })

  it('has asked for the alarms only once the station gave them', async () => {
    const api = station({ alarms: unreached }), asked = vi.fn()
    const store = createCrewStore(api, null)
    void store.asked().then(asked)
    await store.refresh()
    expect(asked).not.toHaveBeenCalled()
    api.alarms = async () => [alarm()]
    await store.refresh()
    expect(asked).toHaveBeenCalledOnce()
  })

  it('lets go when another tab signs in, also while that one waits for the station', async () => {
    const store = createCrewStore(station(), null)
    await store.refresh()
    const changed = () => window.dispatchEvent(new StorageEvent('storage', { key: SIGN_IN }))
    setSignInMark(CHANGING); changed()
    await vi.waitFor(() => expect(store.get()).toMatchObject({ out: true, me: null, alarms: [] }))
    setSignInMark('next'); changed()
    await vi.waitFor(() => expect(store.get()).toMatchObject({ out: false, me }))
  })

  it('registers the phone once at a signed-in start, without holding up the alarm', async () => {
    const register = vi.fn(() => new Promise<void>(() => undefined))
    const store = createCrewStore(station(), phonePart({ register }).part)
    await store.refresh()
    await store.refresh()
    expect(register).toHaveBeenCalledOnce()
    expect(store.get().alarms).toMatchObject([{ id: 'a' }])
  })

  it.each([400, 409, 422])('in a browser says that the station refused an answer (%i), and takes another one', async (status) => {
    let answer: CrewApi['answer'] = async () => { throw new ApiError(status, '') }
    const store = createCrewStore(station({ alarms: open, answer: (...a) => answer(...a) }), null)
    await store.refresh()
    await store.answer('a', 'coming')
    expect(store.get().alarms[0]).toMatchObject({ answer: null, unsent: false, refused: true })
    answer = async () => { throw new ApiError(404, '') }
    await store.answer('a', 'coming')
    expect(store.get().alarms[0]).toMatchObject({ answer: 'coming', unsent: true, refused: false })
  })

  it('on a phone believes its word that the station refused, at once or later', async () => {
    const { part, heard } = phonePart({ answer: async () => ({ sent: false, refused: true }) })
    const store = createCrewStore(station({ alarms: open }), part)
    await store.refresh()
    await store.answer('a', 'coming')
    expect(store.get().alarms[0]).toMatchObject({ answer: null, refused: true })
    part.answer = async () => ({ sent: false })
    part.state = async () => ({ ...PHONE, waiting: 1 })
    await store.answer('a', 'coming')
    expect(store.get().alarms[0]).toMatchObject({ answer: 'coming', unsent: true, refused: false })
    heard.answer({ alarmId: 'a', answer: 'coming', sent: false, refused: true } as never)
    expect(store.get().alarms[0]).toMatchObject({ answer: null, refused: true })
  })

  it('in a browser an answer waits until the station takes it, over a 404 that means «not yet»', async () => {
    let answer: CrewApi['answer'] = async () => { throw new ApiError(404, '') }
    const api = station({ answer: (...a) => answer(...a) })
    const store = createCrewStore(api, null)
    await store.refresh()
    await store.answer('a', 'coming')
    expect(store.get().alarms[0]).toMatchObject({ answer: 'coming', unsent: true })

    answer = async () => alarm({ my_answer: 'coming' })
    api.alarms = async () => [alarm({ my_answer: 'coming' })]
    const nextStart = createCrewStore(api, null)
    await nextStart.refresh()
    expect(nextStart.get().alarms[0]).toMatchObject({ answer: 'coming', unsent: false })
  })

  it('on a phone the answer goes through the phone, which says when it is unsent', async () => {
    const { part } = phonePart()
    part.state = async () => ({ ...PHONE, waiting: 1 })
    const store = createCrewStore(station({ answer: vi.fn() }), part)
    await store.refresh()
    await store.answer('a', 'not_coming')
    expect(part.answer).toHaveBeenCalledWith({ alarmId: 'a', answer: 'not_coming' })
    expect(store.get().alarms[0]).toMatchObject({ answer: 'not_coming', unsent: true })
  })

  it('hears the phone: an alarm that came or was tapped, a tapped message', async () => {
    const { part, heard } = phonePart()
    const store = createCrewStore(station(), part)
    heard.alarm({ id: 'a' } as never)
    await vi.waitFor(() => expect(store.get().called).toEqual({ id: 'a', n: 1 }))
    heard.message({ id: 'of-the-sender' } as never)
    await vi.waitFor(() => expect(store.get().called).toEqual({ id: null, page: 'messages', n: 2 }))
  })
})
