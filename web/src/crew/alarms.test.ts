import { describe, expect, it } from 'vitest'
import type { CrewPhoneAlarm } from '../lib/native/crewPhone'
import { answered, asking, isOpen, mergeAlarms, type PendingAnswer, type StationWord } from './alarms'
import type { ServerAlarm } from './types'

const T = Date.parse('2026-01-10T02:00:00Z')
const iso = (min: number) => new Date(T + min * 60_000).toISOString()
const server = (more: Partial<ServerAlarm> = {}): ServerAlarm => ({
  id: 'a', rev: 5, kind: 'alarm', title: 'Brand', address: 'Lindenweg 14', text: '', lat: 47, lng: 8, groups: ['Gruppe 1'], dispatched_at: iso(0), closed_at: null,
  my_answer: null, counts: { coming: 1, not_coming: 0, open: 3 }, coming: null, alarm_groups: null, next_group: null, ...more,
})
const phone = (more: Partial<CrewPhoneAlarm> = {}): CrewPhoneAlarm => ({
  id: 'a', rev: 5, kind: 'alarm', title: 'Brand', address: 'Lindenweg 14', text: '', group: 'Gruppe 1', lat: null, lng: null, received_at: iso(1), rang: true, ...more,
})
/** The station's word at `T`: these alarms, all of them open. */
const says = (...alarms: ServerAlarm[]): StationWord => ({ alarms, open: new Set(alarms.map((a) => a.id)), at: T })

describe('an alarm out of phone and station', () => {
  it('stands from the phone alone, without the station', () => {
    expect(mergeAlarms(says(), [phone()], [], false)).toMatchObject([{ id: 'a', title: 'Brand', groups: ['Gruppe 1'], place: null, counts: null, answer: null }])
  })

  it('takes the texts from the higher rev, whichever side has it', () => {
    expect(mergeAlarms(says(server({ rev: 6, address: 'neu' })), [phone()], [], false)[0].address).toBe('neu')
    expect(mergeAlarms(says(server()), [phone({ rev: 7, address: 'neuer' })], [], false)[0].address).toBe('neuer')
  })

  it('is real as soon as the station or the phone says so, also while the other still has the test', () => {
    const shown = (s: Partial<ServerAlarm>, p: Partial<CrewPhoneAlarm>) => mergeAlarms(says(server(s)), [phone(p)], [], false)[0]
    expect(shown({ rev: 9 }, { rev: 6, kind: 'test' })).toMatchObject({ test: false, latest: 9 })
    expect(shown({ rev: 6, kind: 'test' }, { rev: 9 })).toMatchObject({ test: false, latest: 9 })
    expect(shown({ rev: 6, kind: 'test' }, { rev: 5, kind: 'test' })).toMatchObject({ test: true, latest: 6 })
  })

  it('asks again once the test is real: «Gehört» was no answer to that', () => {
    const now = (s: Partial<ServerAlarm>, p: Partial<CrewPhoneAlarm>, pending: PendingAnswer[] = [], waiting = false) => mergeAlarms(says(server(s)), [phone(p)], pending, waiting)[0]
    const heard: PendingAnswer = { alarmId: 'a', answer: 'coming', at: iso(2), rev: 5, test: true }
    for (const waiting of [false, true]) {
      // the station made it real, and the real push did not come yet
      expect(now({ rev: 9, my_answer: null }, { kind: 'test', answer: 'coming' }, [], waiting)).toMatchObject({ test: false, answer: null, unsent: false })
      expect(now({ rev: 9, my_answer: null }, { kind: 'test', answer: 'coming' }, [heard], waiting)).toMatchObject({ answer: null, unsent: false })
    }
    // the push came, and the station's list is from before
    expect(now({ kind: 'test', my_answer: 'coming' }, { rev: 9 })).toMatchObject({ test: false, answer: null })
    // an answer to the real alarm stands, whatever the phone had for the test
    expect(now({ rev: 9, my_answer: null }, { kind: 'test', answer: 'coming' }, [{ ...heard, rev: 9, test: false }], true)).toMatchObject({ answer: 'coming', unsent: true })
    expect(now({ kind: 'test', my_answer: null }, { kind: 'test', answer: 'coming' })).toMatchObject({ test: true, answer: 'coming' })
  })

  it('keeps an answer to the real alarm that waits in the phone, also while the phone still has the test', () => {
    const now = (p: Partial<CrewPhoneAlarm>, waiting: boolean) => mergeAlarms(says(server({ rev: 9 })), [phone({ kind: 'test', answer: 'not_coming', ...p })], [], waiting)[0]
    expect(now({ answer_test: false }, true)).toMatchObject({ test: false, answer: 'not_coming', unsent: true })
    expect(now({ answer_test: false }, false)).toMatchObject({ answer: 'not_coming' })
    expect(now({ answer_test: true }, true)).toMatchObject({ answer: null, unsent: false })
  })

  it('is over when the newest word says so, and stays open against an older stand-down', () => {
    expect(mergeAlarms(says(server()), [phone({ rev: 6, kind: 'ended' })], [], false)[0].closed).toBe(true)
    expect(mergeAlarms(says(server({ rev: 7 })), [phone({ rev: 6, kind: 'ended' })], [], false)[0].closed).toBe(false)
  })

  it('is open again as soon as the phone hears that, before the station can be asked', () => {
    const ended: StationWord = { alarms: [server({ rev: 6, closed_at: iso(1) })], open: new Set(), at: T }
    expect(asking(mergeAlarms(ended, [phone({ rev: 7 })], [], false), T)).toHaveLength(1)
    expect(asking(mergeAlarms(ended, [phone({ rev: 6 })], [], false), T)).toEqual([])
  })

  it('shows an answer the station does not have yet, and says that it is unsent', () => {
    expect(mergeAlarms(says(server()), [], [{ alarmId: 'a', answer: 'coming', at: iso(2) }], false)[0]).toMatchObject({ answer: 'coming', unsent: true })
    expect(mergeAlarms(says(server({ my_answer: 'coming' })), [phone({ answer: 'not_coming' })], [], true)[0]).toMatchObject({ answer: 'not_coming', unsent: true })
  })

  it('never shows an answer the station refused as given, and keeps what the station has', () => {
    const no = phone({ answer: 'coming', refused: true })
    expect(mergeAlarms(says(server()), [no], [], false)[0]).toMatchObject({ answer: null, refused: true })
    expect(mergeAlarms(says(server({ my_answer: 'not_coming' })), [no], [], true)[0]).toMatchObject({ answer: 'not_coming', unsent: false, refused: true })
    expect(mergeAlarms(says(server()), [no], [{ alarmId: 'a', answer: 'coming', at: iso(3) }], false)[0]).toMatchObject({ answer: 'coming', unsent: true, refused: false })
  })

  it('stays away from the start page until something about it changes', () => {
    const seen = mergeAlarms(says(server({ my_answer: 'coming' })), [], [], false)[0], away = { a: seen }
    const now = (more: Partial<ServerAlarm>, pushed: CrewPhoneAlarm[] = []) => mergeAlarms(says(server(more)), pushed, [], false, [], away)[0].away
    expect(now({ my_answer: 'coming' })).toBe(true)
    expect(now({ my_answer: 'coming' }, [phone({ rev: seen.latest + 1 })])).toBe(false)
    expect(now({ my_answer: 'coming', rev: seen.latest + 1 })).toBe(false)
    // the station keeps the `rev` when another phone of this member answers
    expect(now({ my_answer: 'not_coming' })).toBe(false)
    expect(now({ my_answer: null })).toBe(false)
  })

  it('can be put away with an answer that the station has, or that it will never take because it knows no such alarm', () => {
    const can = (word: StationWord, pushed: CrewPhoneAlarm[], waiting: boolean) => mergeAlarms(word, pushed, [], waiting)[0].canPutAway
    expect(can(says(server()), [], false)).toBe(false)
    expect(can(says(server({ my_answer: 'coming' })), [], false)).toBe(true)
    // ⚠️ also when the phone does not say that its answer still waits
    expect([true, false].map((waiting) => can(says(server()), [phone({ answer: 'coming' })], waiting))).toEqual([false, false])
    const asked = phone({ answer: 'coming' }), after = (min: number): StationWord => ({ ...says(), at: Date.parse(asked.received_at) + min * 60_000 })
    expect([after(5), after(15), { ...after(15), open: new Set(['a']) }].map((word) => can(word, [asked], true))).toEqual([false, true, false])
  })

  it('follows the station when nothing waits: another phone of this member may have answered later', () => {
    expect(mergeAlarms(says(server({ my_answer: 'not_coming' })), [phone({ answer: 'coming' })], [], false)[0]).toMatchObject({ answer: 'not_coming', unsent: false })
  })
})

