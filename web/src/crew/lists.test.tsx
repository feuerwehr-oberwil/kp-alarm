// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ApiError } from '../lib/api'
import type { CrewApi } from './api'
import { CrewContext, type Crew } from './context'
import { EventsScreen } from './Events'
import { MessagesScreen } from './Messages'
import { readArea } from './myArea'

afterEach(cleanup)

const nothing = { next_events: [], messages: [] }
it.each([
  ['events', EventsScreen, 'Keine Termine'],
  ['messages', MessagesScreen, 'Keine Mitteilungen'],
] as const)('says «none» about the %s only once the station said so', async (path, Page, none) => {
  const load = vi.fn(async () => []).mockRejectedValueOnce(new ApiError(0, ''))
  const state = { looks: 0, me: nothing, now: Date.now() }
  const crew = { phone: null, store: { get: () => state, subscribe: () => () => undefined }, api: { [path]: load } as unknown as CrewApi } as unknown as Crew
  render(<CrewContext value={crew}><Page onBack={() => undefined} /></CrewContext>)
  expect((await screen.findByRole('alert')).textContent).toContain('Keine Verbindung')
  expect(screen.queryByText(none)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Erneut versuchen' }))
  await screen.findByText(none)
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
})

it('tells a boundary that the station did not say from none', async () => {
  const says = (e: ApiError) => readArea({ homeArea: async () => { throw e } } as unknown as CrewApi, 'v2')
  expect(await says(new ApiError(0, ''))).toMatchObject({ home: null, unread: true })
  expect(await says(new ApiError(404, ''))).not.toHaveProperty('unread')
})
