// An invented station: its folder of files, as a server reads it.
import { createHash } from 'node:crypto'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

export const FOLDER = join(import.meta.dirname, '../test-results/station')
export const DATABASE = 'alarm_e2e'
export const SOURCE_KEY = 'source-key-for-the-browser-tests' // gitleaks:allow
const NAMES = ['Muster Anna', 'Muster Eva', 'Beispiel Max', 'Versuch Dario', 'Fiktiv Lea', 'Vorlage Gina', 'Probe Urs', 'Entwurf Nina']
const ids = NAMES.map((_, i) => String(i + 1))

/** `members` = who is in the only big group: a short list is held back until an admin takes it. */
export function writeStation(members = ids) {
  const envelope = { provider: 'musterdorf', complete: true, generated_at: new Date().toISOString() }
  const groups = [
    { key: 'g1', name: 'Gruppe Nord', short: 'Nord', codes: ['nord'], kind: 'alarm', members },
    { key: 'officers', name: 'Offiziere', short: null, codes: [], kind: 'function', members: ['1'] },
  ]
  const files = {
    roster: { schema: 'roster-snapshot/1', schema_version: 1, ...envelope, count: NAMES.length, people: NAMES.map((display_name, i) => ({ external_id: ids[i], display_name, first_name: display_name.split(' ')[1] })) },
    groups: { schema: 'groups-snapshot/1', ...envelope, count: groups.length, groups },
  }
  mkdirSync(FOLDER, { recursive: true })
  const listed = Object.entries(files).map(([kind, file]) => {
    const text = JSON.stringify(file)
    writeFileSync(join(FOLDER, `${kind}.json`), text)
    return { kind, path: `${kind}.json`, schema: file.schema, sha256: createHash('sha256').update(text).digest('hex') }
  })
  writeFileSync(join(FOLDER, 'index.json'), JSON.stringify({ schema: 'station-index/1', generated_at: envelope.generated_at, provider: envelope.provider, files: listed }))
}
