// `pnpm icons`: every web size out of icons/icon.svg, drawn by the browser of the tests.
import { chromium } from '@playwright/test'
import { copyFileSync, readFileSync } from 'node:fs'

const svg = readFileSync('icons/icon.svg', 'utf-8')
/** The ground to the edge and the drawing smaller: the system cuts these to its own shape. */
const full = (scale) => {
  const ground = svg.replace(/ rx="114"/, '').replace(/<rect x="3" y="3"[^>]*\/>/, '')
  const cut = ground.indexOf('<ellipse')
  return `${ground.slice(0, cut)}<g transform="translate(256 256) scale(${scale}) translate(-256 -256)">${ground.slice(cut).replace('</svg>', '</g></svg>')}`
}
const SIZES = [['icon-192', 192, svg], ['icon-512', 512, svg], ['icon-maskable-512', 512, full(0.8)], ['apple-touch-icon', 180, full(0.92)]]

const browser = await chromium.launch()
const page = await browser.newPage()
for (const [name, size, drawing] of SIZES) {
  await page.setViewportSize({ width: size, height: size })
  await page.setContent(`<style>*{margin:0}svg{display:block;width:100vw;height:100vh}</style>${drawing}`)
  await page.screenshot({ path: `public/icons/${name}.png`, omitBackground: true })
}
await browser.close()
copyFileSync('icons/icon.svg', 'public/favicon.svg')
