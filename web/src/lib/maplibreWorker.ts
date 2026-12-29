// Imported for its effect by every file that mounts a <Map>. MapLibre looks for its worker beside its own
// chunk, where the build puts none: without this the map stays grey. `?worker&url` packs it into one file.
import { setWorkerUrl } from 'maplibre-gl'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'

setWorkerUrl(workerUrl)
