// What the station's server says about itself (`GET /api/config`), readable before anybody signs in. The
// last answer stays on the device, so the page opens with it at once, also without a network.
import { brand } from '../config/brand'
import { setLocale } from '../config/copy'
import { apiGet } from './api'
import type { Wire } from './wire'

type StationConfig = Omit<Wire<'ConfigOut'>, 'app'>

const KEEP = 'station'
const START_MS = 4_000
let config: StationConfig = { name: brand.name, locale: 'de-CH', logo_url: null, accent: null, center: null }
export const station = () => config

interface Kept { address: string; config: StationConfig }

/** null = nothing is kept of the station at this address. */
function kept(address: string): StationConfig | null {
  try {
    const found = JSON.parse(localStorage.getItem(KEEP) ?? 'null') as Partial<Kept> | null
    return found?.address === address && found.config ? found.config : null
  } catch { return null }
}

function take(next: StationConfig) {
  config = next
  document.title = config.name
  document.documentElement.style.setProperty('--accent', config.accent ?? '')
}

/** Before the first render. `address`: of the station the page belongs to. With a kept copy the page draws at once
 *  and asks beside it: name and colour change when the answer comes, the language at the next start. Without one it
 *  waits a few seconds at most. Never rejects. */
export async function bootStation(address = location.origin): Promise<void> {
  const known = kept(address)
  take(known ?? config)
  const asked = apiGet<StationConfig>('/api/config', known ? undefined : { timeoutMs: START_MS }).then((fresh) => {
    take(fresh)
    try { localStorage.setItem(KEEP, JSON.stringify({ address, config: fresh } satisfies Kept)) } catch { /* full or private: asked again next time */ }
  }, () => undefined)
  if (!known) await asked
  await setLocale(config.locale)
}
