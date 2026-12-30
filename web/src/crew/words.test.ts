import { expect, it, vi } from 'vitest'
import type { CrewEvent } from './types'
import { eventDay, eventLine } from './words'

it('names the month on a date tile only when it is not the present one', () => {
  const now = Date.parse('2030-09-20T12:00:00Z')
  expect(eventDay('2030-09-29T19:30:00+02:00', now)).toMatchObject({ day: '29', month: null })
  expect(eventDay('2030-10-06', now).month).toBe('Okt')
  expect(eventDay('2031-09-02', now).month).toBe('Sep')
})

it('shows day and hour of an event in the station\'s zone, wherever the phone is', () => {
  const start = new Date('2031-01-07T19:30:00').getTimezoneOffset() === 0 ? '2031-01-07T19:30:00+09:00' : '2031-01-07T19:30:00+00:00'
  expect(eventDay(start, Date.parse('2031-01-02'))).toMatchObject({ day: '7' })
  expect(eventLine({ start, all_day: false, place: 'Magazin' } as CrewEvent)).toBe('19:30 Uhr · Magazin')
})

it('shows an hour that the phone\'s own zone skips', () => {
  vi.stubEnv('TZ', 'America/New_York')
  expect(eventLine({ start: '2027-03-14T02:30:00+01:00', all_day: false, place: '' } as CrewEvent)).toBe('02:30 Uhr')
  vi.unstubAllEnvs()
})
