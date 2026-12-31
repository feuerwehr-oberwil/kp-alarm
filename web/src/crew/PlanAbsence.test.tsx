// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { usePlanAbsence } from './PlanAbsence'

const now = new Date(2030, 0, 2, 12).getTime()
const day = (n: number) => screen.getByRole('button', { name: new RegExp(`, ${n}\\. Januar`) })

function PlanAbsence(props: Parameters<typeof usePlanAbsence>[0]) {
  const { fields, button } = usePlanAbsence(props)
  return <>{fields}{button}</>
}

afterEach(cleanup)

it('plans whole days from the first tapped day to the last one, and says them on the button', () => {
  const onPlan = vi.fn()
  render(<PlanAbsence planned={[]} now={now} busy={false} onPlan={onPlan} />)
  expect(day(1)).toHaveProperty('disabled', true)
  fireEvent.click(day(23))
  screen.getByRole('button', { name: 'Mi 23.01. planen' })
  fireEvent.click(day(26))
  fireEvent.click(screen.getByRole('button', { name: 'Mi 23.01. bis Sa 26.01. planen' }))
  expect(onPlan).toHaveBeenCalledWith({ from: new Date(2030, 0, 23).toISOString(), to: new Date(2030, 0, 27).toISOString() })
})

it('names the days that are planned already', () => {
  render(<PlanAbsence planned={[{ id: 'x', from: new Date(2030, 0, 10).toISOString(), to: new Date(2030, 0, 12).toISOString() }]} now={now} busy={false} onPlan={() => undefined} />)
  expect([9, 10, 11, 12].map((n) => day(n).getAttribute('aria-label')?.endsWith('Geplant'))).toEqual([false, true, true, false])
})
