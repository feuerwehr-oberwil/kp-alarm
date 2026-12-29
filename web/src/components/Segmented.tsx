import type { ReactNode } from 'react'
import { words } from '../config/copy'

/** One choice out of a few, all of them on screen. */
export function Segmented<T extends string | number | boolean>({ options, value, onChange, ariaLabel }: {
  options: readonly { value: T; label: ReactNode; disabled?: boolean }[]
  value: T | undefined
  onChange: (value: T) => void
  ariaLabel?: string
}) {
  return (
    <div className="useg" role="group" aria-label={ariaLabel}>
      {options.map((o) => (
        <button key={String(o.value)} type="button" className={`useg-btn${value === o.value ? ' on' : ''}`} aria-pressed={value === o.value} disabled={o.disabled} onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  )
}

/** A switch as «Aus | An». */
export const OnOff = ({ value, onChange, ariaLabel }: { value: boolean; onChange: (value: boolean) => void; ariaLabel: string }) => (
  <Segmented ariaLabel={ariaLabel} value={value} onChange={onChange} options={[{ value: false, label: words().off }, { value: true, label: words().on }]} />
)
