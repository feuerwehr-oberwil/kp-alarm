// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { ApiError } from '../lib/api'
import { confirmDialog } from '../lib/ui'
import { forgetOrders, type Mode, type Post } from './ring'
import { RingForm } from './RingForm'

vi.mock('../lib/ui', async (original) => ({ ...await original<typeof import('../lib/ui')>(), confirmDialog: vi.fn(async () => true) }))

const groups = [{ key: 'g1', name: 'Gruppe 1', short: null, kind: 'alarm', people: 3, phones: 3, without_phone: 0 }, { key: 'g2', name: 'Gruppe 2', short: null, kind: 'alarm', people: 1, phones: 1, without_phone: 0 }]
const person = (id: string, group: string, available: boolean) => ({ person_id: id, name: `Muster ${id}`, groups: [group], rings: true, phones: 1, available })
const people = [person('Anna', 'g1', true), person('Beat', 'g1', true), person('Cleo', 'g1', false), person('Dora', 'g2', false)]
const said = { alarm_id: 'x', mode: 'live', phones: 2, without_phone: 0, not_on_list: 0, away: 1, repeated: false, outcome: 'all' } as const
const post = vi.fn<Post>()
const onSent = vi.fn()
const show = (mode: Mode = 'live', otherSystem = '') => render(<RingForm title="Alarm auslösen" people={people} groups={groups} mode={mode} otherSystem={otherSystem} post={post} renew={async () => ({ mode, people })} onSent={onSent} onClose={() => undefined} />)
const tap = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
/** In a field that shows its choices only when it is open. */
const inField = (field: RegExp | string, choice: string) => { if (!screen.queryByRole('button', { name: choice })) tap(field); tap(choice) }
const group = (name: string) => inField(/^An /, name)
const only = (name: string) => { tap(/^Wen /); tap(name) }
const title = (name: string) => inField('Vorlagen', name)

beforeEach(() => { forgetOrders(); post.mockReset(); onSent.mockReset(); vi.mocked(confirmDialog).mockClear() })
afterEach(cleanup)

it('sends the order for the whole groups, without a word of the choice', async () => {
  post.mockResolvedValue(said)
  show()
  group('Gruppe 1 · 3')
  title('Nachalarm')
  tap('3 Telefone alarmieren')
  await waitFor(() => expect(onSent).toHaveBeenCalled())
  expect(post.mock.calls[0][0]).not.toHaveProperty('available_only')
})

it('counts and asks for the available ones only, and says so in the order', async () => {
  post.mockResolvedValue(said)
  show()
  only('Nur Verfügbare')
  group('Gruppe 1 · 2 von 3')
  title('Nachalarm')
  tap('2 Telefone alarmieren')
  await waitFor(() => expect(onSent).toHaveBeenCalled())
  expect(vi.mocked(confirmDialog).mock.calls[0][0]).toMatchObject({ title: 'Gruppe 1 (nur Verfügbare) alarmieren?', lead: '2 Telefone · 1 abwesend' })
  expect(post.mock.calls[0][0]).toMatchObject({ group_keys: ['g1'], available_only: true })
})

it('says that nobody is available, before the order and after it, and leads to the whole group', async () => {
  post.mockRejectedValue(new ApiError(409, '', 'nobody_available'))
  show()
  only('Nur Verfügbare')
  group('Gruppe 2 · 0 von 1')
  title('Nachalarm')
  screen.getByText(/In diesen Gruppen ist niemand mit Telefon verfügbar/)
  tap('Ganze Gruppe')
  expect(screen.getByRole('button', { name: '1 Telefon alarmieren' })).toHaveProperty('disabled', false)
  group('Gruppe 2 · 1')
  only('Nur Verfügbare')
  group('Gruppe 1 · 2 von 3')
  tap('2 Telefone alarmieren')
  expect((await screen.findByRole('alert')).textContent).toContain('Es wurde nichts gesendet.')
  screen.getByRole('button', { name: 'Ganze Gruppe' })
  // nothing is open under that reference
  expect(localStorage.getItem('admin.orders')).toBeNull()
})

