// The proxy's rules against a station that answers late or out of order.
// Usage: node session.mjs <data folder> <command that starts StationCheck …>
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { readdirSync, readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { join } from 'node:path'

const PORT = 8961, STATION = 8962, OTHER = 8963
const app = `http://127.0.0.1:${PORT}`, url = `http://127.0.0.1:${STATION}`, other = `http://127.0.0.1:${OTHER}`
const [kept, command, ...rest] = process.argv.slice(2)
/** the session the next invitation brings */
let invite = 'm1'
/** what `/api/config` says */
let config = { app: 'right', name: 'Musterdorf' }, configStatus = 200
/** how the station takes a sign-out: `gone` = there is no network */
let signOutAs = 'done'
/** what the stations got, and the answers a test holds back */
const got = [], held = new Map()
const hold = (path) => { let go; const until = new Promise((r) => { go = r }); held.set(path, until); return () => { held.delete(path); go() } }
const station = () => createServer(async (req, res) => {
  for await (const _ of req) { /* read to the end */ }
  const cookie = req.headers.cookie ?? '', path = req.url.split('?')[0], mine = /^crew_session=m\d$/.test(cookie)
  got.push({ call: `${req.method} ${path}`, cookie, headers: req.headers })
  await held.get(path)
  if (req.method === 'DELETE' && path === '/api/crew/session') {
    if (signOutAs === 'gone') return req.socket.destroy()
    if (signOutAs === 'proxy') { res.statusCode = 403; return res.end('{"detail":"Forbidden"}') }
    // as the server: it can only end a session that it knows
    res.statusCode = mine ? 204 : 401
    return res.end(mine ? undefined : '{"detail":{"code":"signed_out"}}')
  }
  if (path === '/api/config') { res.statusCode = configStatus; return res.end(JSON.stringify(config)) }
  if (path === '/api/crew/moved') { res.statusCode = 302; res.setHeader('Location', `${other}/api/crew/me`); return res.end() }
  if (path === '/api/page') { res.setHeader('Content-Type', 'text/html'); return res.end('<script>1</script>') }
  if (req.method === 'POST' && path === '/api/crew/session') res.setHeader('Set-Cookie', [`crew_session=${invite}; Path=/api/crew; HttpOnly`, 'stray=1; Path=/'])
  // a proxy on the way refuses, and a refused session wants to end
  else if (path === '/api/crew/refused') { res.statusCode = 401; res.setHeader('Set-Cookie', ['crew_session=""; Path=/api/crew; Max-Age=0']) }
  else if (path === '/api/elsewhere') res.setHeader('Set-Cookie', ['crew_session=stray; Path=/api/crew'])
  else if (path.startsWith('/api/crew/') && !mine) res.statusCode = 401
  // «me» renews the session it was asked with
  else if (path === '/api/crew/me') res.setHeader('Set-Cookie', [`${cookie}; Path=/api/crew; Max-Age=1000`])
  res.end('{}')
})
const ask = (path, init) => fetch(app + path, init)
const status = (path, init) => ask(path, init).then((r) => r.status, () => 'none')
const lab = (what, body) => ask(`/lab/${what}`, { method: 'POST', body: JSON.stringify(body ?? {}) }).then((r) => r.json())
const pause = (ms = 150) => new Promise((r) => setTimeout(r, ms))
const cookieNow = async () => { await ask('/api/crew/alarms'); return got.at(-1).cookie }
const signIn = () => status('/api/crew/session', { method: 'POST', body: '{"invite":"x"}' })
const signOut = (init) => status('/api/crew/session', { method: 'DELETE', ...init })

const servers = [station().listen(STATION, '127.0.0.1'), station().listen(OTHER, '127.0.0.1')]
const proxy = spawn(command, rest, { stdio: 'inherit' })
try {
  for (let i = 0; i < 100 && await status('/lab/current') !== 200; i++) await pause(100)

  // which addresses and which servers are taken
  assert.equal(await status('/api/config'), 503, 'no station yet')
  assert.deepEqual(await lab('choose', { url: 'nonsense', take: true }), { ok: false, reason: 'address' })
  assert.deepEqual(await lab('choose', { url: 'http://127.0.0.1:1', take: true }), { ok: false, reason: 'unreachable' })
  configStatus = 502
  assert.deepEqual(await lab('choose', { url, take: true }), { ok: false, reason: 'unreachable' })
  // it only just starts
  const waking = lab('choose', { url, take: false })
  await pause(); configStatus = 200
  assert.equal((await waking).ok, true)
  config = { app: 'wrong', name: 'Musterdorf' }
  assert.deepEqual(await lab('choose', { url, take: true }), { ok: false, reason: 'other' })
  config = { app: 'right', name: 'Musterdorf' }
  assert.deepEqual(await lab('choose', { url, take: false }), { ok: true, url, name: 'Musterdorf' })
  assert.equal((await lab('current')).url, '', 'only asked')

  // two confirmations at once: one station
  let go = hold('/api/config')
  const both = [lab('choose', { url, take: true }), lab('choose', { url: other, take: true })]
  await pause(); go()
  assert.equal((await Promise.all(both)).filter((a) => a.ok).length, 1)
  await lab('leave')
  assert.equal((await lab('choose', { url, take: true })).ok, true)
  // beside a station the page cannot have another server asked
  const asked = got.length
  assert.equal((await lab('choose', { url: other, take: false })).ok, false)
  assert.equal(got.length, asked, 'the other server heard nothing')

  // the session goes to the members' part and nowhere else, and neither the page nor a file sees it
  const answer = await ask('/api/crew/session', { method: 'POST', body: '{"invite":"x"}', headers: { Origin: 'capacitor://localhost', Cookie: 'crew_session=m9' } })
  assert.equal(answer.headers.get('set-cookie'), null)
  assert.equal(got.at(-1).cookie, '', 'a cookie of the page stays here')
  assert.equal(got.at(-1).headers.origin, undefined)
  assert.equal(await cookieNow(), 'crew_session=m1')
  for (const path of ['/api/config', '/api/crewmen', '/api/elsewhere']) {
    await ask(path)
    assert.equal(got.at(-1).cookie, '', path)
  }
  const before = got.length
  for (const path of ['/api/crew/%5cx', '/api//crew/me', '/other']) assert.equal(await status(path), 404, path)
  assert.equal(got.length, before)
  assert.ok(!readdirSync(kept).some((file) => readFileSync(join(kept, file)).includes('m1')), 'and it is in no file')
  assert.equal(await cookieNow(), 'crew_session=m1', 'only the members’ own answers bring one')

  // no redirect is followed, and what a station sends is never a page
  assert.equal(await status('/api/crew/moved', { redirect: 'manual' }), 302)
  assert.equal(got.at(-1).call, 'GET /api/crew/moved')
  const page = await ask('/api/page')
  assert.equal(page.headers.get('content-type'), 'text/plain; charset=utf-8')
  assert.match(page.headers.get('content-security-policy'), /sandbox/)

  // no answer ends a session, whoever on the way made it
  assert.equal(await status('/api/crew/refused'), 401)
  assert.equal(await cookieNow(), 'crew_session=m1')

  // a renewal is the same sign-in
  const { changes } = await lab('current')
  assert.equal(await status('/api/crew/me'), 200)
  assert.equal((await lab('current')).changes, changes)

  // a new sign-in while «me» of the one before still runs: the late answer brings the old session back to nobody
  go = hold('/api/crew/me')
  const overtaken = status('/api/crew/me'); await pause()
  invite = 'm2'
  assert.equal(await signIn(), 200)
  assert.equal(await cookieNow(), 'crew_session=m2')
  go()
  assert.equal(await overtaken, 'none'); await pause()
  assert.equal(await cookieNow(), 'crew_session=m2')

  // a sign-out counts at once, also when the page gives up, and a late renewal brings nothing back
  go = hold('/api/crew/me')
  const old = status('/api/crew/me'); await pause()
  const end = hold('/api/crew/session')
  assert.equal(await signOut({ signal: AbortSignal.timeout(100) }), 'none')
  assert.deepEqual([got.at(-1).call, got.at(-1).cookie], ['DELETE /api/crew/session', 'crew_session=m2'], 'the station hears which session ends')
  assert.equal(await cookieNow(), '')
  assert.equal((await lab('current')).signedIn, false)
  go(); end()
  assert.equal(await old, 'none'); await pause()
  assert.equal(await cookieNow(), '')

  assert.deepEqual((await lab('current')).owed, [], 'the station has ended it')

  // without a network: over on the phone at once, and a note stays until the station has ended the session
  invite = 'm3'
  assert.equal(await signIn(), 200)
  signOutAs = 'gone'
  assert.equal(await signOut(), 'none')
  let now = await lab('current')
  assert.deepEqual([now.signedIn, now.owed, now.owes], [false, ['m3'], [false]])
  assert.equal(await cookieNow(), '', 'the note is for nothing else')
  assert.ok(!readdirSync(kept).some((file) => readFileSync(join(kept, file)).includes('m3')))
  signOutAs = 'proxy'
  assert.equal(await signOut(), 403)
  now = await lab('current')
  assert.deepEqual([got.at(-1).cookie, now.owed, now.owes], ['crew_session=m3', ['m3'], [false, true]], 'asked again with the session it ends')
  // a new sign-in beside it keeps its own session
  invite = 'm4'
  assert.equal(await signIn(), 200)
  assert.equal(await cookieNow(), 'crew_session=m4')
  signOutAs = 'done'
  assert.equal(await signOut(), 204)
  assert.equal(got.at(-1).cookie, 'crew_session=m4')
  assert.deepEqual((await lab('current')).owed, ['m3'])
  assert.equal(await signOut(), 204)
  assert.equal(got.at(-1).cookie, 'crew_session=m3')
  assert.deepEqual((await lab('current')).owed, [])
  assert.equal(await signOut(), 401, 'nothing is left to end')

  // the way out takes everything, also what is still on its way
  assert.equal(await signIn(), 200)
  go = hold('/api/crew/me')
  const last = status('/api/crew/me'); await pause()
  await lab('leave')
  assert.equal(await last, 'none')
  assert.deepEqual((await lab('current')).owed, ['m4'], 'the station still has to end it')
  go()
  assert.equal((await lab('choose', { url, take: true })).ok, true)
  assert.equal(await cookieNow(), '')

  console.log('station proxy: ok')
} finally {
  proxy.kill()
  servers.forEach((s) => s.close())
}
