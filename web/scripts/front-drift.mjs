// KP Alarm began with KP Front's parts, as copies: a fix in one app does not reach the other. This reads the parts below
// from KP Front and says where they differ. `pnpm front-drift` compares with its main branch, `pnpm front-drift <folder>`
// with a checkout. KP Front may have more in a file (another export), and comments do not count.
//
// It says no? Take the change over, or, where the two apps should differ, take the file off the list.
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const SAME = [
  'components/Button.module.css', 'components/Button.tsx', 'components/Chip.tsx', 'components/MapAttribution.tsx', 'fonts.css',
  'lib/daylight.ts', 'lib/overlays/popoverGuard.ts', 'lib/overlays/swipeDismiss.ts', 'lib/tagDecoder.ts', 'lib/useLate.ts',
  'lib/useNightTheme.ts', 'lib/useQrCamera.ts', 'lib/useResumingPoll.ts',
]
const TOKENS = { here: 'styles/tokens.css', front: 'styles/01-tokens.css' }

const front = process.argv[2]
const src = fileURLToPath(new URL('../src/', import.meta.url))
const here = (file) => readFile(join(src, file), 'utf8')
async function there(file) {
  if (front) return readFile(join(front, 'src', file), 'utf8')
  const answer = await fetch(`https://raw.githubusercontent.com/feuerwehr-oberwil/kp-front/main/src/${file}`)
  if (!answer.ok) throw new Error(`KP Front has no src/${file} (${answer.status})`)
  return answer.text()
}

const code = (text) => text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|\s)\/\/.*$/gm, '')
const lines = (text) => code(text).split('\n').map((line) => line.trim().replace(/\s+/g, ' ')).filter(Boolean)
/** Each `--name: value` with the rule it stands in: day and night have the same names. */
function tokens(text) {
  const all = new Map()
  for (const [, rule, body] of code(text).matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    for (const [, name, value] of body.matchAll(/(--[\w-]+)\s*:\s*([^;]+)/g)) all.set(`${rule.trim().replace(/\s+/g, ' ')} ${name}`, value.trim().replace(/\s+/g, ' '))
  }
  return all
}

const said = []
for (const file of SAME) {
  const theirs = new Set(lines(await there(file)))
  for (const line of lines(await here(file))) if (!theirs.has(line)) said.push(`${file}: only here: ${line}`)
}
const [ours, theirs] = [tokens(await here(TOKENS.here)), tokens(await there(TOKENS.front))]
let shared = 0
for (const [name, value] of ours) {
  if (!theirs.has(name)) continue
  shared++
  if (theirs.get(name) !== value) said.push(`${TOKENS.here}: ${name} is ${value}, in KP Front ${theirs.get(name)}`)
}
if (!shared) said.push(`${TOKENS.here}: no name in common with KP Front: are its rules written differently now?`)
for (const line of said) console.log(`✗ ${line}`)
if (!said.length) console.log(`✓ ${SAME.length} parts and ${shared} tokens as in KP Front`)
process.exit(said.length ? 1 : 0)
