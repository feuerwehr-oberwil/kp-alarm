// What the build inside the phone apps has and the one of the server has not: it starts at
// src/native/main (which asks for the station first), it brings its own Content-Security-Policy, because no
// server sends one, and `licenses.txt` with the licence of everything in it.
import { createHash } from 'node:crypto'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import type { Plugin } from 'vite'

export const phoneApp = (platform: 'ios' | 'android'): Plugin[] => [start(), policy(platform), licenses(platform)]

function start(): Plugin {
  return {
    name: 'phone-start',
    transformIndexHtml: { order: 'pre', handler: (html) => {
      const out = html.replace('/src/main.tsx', '/src/native/main.tsx')
      if (out === html) throw new Error('index.html no longer starts /src/main.tsx')
      return out
    } },
    generateBundle: { order: 'post', handler(_, bundle) {
      const admin = Object.values(bundle).find((f) => f.type === 'chunk' && Object.keys(f.modules).some((id) => id.includes('/src/admin/')))
      if (admin) this.error(`the admin pages are in the phone app (${admin.fileName})`)
    } },
  }
}

/** On Android the page stands at the station's own address, so «self» would let an answer of its API run as a
 *  script beside the phone's parts. Only the app's own folder may: the app writes the station's address in the
 *  place of `https://station.invalid`. */
function policy(platform: 'ios' | 'android'): Plugin {
  const own = platform === 'ios' ? "'self'" : 'https://station.invalid/assets/'
  return {
    name: 'phone-csp',
    enforce: 'post',
    transformIndexHtml: { order: 'post', handler: (html) => {
      const inline = [...html.matchAll(/<script(?![^>]*\ssrc=)[^>]*>([\s\S]*?)<\/script>/g)]
        .map(([, code]) => `'sha256-${createHash('sha256').update(code).digest('base64')}'`)
      const content = `script-src ${own} 'wasm-unsafe-eval' ${inline.join(' ')}; worker-src ${own} blob:; frame-src 'none'; object-src 'none'; base-uri 'self'`
      const out = html.replace('<meta charset="UTF-8" />', `<meta charset="UTF-8" />\n    <meta http-equiv="Content-Security-Policy" content="${content}" />`)
      if (out === html) throw new Error('index.html has no charset tag to put the policy behind')
      return out
    } },
  }
}

/** They come in through style sheets, or as a file of WebAssembly: the bundler lists no module for them. */
const UNLISTED = ['@fontsource-variable/sora', '@fontsource-variable/spline-sans-mono']
const APACHE = 'Apache-2.0 – https://www.apache.org/licenses/LICENSE-2.0'
const NATIVE = {
  ios: ['Capacitor for iOS – MIT – https://github.com/ionic-team/capacitor', `Apache Cordova (part of Capacitor) – ${APACHE}`, `Firebase, GoogleDataTransport, GoogleUtilities, Promises – ${APACHE}`, 'nanopb – Zlib – https://github.com/nanopb/nanopb/blob/master/LICENSE.txt'],
  android: ['Capacitor for Android – MIT – https://github.com/ionic-team/capacitor', `Apache Cordova (part of Capacitor) – ${APACHE}`, `AndroidX libraries, Kotlin standard library, Kotlin coroutines – ${APACHE}`, `Firebase, Google Data Transport – ${APACHE}`, 'Google Play services – Android SDK License – https://developer.android.com/studio/terms.html'],
}

/** A package that names no licence stops the build. */
function licenses(platform: 'ios' | 'android'): Plugin {
  return {
    name: 'phone-licenses',
    apply: 'build',
    generateBundle() {
      const folders = new Set(UNLISTED.map((name) => resolve('node_modules', name)))
      for (const id of this.getModuleIds()) {
        const found = /^\0?(.*\/node_modules\/(?:@[^/]+\/)?[^/]+)\//.exec(id.split('?')[0])
        if (found) folders.add(found[1])
      }
      const packages = new Map<string, string>()
      for (const folder of folders) {
        if (!existsSync(join(folder, 'package.json'))) continue
        const { name, version, license } = JSON.parse(readFileSync(join(folder, 'package.json'), 'utf-8')) as Record<string, unknown>
        if (typeof license !== 'string') this.error(`licenses.txt: ${folder} names no licence`)
        const file = readdirSync(folder).find((entry) => /^licen[cs]e/i.test(entry))
        packages.set(`${String(name)} ${String(version)} – ${license}`, file ? readFileSync(join(folder, file), 'utf-8').trim() : '')
      }
      const parts = [...packages].sort(([a], [b]) => (a < b ? -1 : 1)).map(([title, text]) => [title, text].filter(Boolean).join('\n\n'))
      const fonts = `Noto Sans (map names)\n\n${readFileSync('public/fonts/OFL.txt', 'utf-8').trim()}`
      this.emitFile({ type: 'asset', fileName: 'licenses.txt', source: [...NATIVE[platform], `ZXing-C++ (part of zxing-wasm) – ${APACHE}`, fonts, ...parts].join('\n\n====\n\n') + '\n' })
    },
  }
}
