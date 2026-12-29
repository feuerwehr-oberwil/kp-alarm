// The map under the member's own area: a ground to read a shape and words on, not a map to search. A veil in
// the page's own ground lies over it, so the area's line and the words stay the brightest things.
import type { StyleSpecification } from 'maplibre-gl'
import { mapStyle } from '../lib/swissMap'
import { themeToken } from '../lib/themeToken'

/** `names`: keep the place names, faint under the veil – the editor needs a hint of where one is. */
export function quietStyle(night: boolean, names: boolean): StyleSpecification {
  const style = mapStyle(night)
  return {
    ...style,
    layers: [
      ...style.layers.filter((l) => names || l.type !== 'symbol'),
      { id: 'veil', type: 'background', paint: { 'background-color': themeToken('--map-bg', '#e9eef0'), 'background-opacity': night ? 0.72 : 0.7 } },
    ],
  }
}
