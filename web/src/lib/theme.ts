import { useEffect } from 'react'
import { isDaytime } from './daylight'

const COLOR = { day: '#eef3f7', night: '#0d1118' }

/** Light by day, dark after sunset at the station. index.html reads the kept word before the first paint. */
function applyTheme(center: [number, number] | null) {
  const theme = isDaytime(center, new Date()) ? 'day' : 'night'
  if (theme === 'night') document.documentElement.dataset.theme = 'night'
  else delete document.documentElement.dataset.theme
  document.querySelector('meta[name=theme-color]')?.setAttribute('content', COLOR[theme])
  try { localStorage.setItem('theme', theme) } catch { /* the next start asks the device */ }
}

export function useTheme(center: [number, number] | null) {
  const [lng, lat] = center ?? []
  useEffect(() => {
    const look = () => applyTheme(lng !== undefined && lat !== undefined ? [lng, lat] : null)
    look()
    const timer = setInterval(look, 10 * 60_000)
    return () => clearInterval(timer)
  }, [lng, lat])
}
