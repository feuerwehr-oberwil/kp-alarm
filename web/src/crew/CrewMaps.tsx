// The still maps of the member's part. A chunk of its own (MapLibre): the words of an alarm
// never wait for it.
import { useEffect, useMemo, useState, type RefObject } from 'react'
import type { MultiPolygon } from 'geojson'
import type { StyleSpecification } from 'maplibre-gl'
import Map, { Layer, Marker, Source, type MapRef } from 'react-map-gl/maplibre'
import 'maplibre-gl/dist/maplibre-gl.css'
import '../lib/maplibreWorker'
import { QuietAttributionControl } from '../components/MapAttribution'
import { mapLocale } from '../lib/mapLocale'
import { mapStyle, type LngLat } from '../lib/swissMap'
import { themeToken } from '../lib/themeToken'
import { useNightTheme } from '../lib/useNightTheme'
import { bounds, type Area } from './area'
import s from './Crew.module.css'

const FILL = { position: 'absolute' as const, inset: 0 }

/** Where the alarm is. It pans and zooms: the way there is often two streets away. */
export function PlaceMap({ at }: { at: [number, number] }) {
  const night = useNightTheme()
  const style = useMemo(() => mapStyle(night), [night])
  return (
    <Map initialViewState={{ longitude: at[0], latitude: at[1], zoom: 16 }} mapStyle={style} locale={mapLocale()} attributionControl={false}
      dragRotate={false} touchPitch={false} style={FILL}>
      <Marker longitude={at[0]} latitude={at[1]}><span className={s.pin} /></Marker>
      <QuietAttributionControl />
    </Map>
  )
}

const boundsOf = (area: MultiPolygon) => bounds(area.coordinates.map((p): Area[number] => p[0].map(([lng, lat]): LngLat => [lng, lat])))

/** The whole area of the station for an alarm without a point: its boundary and no pin, so that it does not look like a place. */
export function AreaMap({ area }: { area: MultiPolygon }) {
  const night = useNightTheme()
  const style = useMemo(() => mapStyle(night), [night])
  const box = useMemo(() => boundsOf(area), [area])
  if (!box) return null
  return (
    <Map initialViewState={{ bounds: box, fitBoundsOptions: { padding: 16 } }} mapStyle={style} locale={mapLocale()} attributionControl={false}
      dragRotate={false} touchPitch={false} style={FILL}>
      <Source id="area" type="geojson" data={area}>
        <Layer id="area-line" type="line" paint={{ 'line-color': themeToken('--ink-dim', '#424d5e'), 'line-width': 2, 'line-dasharray': [2, 2] }} />
      </Source>
      <QuietAttributionControl />
    </Map>
  )
}

/** All but the area, to lay a veil over it. */
const outsideOf = (area: MultiPolygon) => ({ type: 'Polygon' as const, coordinates: [[[-180, -85], [180, -85], [180, 85], [-180, 85], [-180, -85]], ...area.coordinates.map((p) => p[0])] })

/** The map with each place name whole: clear for a place in the area, pale for one outside. */
function namesOf(night: boolean, area: MultiPolygon): StyleSpecification {
  const style = mapStyle(night)
  return { ...style, layers: style.layers.map((l) => (l.type === 'symbol' ? { ...l, paint: { ...l.paint, 'text-opacity': ['case', ['within', area], 1, 0.4] } } : l)) }
}

/** The member's area behind the status: green while available, grey while away. The map is clear in it, with the place
 *  names, and pale around it. `free` is the part of it that no words cover: the area always fits in there. */
export function TownMap({ area, available, free }: { area: MultiPolygon; available: boolean; free: RefObject<HTMLElement | null> }) {
  const [map, setMap] = useState<MapRef | null>(null)
  const night = useNightTheme()
  const style = useMemo(() => namesOf(night, area), [night, area])
  // veil and border lie under the names
  const names = style.layers.find((l) => l.type === 'symbol')?.id
  const outside = useMemo(() => outsideOf(area), [area])
  const box = useMemo(() => boundsOf(area), [area])
  const color = available ? themeToken('--green-strong', '#0f6a37') : themeToken('--ink-faint', '#556071')
  useEffect(() => {
    const part = free.current
    if (!map || !part || !box) return
    const fit = () => {
      map.resize()
      const top = part.offsetTop, bottom = map.getContainer().clientHeight - top - part.offsetHeight
      map.fitBounds(box, { padding: { top, bottom, left: 40, right: 40 }, duration: 0 })
    }
    const sizes = new ResizeObserver(fit)
    // ⚠️ words that grow move the free part without a change of its own size
    for (const each of [part, part.previousElementSibling, map.getContainer()]) if (each) sizes.observe(each)
    return () => sizes.disconnect()
  }, [map, free, box])
  if (!box) return null
  return (
    <Map ref={setMap} initialViewState={{ bounds: box }} mapStyle={style}
      locale={mapLocale()} interactive={false} attributionControl={false} style={FILL}>
      <Source id="outside" type="geojson" data={outside}>
        <Layer id="outside-veil" type="fill" beforeId={names} paint={{ 'fill-color': themeToken('--map-bg', '#e9eef0'), 'fill-opacity': 0.62 }} />
      </Source>
      <Source id="area" type="geojson" data={area}>
        <Layer id="area-fill" type="fill" beforeId={names} paint={{ 'fill-color': color, 'fill-opacity': 0.07 }} />
        <Layer id="area-line" type="line" beforeId={names} layout={{ 'line-join': 'round' }} paint={{ 'line-color': color, 'line-width': 2.5 }} />
      </Source>
    </Map>
  )
}