describe('whether an alarm waits for an answer', () => {
  it.each([-7 * 60, 7 * 60])('is the station\'s word, however wrong the clock of the source is (%i min)', (off) => {
    const word = says(server({ dispatched_at: iso(off) }))
    expect(asking(mergeAlarms(word, [], [], false), T)).toHaveLength(1)
    expect(asking(mergeAlarms({ ...word, open: new Set() }, [phone()], [], false), T)).toEqual([])
  })

  it('ends by itself when the station is out of reach since: an alarm after six hours, a test after ten minutes', () => {
    const [alarm] = mergeAlarms(says(server()), [], [], false)
    const [test] = mergeAlarms(says(server({ kind: 'test' })), [], [], false)
    const [unheard] = mergeAlarms(says(), [phone({ received_at: iso(0) })], [], false)
    expect([alarm, unheard].flatMap((a) => [isOpen(a, T + 359 * 60_000), isOpen(a, T + 361 * 60_000)])).toEqual([true, false, true, false])
    expect([isOpen(test, T + 9 * 60_000), isOpen(test, T + 11 * 60_000)]).toEqual([true, false])
  })

  it('ends with the alarm, and with the answer', () => {
    const [alarm] = mergeAlarms(says(server()), [], [], false)
    expect(asking([{ ...alarm, closed: true }, { ...alarm, answer: 'coming' }], T)).toEqual([])
  })
})

it('joins answered alarms from three on, and never one that the station does not have yet', () => {
  const all = (n: number, unsent = 0) => answered(mergeAlarms(says(...Array.from({ length: n }, (_, i) => server({ id: `s${i}`, my_answer: 'coming' })), ...Array.from({ length: unsent }, (_, i) => server({ id: `u${i}` }))),
    [], Array.from({ length: unsent }, (_, i) => ({ alarmId: `u${i}`, answer: 'coming' as const, at: iso(2) })), false), T)
  expect(all(2, 1)).toMatchObject({ single: { length: 3 }, joined: [] })
  expect(all(3, 1)).toMatchObject({ single: [{ id: 'u0', unsent: true }], joined: { length: 3 } })
})
