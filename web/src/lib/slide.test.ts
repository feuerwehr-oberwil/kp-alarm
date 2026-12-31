// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setAlarmAsks } from './alarmFirst'
import { endSlide, slide } from './slide'
import './swipeBack'

const skipTransition = vi.fn()
const started = vi.fn((show: () => void) => { show(); return { ready: Promise.reject(new Error('cut short')), finished: Promise.resolve(), skipTransition } })
beforeEach(() => { Object.assign(document, { startViewTransition: started }) })
afterEach(() => { setAlarmAsks(false); Reflect.deleteProperty(document, 'startViewTransition'); vi.unstubAllGlobals(); started.mockClear(); skipTransition.mockClear() })

it('slides one way or the other, and an alarm ends it', async () => {
  const show = vi.fn()
  slide('back', show)
  expect(document.documentElement.dataset.slide).toBe('back')
  setAlarmAsks(true)
  endSlide()
  expect(skipTransition).toHaveBeenCalledOnce()
  await vi.waitFor(() => expect(document.documentElement.dataset.slide).toBeUndefined())
  expect(show).toHaveBeenCalledOnce()
  // what somebody began before the alarm, and what ends only now
  slide('on', show)
  expect(show).toHaveBeenCalledTimes(2)
  expect(started).toHaveBeenCalledOnce()
})

it('shows the page at once where nothing may or can slide', () => {
  const show = vi.fn()
  const back = () => slide('back', show)
  window.addEventListener('native-back', back)
  window.swipeBack?.('', 0)
  window.removeEventListener('native-back', back)
  vi.stubGlobal('matchMedia', () => ({ matches: true }))
  slide('on', show)
  vi.unstubAllGlobals()
  Reflect.deleteProperty(document, 'startViewTransition')
  slide('on', show)
  expect(show).toHaveBeenCalledTimes(3)
  expect(started).not.toHaveBeenCalled()
})
