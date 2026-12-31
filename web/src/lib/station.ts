// What the station's server says about itself (`GET /api/config`), readable before anybody signs in. The
// last answer stays on the device, so the page opens with it at once, also without a network.
import { brand } from '../config/brand'
import { setLocale } from '../config/copy'
import { apiGet } from './api'
import type { Wire } from './wire'

type StationConfig = Omit<Wire<'ConfigOut'>, 'app'>

const KEEP = 'station'
const START_MS = 4_000
const DEFAULTS: StationConfig = { name: brand.name, locale: 'de-CH', logo_url: null, accent: null, center: null }
let config = DEFAULTS
export const station = () => config

interface Kept { address: string; config: StationConfig }

/** as the server demands it (settings.py) */
const LOCALE = /^[a-z]{2}(-[A-Z]{2})?$/
const textOrNone = (v: unknown) => v === undefined || v === null || typeof v === 'string'
const isMinApp = (v: object) => 'android' in v && 'ios' in v && [v.android, v.ios].every(Number.isFinite)
/** ⚠️ Something else can answer in the station's place, and a kept copy can be damaged. */
function isConfig(v: unknown): v is StationConfig {
  if (!v || typeof v !== 'object') return false
  const c = v as Partial<Record<keyof StationConfig, unknown>>
  return typeof c.name === 'string' && !!c.name && typeof c.locale === 'string' && LOCALE.test(c.locale)
    && [c.logo_url, c.accent, c.play_store_url, c.app_store_url, c.privacy_contact, c.privacy_hosting].every(textOrNone)
    && (!c.min_app || isMinApp(c.min_app)) && (c.mail === undefined || typeof c.mail === 'boolean')
    && (!c.center || (Array.isArray(c.center) && c.center.length === 2 && c.center.every(Number.isFinite)))
}

/** null = nothing is kept of the station at this address. */
function kept(address: string): StationConfig | null {
  try {
    const found = JSON.parse(localStorage.getItem(KEEP) ?? 'null') as Partial<Kept> | null
    return found?.address === address && isConfig(found.config) ? found.config : null
  } catch { return null }
}

/** null = no answer, or not one of a station. A good one is kept for the next start. */
async function ask(address: string, timeoutMs?: number): Promise<StationConfig | null> {
  const fresh = await apiGet<unknown>('/api/config', { timeoutMs }).catch(() => null)
  if (!isConfig(fresh)) return null
  try { localStorage.setItem(KEEP, JSON.stringify({ address, config: fresh } satisfies Kept)) } catch { /* full or private: asked again next time */ }
  return fresh
}

/** Before the first render. `address`: of the station the page belongs to. With a kept copy the page draws at once,
 *  and what the station says meanwhile counts whole from the next start. Without one, or with `wait`, it waits a few
 *  seconds at most for the answer. Never rejects. */
export async function bootStation(address = location.origin, wait = false): Promise<void> {
  const known = kept(address)
  if (known && !wait) void ask(address)
  config = (known && !wait ? null : await ask(address, START_MS)) ?? known ?? DEFAULTS
  document.title = config.name
  document.documentElement.style.setProperty('--accent', config.accent ?? '')
  await setLocale(config.locale)
}
