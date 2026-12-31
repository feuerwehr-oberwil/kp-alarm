// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeAll, it, vi } from 'vitest'
import { ApiError, apiGet } from '../lib/api'
import { AdminContext, type Admin } from './state'
import { adminText } from './text'

vi.mock('../lib/api', async (original) => ({ ...await original<typeof import('../lib/api')>(), apiGet: vi.fn() }))
beforeAll(() => { vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined })) })
afterEach(cleanup)

it('counts the proof again with every load, and keeps the numbers with their time when that fails', async () => {
  const { Overview } = await import('./Overview')
  const page = (at: number) => {
    const data = { me: { mode: 'live' }, people: [], alarms: [], groups: [], at, overview: { people: { configured: true, last_success: null, index: {}, files: {}, roster: {} }, sources: [], last_alarm: null, last_push: null, restored: null } }
    return <AdminContext value={{ data } as unknown as Admin}><Overview /></AdminContext>
  }
  const proof = (nothing: number) => [{ id: 'x1', title: 'Brand', opened_at: '2030-01-01T00:00:00Z', people: 9, answered: 1, rang: 0, shown: 0, nothing, failed: false }]
  const first = new Date(2030, 0, 1, 12, 0).getTime()
  vi.mocked(apiGet).mockResolvedValueOnce(proof(8)).mockResolvedValueOnce(proof(2)).mockRejectedValueOnce(new ApiError(0, ''))
  const { rerender } = render(page(first))
  await screen.findByText(/^1 von 9 bestätigt/)
  rerender(page(first + 60_000))
  await screen.findByText(/^7 von 9 bestätigt/)
  rerender(page(first + 120_000))
  await screen.findByText(/^7 von 9 bestätigt.*Stand 12:01 Uhr$/)
})

it('says that the proof is not known where its first load fails', async () => {
  const { Overview } = await import('./Overview')
  vi.mocked(apiGet).mockReset().mockRejectedValue(new ApiError(0, ''))
  const data = { me: { mode: 'live' }, people: [], alarms: [], groups: [], at: 0, overview: { people: { configured: true, last_success: null, index: {}, files: {}, roster: {} }, sources: [], last_alarm: null, last_push: null, restored: null } }
  render(<AdminContext value={{ data } as unknown as Admin}><Overview /></AdminContext>)
  await screen.findByText(adminText().shell.loadFailed)
})
