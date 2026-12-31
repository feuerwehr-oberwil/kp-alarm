// KP Alarm began with KP Front's parts, as copies: a fix in one app does not reach the other. This reads the parts below
// from KP Front. It says where a copy has something of its own, and what changed in either app since somebody last looked
// (front-drift.json; a copy may leave out what it does not need). `pnpm front-drift` reads its main branch, `pnpm front-drift <folder>` a checkout. Comments do not count.
//
// It says no? Take the change over, or, where the two apps should differ, take the file off the list. Then
// `pnpm front-drift --seen` notes both as they are now.
import { createHash } from 'node:crypto'
import { readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const SAME = [
  'components/Button.module.css', 'components/Button.tsx', 'components/Chip.tsx', 'components/MapAttribution.tsx', 'fonts.css',
  'lib/daylight.ts', 'lib/overlays/popoverGuard.ts', 'lib/overlays/swipeDismiss.ts', 'lib/tagDecoder.ts', 'lib/useLate.ts',
  'lib/useNightTheme.ts', 'lib/useQrCamera.ts', 'lib/useResumingPoll.ts',
]
const TOKENS = { here: 'styles/tokens.css', front: 'styles/01-tokens.css' }

const seen = process.argv.includes('--seen')
const front = process.argv.slice(2).find((word) => !word.startsWith('--'))
const NOTES = new URL('front-drift.json', import.meta.url)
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

const print = (all) => createHash('sha256').update(all.join('\n')).digest('hex').slice(0, 16)

const known = JSON.parse(await readFile(NOTES, 'utf8').catch(() => '{}'))
const now = {}
const said = []
for (const file of SAME) {
  const theirs = lines(await there(file)), ours = lines(await here(file))
  now[file] = { front: print(theirs), here: print(ours) }
  if (now[file].front !== known[file]?.front) said.push(`${file}: changed in KP Front`)
  if (now[file].here !== known[file]?.here) said.push(`${file}: changed here`)
  for (const line of ours) if (!theirs.includes(line)) said.push(`${file}: only here: ${line}`)
}
const [ours, theirs] = [tokens(await here(TOKENS.here)), tokens(await there(TOKENS.front))]
const shared = [...ours.keys()].filter((name) => theirs.has(name))
now.tokens = [...shared].sort()
for (const name of known.tokens ?? []) if (!shared.includes(name)) said.push(`${TOKENS.here}: ${name} is no longer in both apps`)
for (const name of shared) if (!known.tokens?.includes(name)) said.push(`${TOKENS.here}: ${name} is new in both apps`)
for (const name of shared) if (theirs.get(name) !== ours.get(name)) said.push(`${TOKENS.here}: ${name} is ${ours.get(name)}, in KP Front ${theirs.get(name)}`)
if (seen) await writeFile(NOTES, `${JSON.stringify(now, null, 2)}\n`)
for (const line of said) console.log(`✗ ${line}`)
if (!said.length) console.log(`✓ ${SAME.length} parts and ${shared.length} tokens as in KP Front`)
process.exit(said.length && !seen ? 1 : 0)
