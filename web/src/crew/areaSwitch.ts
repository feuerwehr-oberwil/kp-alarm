// Turning the automatic status on and off. On = the phone holds a shape to watch.
import type { Crew } from './context'
import { giveArea, readArea, type AreaState } from './myArea'

/** False = there is no shape yet: the station has none and the member drew none. */
export async function turnAreaOn({ api, phone, store }: Crew, version: string | null, known?: AreaState): Promise<boolean> {
  if (!phone || !await giveArea(phone, known ?? await readArea(api, version))) return false
  store.setPhone(await phone.state())
  await store.refresh()
  return true
}

/** The phone then says «available» once more by itself. */
export async function turnAreaOff({ phone, store }: Crew) {
  await phone?.setAreas({ areas: null })
  await store.refresh()
}
