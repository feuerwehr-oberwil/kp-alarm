// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { ActionButton } from './ActionButton'
import { OnOff } from './Segmented'

afterEach(cleanup)

it('takes no second tap until the first is through', async () => {
  let through = () => {}
  const run = vi.fn(() => new Promise<void>((done) => { through = done }))
  render(<><ActionButton run={run}>Beenden</ActionButton><OnOff ariaLabel="Klingeln" value={false} onChange={run} /></>)
  for (const name of ['Beenden', 'An']) {
    run.mockClear()
    const tap = () => fireEvent.click(screen.getByText(name))
    tap()
    tap()
    expect(run).toHaveBeenCalledOnce()
    await act(async () => through())
    tap()
    expect(run).toHaveBeenCalledTimes(2)
    await act(async () => through())
  }
})
