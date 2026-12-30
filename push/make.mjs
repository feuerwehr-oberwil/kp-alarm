// The push as the server and both phones agree on it: `node push/make.mjs` writes push_vector.json. AES-256-GCM, the tag behind
// the text; what stands in the open is signed as `id|rev|k|ts|r`, each as it is written in the push.
// `without_r` is the push of a server from before `r`: signed as `id|rev|k|ts`.
// `cases.json` beside it says what a phone does with a row of pushes; both phones run it in their tests.
import { createCipheriv } from 'node:crypto'
import { writeFileSync } from 'node:fs'

const key = Buffer.from(Array.from({ length: 32 }, (_, i) => i)), nonce = key.subarray(0, 12)
const text = { title: 'Brand mittel, Teststrasse 37', address: 'Musterdorf, Teststrasse 37', text: 'Rauch aus Dachstock – Übung', group: 'Alarmgruppe 1', lat: 47.5, lng: 7.5 }
const plaintext = JSON.stringify(text)
const head = { v: '1', id: 'test-0001', rev: '2', k: 'alarm', ts: '1798542000' }

function push(open) {
  const aad = ['id', 'rev', 'k', 'ts', 'r'].filter((name) => name in open).map((name) => open[name]).join('|')
  const seal = createCipheriv('aes-256-gcm', key, nonce).setAAD(Buffer.from(aad))
  const c = Buffer.concat([seal.update(plaintext, 'utf8'), seal.final(), seal.getAuthTag()])
  return { aad, payload: { ...open, n: nonce.toString('base64'), c: c.toString('base64') } }
}

writeFileSync(new URL('push_vector.json', import.meta.url), `${JSON.stringify({
  note: 'made by push/make.mjs; c = ciphertext followed by the 16-byte tag',
  payload_key: key.toString('base64'), plaintext, ...push({ ...head, r: '1' }), without_r: push(head),
}, null, 1)}\n`)