it('keeps the place of the keyboard when a list closes', () => {
  show()
  const field = () => screen.getByRole('button', { name: /^Wen / })
  const press = (button: HTMLElement) => { button.focus(); fireEvent.click(button) }
  press(field())
  press(screen.getByRole('button', { name: 'Nur Verfügbare' }))
  expect(document.activeElement).toBe(field())
  press(field())
  screen.getByRole('button', { name: 'Ganze Gruppe' }).focus()
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
  expect(field().getAttribute('aria-expanded')).toBe('false')
  expect(document.activeElement).toBe(field())
})

it('names the other alarm system while phones ring here, and only the trial while they do not', () => {
  show('live', 'Pager')
  screen.getByText('Es klingeln nur Telefone mit KP Alarm. Pager alarmiert nicht mit.')
  cleanup()
  show('shadow', 'Pager')
  screen.getByText('Probebetrieb: Kein Telefon klingelt.')
  expect(screen.queryByText(/Pager/)).toBeNull()
})

it('keeps its words also when an alarm takes it off the screen without a close', () => {
  show()
  fireEvent.change(screen.getByLabelText('Adresse'), { target: { value: 'Lindenweg 3' } })
  cleanup()
  show()
  expect((screen.getByLabelText('Adresse') as HTMLInputElement).value).toBe('Lindenweg 3')
})

it('says that the station has no list yet, and offers no choice and no order', () => {
  render(<RingForm title="Alarm auslösen" people={[]} groups={[]} mode="live" otherSystem="" post={post} renew={async () => ({ mode: 'live' as const, people: [] })} onSent={onSent} onClose={() => undefined} />)
  screen.getByText('Es gibt noch keine Personalliste.')
  expect(screen.queryByRole('button', { name: 'Nur Verfügbare' })).toBeNull()
  expect((screen.getByRole('button', { name: '0 Telefone alarmieren' }) as HTMLButtonElement).disabled).toBe(true)
})

it('asks for a first try without an answer also when nobody is available by now, under the same reference', async () => {
  post.mockRejectedValueOnce(new ApiError(0, '')).mockResolvedValue({ ...said, repeated: true })
  const form = (list: typeof people) => <RingForm title="Alarm auslösen" people={list} groups={groups} mode="live" otherSystem="" post={post} renew={async () => ({ mode: 'live', people: list })} onSent={onSent} onClose={() => undefined} />
  const { rerender } = render(form(people))
  only('Nur Verfügbare')
  group('Gruppe 1 · 2 von 3')
  title('Nachalarm')
  tap('2 Telefone alarmieren')
  await screen.findByRole('alert')
  rerender(form(people.map((p) => ({ ...p, available: false }))))
  tap('Nochmals fragen')
  await waitFor(() => expect(onSent).toHaveBeenCalled())
  expect(post.mock.calls[1][0]).toEqual(post.mock.calls[0][0])
})

it('counts anew for the question after the server runs in another mode', async () => {
  post.mockRejectedValueOnce(new ApiError(409, '', 'crew_sender_mode')).mockResolvedValue(said)
  render(<RingForm title="Alarm auslösen" people={people} groups={groups} mode="shadow" otherSystem="" post={post} renew={async () => ({ mode: 'live', people: people.map((p) => ({ ...p, available: true })) })} onSent={onSent} onClose={() => undefined} />)
  only('Nur Verfügbare')
  group('Gruppe 1 · 2 von 3')
  title('Nachalarm')
  tap('2 Telefone alarmieren')
  await waitFor(() => expect(onSent).toHaveBeenCalled())
  expect(vi.mocked(confirmDialog).mock.calls.map(([q]) => q.lead)).toEqual(['2 Telefone · 1 abwesend', '3 Telefone'])
  // the server said that nothing went out, so there is no first try to ask for
  expect(vi.mocked(confirmDialog).mock.calls[1][0].message).not.toContain('Der erste Versuch')
})
