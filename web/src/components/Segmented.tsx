import { useState, type ReactNode } from 'react'
import { words } from '../config/copy'

/** One choice out of a few, all of them on screen. */
export function Segmented<T extends string | number | boolean>({ options, value, onChange, ariaLabel, busy }: {
  options: readonly { value: T; label: ReactNode; disabled?: boolean }[]
  value: T | undefined
  onChange: (value: T) => void
  ariaLabel?: string
  busy?: boolean
}) {
  return (
    <div className="useg" role="group" aria-label={ariaLabel} aria-busy={busy || undefined}>
      {options.map((o) => (
        <button key={String(o.value)} type="button" className={`useg-btn${value === o.value ? ' on' : ''}`} aria-pressed={value === o.value} disabled={o.disabled} onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  )
}

/** A switch as «Aus | An». Where `onChange` gives a promise, it takes no second tap until that is through. */
export function OnOff({ value, onChange, ariaLabel }: { value: boolean; onChange: (value: boolean) => unknown; ariaLabel: string }) {
  const [busy, setBusy] = useState(false)
  const change = async (to: boolean) => {
    const done = onChange(to)
    if (!(done instanceof Promise)) return
    setBusy(true)
    try { await done } finally { setBusy(false) }
  }
  return <Segmented ariaLabel={ariaLabel} busy={busy} value={value} onChange={(to) => void change(to)} options={[{ value: false, label: words().off, disabled: busy }, { value: true, label: words().on, disabled: busy }]} />
}
