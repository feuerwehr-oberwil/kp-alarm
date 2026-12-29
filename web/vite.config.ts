import react from '@vitejs/plugin-react'
import { readFileSync } from 'node:fs'
import { defineConfig } from 'vitest/config'
import { phoneApp } from './scripts/phone-app.ts'

const brand = JSON.parse(readFileSync('../brand.json', 'utf-8')) as { name: string; shortName: string }

/** Three builds of one app: `dist/` for the server, `dist-ios/` and `dist-android/` for inside the phone apps. */
export default defineConfig(({ mode }) => {
  const app = mode === 'ios' || mode === 'android' ? mode : null
  return {
    plugins: [
      react(),
      { name: 'brand', transformIndexHtml: { order: 'pre', handler: (html) => ({
        html: html.replaceAll('%NAME%', brand.name),
        tags: app ? [] : [{ tag: 'link', attrs: { rel: 'manifest', href: '/manifest.webmanifest' }, injectTo: 'head' }],
      }) } },
      { name: 'manifest', generateBundle() {
        if (!app) this.emitFile({ type: 'asset', fileName: 'manifest.webmanifest', source: JSON.stringify({
          name: brand.name, short_name: brand.shortName, start_url: '/', display: 'standalone', background_color: '#1b2330', theme_color: '#1b2330',
          icons: [{ src: '/icons/icon-192.png', sizes: '192x192', type: 'image/png' }, { src: '/icons/icon-512.png', sizes: '512x512', type: 'image/png' }, { src: '/icons/icon-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' }],
        }) })
      } },
      app && phoneApp(app),
    ],
    build: { outDir: app ? `dist-${app}` : 'dist', target: ['es2022', 'safari16', 'chrome110'], chunkSizeWarningLimit: 1200 },
    server: { proxy: { '/api': 'http://localhost:8100' } },
    test: { include: ['src/**/*.test.{ts,tsx}'], setupFiles: ['src/test-setup.ts'] },
  }
})
