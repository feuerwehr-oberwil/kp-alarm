import { describe, expect, it } from 'vitest'
import { outcomeKey, phoneWord, reach, type Member } from './ring'

const member = (id: string, groups: string[], rings: boolean, ...platforms: ('android' | 'ios' | 'web')[]): Member => ({
  person_id: id, name: id, groups, rings, muted: false, has_email: false, rank: null, admin: false, phone_ready: platforms.length > 0, phone_state: platforms.length ? 'ready' : null, rings_set_by: null, off_on_purpose: false, phone_but_off: false, browsers: [], available: true,
  invite_open_until: null, last_contact_at: null,
  devices: platforms.map((platform, i) => ({
    id: `${id}${i}`, platform, app_version: '1', registered: true, rings: true, muted: false, last_seen_at: '2030-01-01T00:00:00Z',
    checks: { notifications: true, loud: true, battery: true, location: true },
  })),
})
const crew = [
  member('a', ['g1', 'g2'], true, 'android', 'ios'),
  // a browser has no push token
  { ...member('b', ['g2'], true, 'web'), devices: [{ ...member('b', [], true, 'web').devices[0], registered: false }] },
  member('c', ['g1'], false, 'android'),
  member('d', [], true, 'ios'),
]

describe('whom an alarm by hand rings', () => {
  it('counts a person of two groups once and their phones all', () => {
    expect(reach(crew, { groups: ['g1', 'g2'], people: ['a'] })).toEqual({ phones: 2, withoutPhone: 1, off: 1 })
  })
  it('takes single people beside the groups', () => {
    expect(reach(crew, { groups: [], people: ['d'] })).toEqual({ phones: 1, withoutPhone: 0, off: 0 })
  })
})

describe('how it went', () => {
  it('says first that the server is not live', () => {
    expect(outcomeKey({ mode: 'shadow', outcome: 'none', repeated: true })).toBe('notLive')
  })
  it('does not call a repeated order a failure', () => {
    expect(outcomeKey({ mode: 'live', outcome: 'all', repeated: true })).toBe('again')
    expect(outcomeKey({ mode: 'live', outcome: 'none', repeated: true })).toBe('none')
    expect(outcomeKey({ mode: 'live', outcome: 'none', repeated: false })).toBe('none')
    expect(outcomeKey({ mode: 'live', outcome: 'partial', repeated: false })).toBe('partial')
  })
})

describe('phones the member or Apple keeps quiet', () => {
  const phones = (m: Member, ...more: object[]): Member => ({ ...m, devices: m.devices.map((d, i) => ({ ...d, ...more[i] })) })

  it('names a person whose phones are all switched off by themselves, and rings none of them', () => {
    const both = { ...phones(member('m', ['g1'], true, 'android', 'ios'), { muted: true }, { muted: true }), muted: true }
    expect(phoneWord(both)).toBe('muted')
    expect(reach([both], { groups: ['g1'], people: [] })).toEqual({ phones: 0, withoutPhone: 0, off: 1 })
    const one = { ...phones(both, {}, { muted: false }), muted: false }
    expect(phoneWord(one)).toBe('ready')
    expect(reach([one], { groups: ['g1'], people: [] })).toEqual({ phones: 1, withoutPhone: 0, off: 0 })
  })

  it('rings only the phones with a push token', () => {
    const two = phones(member('m', ['g1'], true, 'ios', 'ios'), { registered: false })
    expect(reach([two], { groups: ['g1'], people: [] })).toEqual({ phones: 1, withoutPhone: 0, off: 0 })
  })
})
