// The QR decoder behind «Scan» (components/TagScan): zxing-cpp compiled to WebAssembly (`zxing-wasm`, reader
// build). Safari has no `BarcodeDetector`, so the decoder ships with the app. ⚠️ OFFLINE.

import wasmUrl from 'zxing-wasm/reader/zxing_reader.wasm?url'
import type { ReaderOptions } from 'zxing-wasm/reader'

const OPTIONS: ReaderOptions = {
  formats: ['QRCode'],
  tryHarder: true,
  tryRotate: true,
  tryInvert: false,
  tryDownscale: true,
}

let reader: Promise<typeof import('zxing-wasm/reader')> | undefined

/** Load (once) and warm the decoder – call it when the camera starts, so the first frame is not
 *  the one that waits for 900 KB of WebAssembly to compile. */
export function loadTagDecoder() {
  if (!reader) {
    const loading = import('zxing-wasm/reader').then(async (m) => {
      await m.prepareZXingModule({
        overrides: { locateFile: (path: string, prefix: string) => (path.endsWith('.wasm') ? wasmUrl : prefix + path) },
        fireImmediately: true,
      })
      return m
    })
    // a failed load is not remembered: the next «Scan» tries again (the network may be back)
    loading.catch(() => { if (reader === loading) reader = undefined })
    reader = loading
  }
  return reader
}

/** Every valid QR text in one camera frame. */
export async function readTags(frame: ImageData): Promise<string[]> {
  const m = await loadTagDecoder()
  const results = await m.readBarcodes(frame, OPTIONS)
  return results.filter((r) => r.isValid).map((r) => r.text)
}
