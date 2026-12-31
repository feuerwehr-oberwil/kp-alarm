// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { later, Safely } from './Later'

afterEach(() => { cleanup(); vi.restoreAllMocks() })

it('leaves the rest of the page where a part does not load, and asks for it again the next time', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined)
  const load = vi.fn(async () => () => <p>Karte</p>).mockRejectedValueOnce(new TypeError('Failed to fetch'))
  const Part = later<object>(load)
  const page = () => <><h1>Brand</h1><Safely failed="ohne Karte"><Part /></Safely></>
  render(page())
  await screen.findByText('ohne Karte')
  expect(screen.getByRole('heading', { name: 'Brand' })).toBeTruthy()
  expect(load).toHaveBeenCalledOnce()
  cleanup()
  render(page())
  await screen.findByText('Karte')
})
