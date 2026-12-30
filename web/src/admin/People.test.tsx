// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { apiPost, apiPut } from '../lib/api'
import { Overlays } from '../lib/ui'
import { People, PersonSheet } from './People'
import { AdminContext, type Admin } from './state'

vi.mock('../lib/api', async (original) => ({ ...await original<typeof import('../lib/api')>(), apiPost: vi.fn(), apiPut: vi.fn(async () => undefined) }))

const member = (id: string, name: string, more: object = {}) => ({ person_id: id, name, groups: ['g1'], rings: true, muted: false, off_on_purpose: false, phone_state: null, invite_open_until: null, last_contact_at: null, devices: [], browsers: [], ...more })
const show = (people: object[], trial = true) => render(
  <AdminContext value={{ data: { me: { trial }, people, groups: [{ key: 'g1', name: 'Rekruten' }], at: Date.parse('2030-01-02T12:00:00Z') }, invites: [], openPerson: vi.fn(), run: async (does: () => Promise<unknown>) => { await does(); return true } } as unknown as Admin}>
    <People quiet={false} onQuiet={() => undefined} /><Overlays />
  </AdminContext>)

beforeEach(() => vi.mocked(apiPut).mockClear())
afterEach(cleanup)

it('takes a switched-off person back with one tap', async () => {
  show([member('a', 'Muster Anna')])
  fireEvent.click(screen.getByRole('button', { name: 'Aus' }))
  await screen.findByText('Muster Anna klingelt nicht mehr')
  fireEvent.click(screen.getByRole('button', { name: 'Rückgängig' }))
  await waitFor(() => expect(vi.mocked(apiPut).mock.calls.map(([, body]) => body)).toEqual([{ rings: false }, { rings: true }]))
})

it('offers to invite only those without a phone and without an open link', () => {
  show([member('a', 'Muster Anna'), member('b', 'Beispiel Beat', { invite_open_until: '2030-01-13T00:00:00Z' })])
  screen.getByRole('button', { name: 'Alle ohne Telefon einladen (1)' })
  screen.getByText('eingeladen bis 13.01.')
})

it('offers «Alle einschalten» only after the trial, for those that no admin switched off', () => {
  const people = [member('a', 'Muster Anna', { rings: false }), member('b', 'Beispiel Beat', { rings: false, off_on_purpose: true })]
  show(people)
  expect(screen.queryByRole('button', { name: /^Alle einschalten/ })).toBeNull()
  cleanup()
  show(people, false)
  screen.getByRole('button', { name: 'Alle einschalten (1)' })
})

it('ends the open link for the new one, also one of the last minute', async () => {
  const link = { person_id: 'a', name: 'Muster Anna', mail: 'sent', url: 'https://alarm.example/crew#x' }
  vi.mocked(apiPost).mockResolvedValueOnce([{ ...link, invite_id: 'old', state: 'open' }]).mockResolvedValueOnce([{ ...link, invite_id: 'new', state: 'new' }])
  const addInvites = vi.fn(), anna = member('a', 'Muster Anna', { invite_open_until: '2030-01-13T00:00:00Z' })
  render(<AdminContext value={{ data: { me: {}, at: 0 }, invites: [], addInvites, run: async (does: () => Promise<unknown>) => { await does(); return true } } as unknown as Admin}><PersonSheet member={anna as never} onClose={() => undefined} /></AdminContext>)
  fireEvent.click(screen.getByRole('button', { name: 'Neuer Link' }))
  await waitFor(() => expect(addInvites).toHaveBeenCalledWith([expect.objectContaining({ invite_id: 'new' })]))
  expect(vi.mocked(apiPost).mock.calls[1][1]).toMatchObject({ person_id: 'a', replaces: 'old' })
})
