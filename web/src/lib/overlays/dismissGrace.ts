import { useEffect, useRef } from 'react'

/** How long after opening an outside-press is read as the opening gesture echoing back. */
const GRACE_MS = 400

/** Guards a freshly opened surface against the touch echo that dismisses it with the very gesture that opened
 * it. iPadOS emits the compatibility mouse events of a tap (`mousedown`/`mouseup`/`click`) in a later task,
 * well AFTER `pointerup`. */
export function useDismissGrace(open: boolean) {
  const openedAt = useRef(0)
  // An effect is early enough: Base UI attaches its own dismissal listeners from an effect in the
  // same commit, so there is no window in which a press could be judged before this one has run.
  useEffect(() => { if (open) openedAt.current = Date.now() }, [open])
  return (reason: string | undefined) => reason === 'outside-press' && Date.now() - openedAt.current < GRACE_MS
}
