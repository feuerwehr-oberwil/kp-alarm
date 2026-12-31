// @vitest-environment jsdom
import { act, cleanup, render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useBackLayer } from './overlays/layer'
import { useScreenBack } from './useScreenBack'

const posted: unknown[] = []
Object.assign(window, { webkit: { messageHandlers: { swipeBack: { postMessage: (m: unknown) => posted.push(m) } } } })
const back = vi.fn()
const Screen = ({ page, to, sheet = false }: { page: string; to: string | null; sheet?: boolean }) => {
  useScreenBack(page, to, page === 'home' ? undefined : back)
  useBackLayer(sheet, () => undefined)
  return null
}
afterEach(() => { cleanup(); posted.length = 0; back.mockClear() })

it('says where it is and where the way back leads, and over a sheet that nothing slides', async () => {
  const { rerender } = render(<Screen page="home" to="home" />)
  expect(posted.at(-1)).toEqual({ page: 'home', layer: 0, to: 'home', back: false })
  rerender(<Screen page="settings" to="home" />)
  expect(posted.at(-1)).toEqual({ page: 'settings', layer: 0, to: 'home', back: true })
  rerender(<Screen page="settings" to="home" sheet />)
  expect(posted.at(-1)).toEqual({ page: 'settings', layer: expect.any(Number), to: null, back: true })
})

it('an alarm that comes under the finger is not swiped away', () => {
  const { rerender } = render(<Screen page="settings" to="home" />)
  rerender(<Screen page="alarm-1" to="settings" />)
  act(() => window.swipeBack?.('settings', 0))
  expect(back).not.toHaveBeenCalled()
  act(() => window.swipeBack?.('alarm-1', 0))
  expect(back).toHaveBeenCalledOnce()
})

it('a layer that closes under the finger does not close the one below it', () => {
  const editor = vi.fn(), confirm = vi.fn()
  const Layers = ({ asks }: { asks: boolean }) => {
    useBackLayer(true, editor)
    useBackLayer(asks, confirm)
    return null
  }
  const top = () => (posted.at(-1) as { layer: number }).layer
  const { rerender } = render(<><Screen page="settings" to="home" /><Layers asks /></>)
  const touched = top()
  rerender(<><Screen page="settings" to="home" /><Layers asks={false} /></>)
  act(() => window.swipeBack?.('settings', touched))
  expect(editor).not.toHaveBeenCalled()
  act(() => window.swipeBack?.('settings', top()))
  expect(editor).toHaveBeenCalledOnce()
  expect(confirm).not.toHaveBeenCalled()
})
