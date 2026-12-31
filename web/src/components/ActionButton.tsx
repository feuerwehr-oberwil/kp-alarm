import { useState, type ComponentProps } from 'react'
import { Button } from './Button'
import { ShellLoader } from './ShellLoader'

/** `go` runs it once at a time; `busy` until it is through. */
export function useBusy(run: () => unknown) {
  const [busy, setBusy] = useState(false)
  const go = async () => {
    setBusy(true)
    try { await run() } finally { setBusy(false) }
  }
  return { busy, go: () => void go() }
}

/** A button for what takes a while: until `run` is through it says that it works, and takes no second tap. */
export function ActionButton({ run, disabled, icon, ...rest }: Omit<ComponentProps<typeof Button>, 'onClick'> & { run: () => unknown }) {
  const { busy, go } = useBusy(run)
  return <Button {...rest} disabled={disabled || busy} aria-busy={busy || undefined} icon={busy ? <ShellLoader /> : icon} onClick={go} />
}
