// All checks at once; the output of one that fails, and the exit code.
import { spawn } from 'node:child_process'

const CHECKS = { types: 'pnpm types', lint: 'pnpm lint', unused: 'pnpm unused', test: 'pnpm test', build: 'pnpm build', ios: 'pnpm build:ios', android: 'pnpm build:android' }
const run = (name, command) => new Promise((done) => {
  const started = Date.now()
  const child = spawn(command, { shell: true })
  let said = ''
  for (const stream of [child.stdout, child.stderr]) stream.on('data', (part) => { said += part })
  child.on('close', (code) => {
    if (code) console.log(said)
    console.log(`${code ? '✗' : '✓'} web ${name} ${((Date.now() - started) / 1000).toFixed(1)} s`)
    done(code)
  })
})
const codes = await Promise.all(Object.entries(CHECKS).map(([name, command]) => run(name, command)))
process.exit(codes.some(Boolean) ? 1 : 0)
