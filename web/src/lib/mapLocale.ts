import { words } from '../config/copy'

/** MapLibre's own words in the station's language: pass it as `locale` to every `<Map>`. */
export function mapLocale() {
  const M = words().map
  return {
    'Map.Title': M.title,
    'AttributionControl.ToggleAttribution': M.sources,
    'NavigationControl.ZoomIn': M.zoomIn,
    'NavigationControl.ZoomOut': M.zoomOut,
    'NavigationControl.ResetBearing': M.north,
  }
}
