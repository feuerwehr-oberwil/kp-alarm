// `node ios/scripts/icon.mjs`: the app's icon out of web/icons/icon.svg, drawn by the browser of the web tests. The
// ground goes to the edge, because iOS cuts the corners itself, and it has no transparency, which Apple refuses.
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'

const web = new URL('../../web/', import.meta.url)
const { chromium } = createRequire(new URL('package.json', web))('@playwright/test')
const svg = readFileSync(new URL('icons/icon.svg', web), 'utf-8').replace(/ rx="114"/, '').replace(/<rect x="3" y="3"[^>]*\/>/, '')
const cut = svg.indexOf('<ellipse')
const drawing = `${svg.slice(0, cut)}<g transform="translate(256 256) scale(.92) translate(-256 -256)">${svg.slice(cut).replace('</svg>', '</g></svg>')}`

const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1024, height: 1024 } })
await page.setContent(`<style>*{margin:0}svg{display:block;width:100vw;height:100vh}</style>${drawing}`)
await page.screenshot({ path: new URL('../App/Assets.xcassets/AppIcon.appiconset/icon.png', import.meta.url).pathname })
await browser.close()
