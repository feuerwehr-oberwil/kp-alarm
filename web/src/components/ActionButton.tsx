import { useState, type ComponentProps } from 'react'
import { Button } from './Button'
import { ShellLoader } from './ShellLoader'

/** A button for what takes a while: until `run` is through it says that it works, and takes no second tap. */
export function ActionButton({ run, disabled, icon, ...rest }: Omit<ComponentProps<typeof Button>, 'onClick'> & { run: () => unknown }) {
  const [busy, setBusy] = useState(false)
  const go = async () => {
    setBusy(true)
    try { await run() } finally { setBusy(false) }
  }
  return <Button {...rest} disabled={disabled || busy} aria-busy={busy || undefined} icon={busy ? <ShellLoader /> : icon} onClick={() => void go()} />
}
