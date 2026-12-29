// The real server on :8190 with an empty database of its own and an invented station.
// ⚠️ Live, so that an alarm rings, but nothing leaves this computer: its way out is a closed port, and the push
// account is made up here.
import { execFileSync, spawn } from 'node:child_process'
import { generateKeyPairSync } from 'node:crypto'
import { writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { DATABASE, FOLDER, SOURCE_KEY, writeStation } from './station.mjs'

const root = join(import.meta.dirname, '../..')
const server = join(root, 'server')
const compose = (...args) => execFileSync('docker', ['compose', '-f', join(root, 'compose.dev.yml'), ...args], { stdio: ['ignore', 'ignore', 'inherit'] })
const sql = (text) => compose('exec', '-T', 'db', 'psql', '-qU', 'alarm', '-d', 'postgres', '-c', text)

const { privateKey } = generateKeyPairSync('rsa', { modulusLength: 2048, privateKeyEncoding: { type: 'pkcs8', format: 'pem' }, publicKeyEncoding: { type: 'spki', format: 'pem' } })
const env = {
  DATABASE_URL: `postgresql+asyncpg://alarm@localhost:5436/${DATABASE}`,
  SECRET_KEY: 'only-for-the-browser-tests-only-for-them',
  PUBLIC_URL: 'http://localhost:8190',
  WEB_DIR: join(root, 'web/dist'),
  STATION_INDEX_URL: join(FOLDER, 'index.json'),
  INTAKE_KEYS: JSON.stringify({ centre: SOURCE_KEY }),
  PUSH_MODE: 'live',
  FCM_SERVICE_ACCOUNT: JSON.stringify({ client_email: 'nobody@example.org', project_id: 'nowhere', private_key: privateKey }),
  HTTPS_PROXY: 'http://127.0.0.1:9', HTTP_PROXY: 'http://127.0.0.1:9',
}
writeStation()
// for the command that makes a sign-in link (admin.spec.ts)
writeFileSync(join(FOLDER, 'env.json'), JSON.stringify(env))
compose('up', '-d', '--wait', '--no-recreate', 'db')
sql(`drop database if exists ${DATABASE} with (force)`)
sql(`create database ${DATABASE}`)
const options = { cwd: server, env: { ...process.env, ...env }, stdio: 'inherit' }
execFileSync('uv', ['run', 'alembic', 'upgrade', 'head'], options)
const running = spawn('uv', ['run', 'uvicorn', 'app.main:app', '--port', '8190', '--log-level', 'warning'], options)
for (const signal of ['SIGTERM', 'SIGINT']) process.on(signal, () => running.kill('SIGTERM'))
running.on('exit', (code) => process.exit(code ?? 0))
