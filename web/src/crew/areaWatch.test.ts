// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { idbDel, idbGet } from '../lib/idb'
import type { CrewPhonePlugin } from '../lib/native/crewPhone'
import type { CrewApi } from './api'
import type { Area } from './area'
import { fakeLocks } from './oneAtATime.test-utils'
import { setSignInMark } from './start'
import { createCrewStore } from './store'

const A: Area = [[[7, 47], [7.1, 47], [7.1, 47.1]]]
const B: Area = [[[8, 47], [8.1, 47], [8.1, 47.1]]]
const corner = (areas: { coordinates: number[][][][] } | null) => areas && areas.coordinates[0][0][0][0]
const pause = () => new Promise((done) => setTimeout(done, 40))
const never = () => new Promise<never>(() => undefined)

/** A signed-in member whose phone watches the station's boundary (its corner is 9). */
async function member() {
  const wrote: unknown[] = []
  const said = { on: true, version: undefined as string | null | undefined }
  const part = {
    state: vi.fn(async () => ({ deviceId: 'd', registered: true, checks: { location: true }, sound: 'pager', area: { on: said.on, inside: null, version: said.version }, waiting: 0, muted: false })),
    setAreas: vi.fn(async ({ areas, version }: { areas: Parameters<typeof corner>[0]; version?: string | null }) => { Object.assign(said, { on: !!areas, version }); wrote.push(corner(areas)) }),
    stop: vi.fn(async () => { said.on = false; wrote.push('stop') }),
    alarms: async () => ({ alarms: [] }), register: async () => undefined, addListener: async () => ({ remove: async () => undefined }),
  }
  const me = { person: { id: 'p', name: 'Muster Eva' }, alarms_open: [], home_area_version: 'v' as string | null }
  const home = { version: 'v', area: { type: 'Polygon', coordinates: [[[9, 47], [9.1, 47], [9.1, 47.1], [9, 47]]] } }
  const api = { me: async () => ({ ...me }), alarms: async () => [], signIn: async () => undefined, signOut: async () => undefined, homeArea: vi.fn(async () => home) }
  const store = createCrewStore(api as unknown as CrewApi, part as unknown as CrewPhonePlugin)
  await store.refresh()
  await store.area!.turnOn()
  await pause()
  wrote.length = 0
  return { store, area: store.area!, part, api, me, wrote }
}

beforeEach(async () => {
  vi.stubGlobal('navigator', Object.assign(Object.create(navigator) as object, { locks: fakeLocks() }))
  await Promise.all(['crew.kept', 'crew.owed', 'crew.homeArea', 'crew.ownArea', 'crew.areaGiven'].map(idbDel))
})
afterEach(() => { vi.unstubAllGlobals(); setSignInMark(null) })

it('the last of several taps counts, and an area drawn before an «off» is still kept', async () => {
  const { area, wrote } = await member()
  await Promise.all([area.save(A), area.save(B), area.turnOff()])
  expect(wrote).toEqual([null])
  expect(await idbGet('crew.ownArea')).toEqual(B)
  await area.turnOn()
  expect(wrote).toEqual([null, 8])
})

it('an own area does not wait for a boundary that does not come', async () => {
  const { store, area, api, me, wrote } = await member()
  me.home_area_version = 'w'
  api.homeArea.mockImplementation(never)
  await store.refresh()
  expect(await area.save(A)).toBe(true)
  expect(wrote).toEqual([7])
})

it('a tap that waits for the boundary gives way to a later one', async () => {
  const { store, area, api, me, wrote } = await member()
  await area.turnOff()
  wrote.length = 0
  me.home_area_version = 'w'
  let load = (_: unknown) => {}
  api.homeArea.mockImplementation(() => new Promise((done) => { load = done as typeof load }))
  await store.refresh()
  const on = area.turnOn()
  await pause()
  await area.save(A)
  load({ version: 'w', area: { type: 'Polygon', coordinates: [[[10, 47], [10.1, 47], [10.1, 47.1], [10, 47]]] } })
  await on
  await pause()
  // «on» holds for the drawn area too
  expect(wrote).toEqual([7])
})

it.each(['before the write', 'in the middle of it'])('a sign-out is the last word on the phone, and nothing of the member stays (%s)', async (when) => {
  const { store, area, part, wrote } = await member()
  let go = () => {}
  if (when === 'before the write') {
    const { state } = part, now = await state()
    part.state.mockImplementationOnce(() => new Promise((done) => { go = () => done(now) }))
  } else part.setAreas.mockImplementationOnce(({ areas }) => new Promise((done) => { go = () => { wrote.push(corner(areas)); done() } }))
  const saved = when === 'before the write' ? area.save(A) : area.turnOn()
  await pause()
  const out = store.signOut()
  await pause()
  go()
  await Promise.all([out, saved])
  await pause()
  expect(wrote.at(-1)).toBe('stop')
  expect(await idbGet('crew.ownArea')).toBeNull()
})

it('a tap of the member before writes nothing for the next one', async () => {
  const { store, area, api, me, wrote } = await member()
  await area.turnOff()
  me.home_area_version = 'w'
  let load = (_: unknown) => {}
  api.homeArea.mockImplementation(() => new Promise((done) => { load = done as typeof load }))
  await store.refresh()
  const on = area.turnOn()
  await pause()
  me.person = { id: 'q', name: 'Beispiel Max' }
  await store.signIn('invite')
  wrote.length = 0
  load({ version: 'w', area: { type: 'Polygon', coordinates: [[[10, 47], [10.1, 47], [10.1, 47.1], [10, 47]]] } })
  expect(await on).toBe(false)
  await pause()
  expect(wrote).toEqual([])
})

it('a phone that does not answer holds nobody up: the tap fails, and the next one goes through', async () => {
  const { area, part, wrote } = await member()
  part.state.mockImplementationOnce(never)
  const saved = area.save(A)
  await expect(saved).rejects.toMatchObject({ name: 'TimeoutError' })
  expect(await idbGet('crew.ownArea')).toBeNull()
  await area.turnOff()
  expect(wrote).toEqual([null])
})

it.each(['refuses', 'takes without a word'])('a shape that the phone %s is not kept, and the phone watches the one before', async (how) => {
  const { area, part, wrote } = await member()
  await area.save(A)
  wrote.length = 0
  part.setAreas.mockImplementationOnce(async ({ areas }) => {
    if (how === 'refuses') throw new Error('no')
    wrote.push(corner(areas))
    await never()
  })
  await expect(area.save(B)).rejects.toThrow()
  await pause()
  expect(await idbGet('crew.ownArea')).toEqual(A)
  expect(wrote.at(-1)).toBe(7)
})

it('a shape that a phone without a watch did not confirm leaves it without one', async () => {
  const { store, area, part, me, wrote } = await member()
  await area.turnOff()
  me.home_area_version = null
  await store.refresh()
  part.setAreas.mockImplementationOnce(async ({ areas }) => { wrote.push(corner(areas)); throw new Error('no') })
  await expect(area.save(A)).rejects.toThrow()
  await pause()
  expect(await idbGet('crew.ownArea')).toBeNull()
  expect(wrote.at(-1)).toBeNull()
})

it('believes the phone about the boundary that it watches', async () => {
  const { store, part, wrote } = await member()
  // it lost the station's new one, for example to an older copy of its data
  part.state.mockImplementation(async () => ({ deviceId: 'd', registered: true, checks: { location: true }, sound: 'pager', area: { on: true, inside: null, version: 'old' }, waiting: 0, muted: false }))
  await store.refresh()
  await pause()
  expect(wrote).toEqual([9])
})
