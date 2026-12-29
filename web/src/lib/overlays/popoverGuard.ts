/* **One gesture closes one thing.** A dropdown open INSIDE a dialog closes first and alone — the first Esc /
   the first outside tap is the menu's, the second is the sheet's. Add a hand-rolled popover ⇒ register it. */

import { useEffect } from 'react'

/** «One Esc, one tap, one thing closes.» Neither half can fix that alone. The menu's own outside-click handler
 * cannot swallow the event for the dialog: There is nothing left to test for at the moment the question is
 * asked. ⚠️ The register stays WARM for `TAIL_MS` after the last popover closes. */

/** How long after the last popover closed its dismissing gesture may still be in flight. */
const TAIL_MS = 350

let openCount = 0
let closedAt = 0

/** Is a transient popover open over the dialogs right now (or has one just closed)? */
export function popoverOpen(): boolean {
  return openCount > 0 || Date.now() - closedAt < TAIL_MS
}

/** Test seam — the register is module state, so a test that opened one has to be able to reset. */
export function resetPopoverGuard() {
  openCount = 0
  closedAt = 0
}

/**
 * Register a popover/menu/dropdown as open for as long as `open` is true.
 *
 * Every transient surface that can sit over a `Sheet`/`Overlay` calls this — the shared `Menu` and
 * `Popover` wrappers do it for their callers, and the hand-rolled `ComboMenu` does it for the
 * pickers that wear it.
 */
export function usePopoverGuard(open: boolean) {
  useEffect(() => {
    if (!open) return
    openCount += 1
    return () => {
      openCount -= 1
      closedAt = Date.now()
    }
  }, [open])
}
