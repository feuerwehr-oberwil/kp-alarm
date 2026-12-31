// @vitest-environment jsdom
import { act, render } from '@testing-library/react'
import { expect, it } from 'vitest'
import { useKeyboardInset } from './useKeyboardInset'

const Field = () => { useKeyboardInset(); return <input /> }

it('iOS moves the page up under the keys: a dialog that hangs from the top hears how far', async () => {
  const view = Object.assign(new EventTarget(), { height: 300, offsetTop: 120, scale: 1 })
  Object.defineProperty(window, 'visualViewport', { value: view, configurable: true })
  const pan = () => document.documentElement.style.getPropertyValue('--vv-pan')
  const { unmount } = render(<Field />)
  await act(async () => { view.dispatchEvent(new Event('scroll')); await new Promise((done) => setTimeout(done, 50)) })
  expect(pan()).toBe('120px')
  unmount()
  expect(pan()).toBe('')
})
