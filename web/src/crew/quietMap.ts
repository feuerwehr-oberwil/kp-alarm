// The map of the area editor: a ground to draw on, not a map to search. A veil in the page's own ground lies over it, so
// the area's line stays the brightest thing; the place names stay faintly under it, as a hint of where one is.
import type { StyleSpecification } from 'maplibre-gl'
import { mapStyle } from '../lib/swissMap'
import { themeToken } from '../lib/themeToken'

export function quietStyle(night: boolean): StyleSpecification {
  const style = mapStyle(night)
  return {
    ...style,
    layers: [
      ...style.layers,
      { id: 'veil', type: 'background', paint: { 'background-color': themeToken('--map-bg', '#e9eef0'), 'background-opacity': night ? 0.72 : 0.7 } },
    ],
  }
}
