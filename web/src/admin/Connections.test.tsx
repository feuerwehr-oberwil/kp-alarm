// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { apiPost } from '../lib/api'
import { Connections } from './Connections'
import { AdminContext, type Admin } from './state'

vi.mock('../lib/api', async (original) => ({ ...await original<typeof import('../lib/api')>(), apiPost: vi.fn(async () => undefined) }))
afterEach(() => { cleanup(); vi.mocked(apiPost).mockClear() })

function show(pending: object[] = []) {
  const entry = (external_id: string, name: string, person_id: string) => ({ provider: 'list', external_id, name, active: true, reason: 'name', people: [{ person_id, name, active: true }] })
  const roster = { state: 'held', code: 'unclear', sha256: 'f', unclear: 2, conflicts: [entry('7', 'Muster Anna', 'a'), entry('8', 'Beispiel Beat', 'b')], pending }
  const data = { me: { mode: 'live' }, at: 0, overview: { people: { configured: true, last_success: null, index: {}, files: { roster }, roster: {} }, sources: [], last_push: null, mail: true } }
  render(<AdminContext value={{ data, run: async (does: () => Promise<unknown>) => { await does(); return true } } as unknown as Admin}><Connections /></AdminContext>)
}

it('takes the roster in only after it is said who each open entry is', async () => {
  show()
  expect(screen.queryByRole('button', { name: 'Trotzdem übernehmen' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Ist Muster Anna' }))
  expect(screen.getByRole('button', { name: 'Übernehmen' })).toHaveProperty('disabled', true)
  fireEvent.click(screen.getAllByRole('button', { name: 'Neue Person' })[1])
  fireEvent.click(screen.getByRole('button', { name: 'Übernehmen' }))
  await waitFor(() => expect(vi.mocked(apiPost).mock.calls.map(([, body]) => body)).toEqual([
    { decision: { provider: 'list', sha256: 'f', external_id: '7', what: 'same', person_id: 'a' } },
    { decision: { provider: 'list', sha256: 'f', external_id: '8', what: 'new', person_id: null } },
  ]))
})

it('sends a corrected decision before the one that lets the file in', async () => {
  show([{ provider: 'list', external_id: '8', what: 'new', person_id: null }])
  fireEvent.click(screen.getByRole('button', { name: 'Ist Muster Anna' }))
  fireEvent.click(screen.getByRole('button', { name: 'Ist Beispiel Beat' }))
  fireEvent.click(screen.getByRole('button', { name: 'Übernehmen' }))
  await waitFor(() => expect(vi.mocked(apiPost).mock.calls.map(([, body]) => (body as { decision: { external_id: string } }).decision.external_id)).toEqual(['8', '7']))
})
