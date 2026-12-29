// What the station's server says about itself (`GET /api/config`), readable before anybody signs in. The
// last answer stays on the device: name, language and map then stand there without a network too.
import { brand } from '../config/brand'
import { setLocale } from '../config/copy'
import { apiGet } from './api'

export interface StationConfig {
  name: string
  locale: string
  logo_url: string | null
  /** CSS colour, null = the app's own */
  accent: string | null
  /** `[lng, lat]`: where the map opens, and the sunset that turns the page dark */
  center: [number, number] | null
  /** The pages of the phone apps in the stores; missing until there are some */
  play_store_url?: string | null
  app_store_url?: string | null
}

const KEEP = 'station'
const START_MS = 4_000
let config: StationConfig = { name: brand.name, locale: 'de-CH', logo_url: null, accent: null, center: null }
export const station = () => config

const kept = (): Partial<StationConfig> => {
  try { return JSON.parse(localStorage.getItem(KEEP) ?? '{}') as Partial<StationConfig> } catch { return {} }
}

/** Before the first render. Never rejects and never holds the start longer than a few seconds. */
export async function bootStation(): Promise<void> {
  config = { ...config, ...kept() }
  const fresh = await apiGet<StationConfig>('/api/config', { timeoutMs: START_MS }).catch(() => null)
  if (fresh) {
    config = { ...config, ...fresh }
    try { localStorage.setItem(KEEP, JSON.stringify(fresh)) } catch { /* full or private: asked again next time */ }
  }
  document.title = config.name
  if (config.accent) document.documentElement.style.setProperty('--accent', config.accent)
  await setLocale(config.locale)
}
