// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import AreaEditor from './AreaEditor'
import { CrewContext, type Crew } from './context'
import { readArea, type AreaState } from './myArea'

vi.mock('./myArea', async (original) => ({ ...await original<typeof import('./myArea')>(), readArea: vi.fn() }))
vi.mock('react-map-gl/maplibre', () => ({ default: () => <p>Karte</p>, Layer: () => null, Marker: () => null, Source: () => null }))
afterEach(cleanup)

it('keeps the editor where a later look at the station fails, and says so where the first one does', async () => {
  const none: AreaState = { home: null, own: null, unread: true }
  const page = (looks: number) => {
    const state = { looks, me: { home_area_version: 'v1' } }
    return <CrewContext value={{ phone: null, api: {}, store: { get: () => state, subscribe: () => () => undefined } } as unknown as Crew}><AreaEditor onBack={() => undefined} onSaved={() => undefined} onDrawn={() => undefined} /></CrewContext>
  }
  vi.mocked(readArea).mockResolvedValueOnce({ home: null, own: null }).mockResolvedValue(none)
  const { rerender } = render(page(0))
  await screen.findByText('Karte')
  await act(async () => rerender(page(1)))
  expect(readArea).toHaveBeenCalledTimes(2)
  screen.getByText('Karte')
  cleanup()
  render(page(0))
  await screen.findByRole('alert')
  expect(screen.queryByText('Karte')).toBeNull()
})
