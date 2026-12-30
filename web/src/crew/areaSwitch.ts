// Turning the automatic status on and off, and the member's own area. On = the phone holds a shape to watch.
// Each change of what the phone watches is one turn of `store.areaTurn`; what the network says is asked before it.
import type { Area } from './area'
import type { Crew } from './context'
import { giveArea, keepOwn, ownArea, readArea } from './myArea'

const homeNow = async ({ api, store }: Crew) => (await readArea(api, store.get().me?.home_area_version ?? null)).home

async function hear({ phone, store }: Crew) {
  if (phone) store.setPhone(await phone.state())
  await store.refresh()
}

/** False = there is no shape yet: the station has none and the member drew none. */
export async function turnAreaOn(crew: Crew): Promise<boolean> {
  const { phone, store } = crew
  if (!phone) return false
  const home = await homeNow(crew)
  if (!await store.areaTurn(async () => giveArea(phone, { home, own: await ownArea() }))) return false
  await hear(crew)
  return true
}

/** The phone then says «available» once more by itself. */
export async function turnAreaOff(crew: Crew) {
  await crew.store.areaTurn(async () => crew.phone?.setAreas({ areas: null }))
  await crew.store.refresh()
}

/** Keeps what the member drew, null = back to the station's. The phone watches it if it watches at all; without a
 *  boundary of the station it starts to, because whoever draws an area then wants it on. */
export async function saveArea(crew: Crew, own: Area | null) {
  const { phone, store } = crew
  const home = await homeNow(crew)
  await store.areaTurn(async () => {
    await keepOwn(own)
    if (phone && (!home || (await phone.state()).area.on)) await giveArea(phone, { home, own })
  })
  await hear(crew)
}
