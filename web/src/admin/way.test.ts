import { describe, expect, it } from 'vitest'
import type { AdminData, Member } from './state'
import { phoneSays, phoneWord, problemText, wayOf, type StepId } from './way'

const NOW = Date.parse('2030-01-02T12:00:00Z')
const at = (minutes: number) => new Date(NOW - minutes * 60_000).toISOString()
const file = (state: 'applied' | 'held') => ({ state, count: 3, unclear: 0 })
const phone = { id: 'd', platform: 'android', app_version: '1', checks: { notifications: true, loud: true, battery: true }, registered: true, muted: false, rings: true, last_seen_at: at(60) }
const member = (id: string, more: Partial<Member> = {}) => ({ person_id: id, name: id, rings: true, muted: false, groups: [], invite_open_until: null, phone_state: 'ready', devices: [phone], ...more }) as unknown as Member
const last = { id: 'a', kind: 'alarm', mode: 'live', title: 'Brand', address: '', dispatched_at: at(30), closed_at: null, counts: { coming: 1, not_coming: 0, open: 1 }, phones: 2, received: 2, rang: 2, first_answer_at: new Date(NOW - 30 * 60_000 + 31_000).toISOString() }
const good = {
  me: { mode: 'live' }, groups: [], alarms: [], at: NOW, people: [member('a'), member('b')],
  overview: { mode: 'live', mail: true, last_push: { at: at(30), kind: 'alarm', outcome: 'sent' }, sources: [{ name: 'centre', last_at: at(30), alarm_id: 'a' }], last_alarm: last,
    people: { configured: true, last_attempt: at(6), last_success: at(6), last_error: null, roster: {}, files: { roster: file('applied'), groups: file('applied') } } },
} as unknown as AdminData
const step = (id: StepId, overview: object, more: object = {}) => wayOf({ ...good, ...more, overview: { ...good.overview, ...overview } } as AdminData).find((s) => s.id === id)
const door = (more: object) => ({ people: { ...good.overview.people, ...more } })

it('is whole while everything works', () => {
  expect(wayOf(good).map((s) => [s.weak, s.big])).toEqual([[false, '2'], [false, expect.any(String)], [false, '2'], [false, '31 s']])
})

describe('the weak step', () => {
  it.each<[string, StepId, object, object, string]>([
    ['a file waits for a person', 'people', door({ files: { roster: file('applied'), groups: file('held') } }), {}, '1 Datei wartet'],
    ['the files were not read for two days', 'people', door({ last_success: at(2 * 1440) }), {}, 'seit 31.12. nicht gelesen'],
    ['nothing brings alarms', 'intake', { sources: [] }, {}, 'keine Quelle'],
    ['somebody has no phone', 'phones', {}, { people: [member('a'), member('b', { devices: [], phone_state: null })] }, '1 ohne'],
    ['nothing rings in a trial, whoever has a phone', 'phones', {}, { me: { mode: 'shadow' } }, 'Probe'],
    ['the last push did not get through', 'phones', { last_push: { at: at(1), kind: 'alarm', outcome: 'failed' } }, {}, 'Versand gestört'],
    ['phones were rung and none confirmed it', 'answers', { last_alarm: { ...last, received: 0, first_answer_at: null } }, {}, 'nicht bestätigt'],
  ])('%s', (_, id, overview, more, state) => expect(step(id, overview, more)).toMatchObject({ weak: true, state }))
})

it('names the last alarm by hand beside the sources', () => {
  expect(step('intake', {}, { alarms: [{ origin: 'by_hand', dispatched_at: at(14 * 1440) }] as never })?.lines).toEqual([['Centre', 'vor 30 min'], ['Von Hand', '19.12.']])
})

describe('why a file was not taken', () => {
  it.each<[Parameters<typeof problemText>[0], string | undefined]>([
    [{ code: 'shrinks', numbers: { lost: 12, before: 78 }, reason: 'held: …' }, '12 von 78 Einträgen würden wegfallen.'],
    [{ code: 'group_gone', group: 'Gruppe Nord' }, 'Die Gruppe «Gruppe Nord» fehlt in der neuen Datei.'],
    [{ code: 'unreadable', numbers: { status: 404 } }, 'Nicht lesbar: Der Ablageort meldet Fehler 404.'],
    [{ code: 'unreadable', numbers: {} }, 'Nicht lesbar.'],
    [{ code: null, numbers: {} }, undefined],
    // from a server that is newer than this page
    [{ code: 'something_new' as never, reason: 'the reason in English' }, 'the reason in English'],
  ])('%o', (problem, sentence) => expect(problemText(problem)).toBe(sentence))
})

it('calls a step without any proof neither good nor weak', () => {
  const quiet = { sources: [{ name: 'centre', last_at: null, alarm_id: null }], last_alarm: null }
  expect(step('intake', quiet)).toMatchObject({ weak: false, unproved: true, state: 'noch nie geprüft' })
  expect(step('answers', quiet)).toMatchObject({ weak: false, unproved: true, state: 'noch kein Alarm' })
  expect(wayOf(good).some((s) => s.unproved)).toBe(false)
})

describe('why a phone does not ring', () => {
  const checks = { notifications: true, loud: true, battery: true }
  it.each<[object, string]>([
    [{ state: 'silent', checks: { ...checks, loud: false, battery: false } }, 'Es fehlt: laut auch auf stumm, im Hintergrund laufen'],
    [{ state: 'silent', platform: 'ios', registered: false, checks: { ...checks, loud: false } }, 'Es fehlt: Anmeldung bei der Feuerwehr'],
    [{ state: 'silent', muted: true }, 'vom Mitglied ausgeschaltet'],
    [{ state: 'silent' }, 'hat die letzten Alarme nicht bestätigt'],
    [{ state: 'unknown', checks: { ...checks, battery: null } }, 'nicht geprüft'],
    [{ state: 'unknown', last_seen_at: at(60 * 1440) }, 'nichts gehört seit: 03.11.'],
  ])('%o', (more, said) => expect(phoneSays({ ...phone, ...more } as never, NOW)).toBe(said))
})

it('names a person whose phones are all switched off by themselves, and one with a phone left as ready', () => {
  expect(phoneWord(member('a', { muted: true }))).toBe('muted')
  expect(phoneWord(member('a'))).toBe('ready')
  expect(phoneWord(member('a', { rings: false, muted: true }))).toBe('off')
})
