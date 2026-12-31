import { describe, expect, it } from 'vitest'
import { outcomeKey, reach, type Candidate } from './ring'

const person = (id: string, groups: string[], more: Partial<Candidate> = {}): Candidate => ({ person_id: id, name: id, groups, rings: true, phones: 1, available: true, ...more })
const crew = [
  person('a', ['g1', 'g2'], { phones: 2 }),
  person('b', ['g2'], { phones: 0 }),
  person('c', ['g1'], { rings: false }),
  person('d', []),
  person('e', ['g1'], { available: false }),
]

describe('whom an alarm by hand rings', () => {
  it('counts a person of two groups once and their phones all', () => {
    expect(reach(crew, { groups: ['g1', 'g2'], people: ['a'] })).toEqual({ phones: 3, withoutPhone: 1, off: 1, away: 0 })
  })
  it('takes single people beside the groups', () => {
    expect(reach(crew, { groups: [], people: ['d'] })).toEqual({ phones: 1, withoutPhone: 0, off: 0, away: 0 })
  })
  it('leaves out who is away only by the choice, and never whom the order names', () => {
    expect(reach(crew, { groups: ['g1'], people: [], available_only: true })).toEqual({ phones: 2, withoutPhone: 0, off: 1, away: 1 })
    expect(reach(crew, { groups: ['g1'], people: ['e'], available_only: true })).toEqual({ phones: 3, withoutPhone: 0, off: 1, away: 0 })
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
