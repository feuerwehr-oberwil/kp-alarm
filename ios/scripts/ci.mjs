// Everything of the iPhone app that needs no Mac: the rules of the alarm, the station's proxy, the check of a release.
// `just ios-ci` runs it. Swift comes from this machine, or from its Docker image.
import { spawn, spawnSync } from 'node:child_process'
import { mkdirSync, mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../../', import.meta.url)), checks = 'ios/Checks'
const has = (command) => spawnSync(command, ['--version'], { stdio: 'ignore' }).status === 0
const run = (name, [command, ...args]) => new Promise((done) => {
  const started = Date.now(), child = spawn(command, args, { cwd: root })
  let said = ''
  for (const stream of [child.stdout, child.stderr]) stream.on('data', (part) => { said += part })
  child.on('error', (error) => { said += error })
  child.on('close', (code) => {
    if (code !== 0) console.log(said)
    console.log(`${code === 0 ? '✓' : '✗'} ios ${name} ${((Date.now() - started) / 1000).toFixed(1)} s`)
    done(code === 0)
  })
})

const kept = mkdtempSync(join(tmpdir(), 'station-'))
let swift = (...command) => command, build = join(root, checks, '.build')
if (!has('swift')) {
  // the build stays in a volume: fast the next time, and no file of root in the checkout
  build = '/build'
  swift = (...command) => ['docker', 'run', '--rm', '--init', '--network', 'host', '-v', `${root}:/src:ro`, '-v', 'kp-alarm-swift:/build', '-v', `${kept}:${kept}`, '-w', '/src', 'docker.io/library/swift:6.2', ...command]
} else mkdirSync(build, { recursive: true })

async function rules() {
  // one after the other: both use the same build folder
  return await run('rules', swift('swift', 'test', '-q', '--package-path', checks, '--scratch-path', build))
    && await run('station proxy', ['node', `${checks}/Sources/StationCheck/session.mjs`, kept, ...swift(`${build}/debug/StationCheck`, '8961', kept)])
}
const good = await Promise.all([rules(), run('release check', ['uvx', 'pytest', '-q', '-p', 'no:cacheprovider', 'ios/scripts'])])
process.exit(good.every(Boolean) ? 0 : 1)
