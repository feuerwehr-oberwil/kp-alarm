// `node --test sounds/`: the files are the generated ones, and fit for both phones.
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { test } from 'node:test'
import { folder, ids, wav, RATE } from './make.mjs'

for (const id of ids) test(`${id} is the generated file, under 30 s, loud, not clipped and even at the seam`, () => {
  const file = readFileSync(`${folder}${id}.wav`)
  assert.ok(file.equals(wav(id)))
  const samples = new Int16Array(file.buffer.slice(file.byteOffset + 44, file.byteOffset + file.length))
  assert.ok(samples.length / RATE < 30)
  let sum = 0, top = 0, step = 0
  samples.forEach((s, i) => { sum += s * s; top = Math.max(top, Math.abs(s)); step = Math.max(step, i && Math.abs(s - samples[i - 1])) })
  assert.ok(top < 32700)
  assert.ok(20 * Math.log10(Math.sqrt(sum / samples.length) / 32768) > -9)
  // Android repeats it: no larger jump there than inside
  assert.ok(Math.abs(samples[0] - samples[samples.length - 1]) <= step)
})
test('there is no other sound', () => assert.deepEqual(readdirSync(folder).filter((f) => f.endsWith('.wav')).sort(), ids.map((id) => `${id}.wav`).sort()))
