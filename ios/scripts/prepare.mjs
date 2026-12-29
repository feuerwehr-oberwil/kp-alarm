// Everything the Xcode project takes from outside `ios/`, into `ios/Generated/`: the name and ids of brand.json, the
// web code and the alarm sounds. Run it before each build: `node ios/scripts/prepare.mjs`.
import { execFileSync } from 'node:child_process'
import { copyFileSync, cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const at = (path) => fileURLToPath(new URL(path, import.meta.url))
const root = at('../../'), out = at('../Generated/'), resources = `${out}Resources/`
const { name, appId, repo } = JSON.parse(readFileSync(`${root}brand.json`, 'utf-8'))

execFileSync('pnpm', ['build:ios'], { cwd: `${root}web`, stdio: 'inherit' })
rmSync(out, { recursive: true, force: true })
mkdirSync(resources, { recursive: true })
cpSync(`${root}web/dist-ios`, `${out}public`, { recursive: true })
writeFileSync(`${out}brand.xcconfig`, `APP_NAME = ${name}\nAPP_ID = ${appId}\n// what a server says in /api/config (App/Station)\nSTATION_KIND = ${repo}\n`)
// the notices are CrewNotices', not Capacitor's
writeFileSync(`${resources}capacitor.config.json`, JSON.stringify({ appId, appName: name, webDir: 'public', packageClassList: [], ios: { loggingBehavior: 'none', handleApplicationNotifications: false } }, null, 2))
for (const file of readdirSync(`${root}sounds`).filter((file) => file.endsWith('.wav'))) copyFileSync(`${root}sounds/${file}`, `${resources}${file}`)
const firebase = at('../GoogleService-Info.plist')
if (existsSync(firebase)) copyFileSync(firebase, `${resources}GoogleService-Info.plist`)
else console.log('ios: no GoogleService-Info.plist, so this build gets no push')
