// The native back (Android's button, a swipe from the edge, the browser's arrow) closes the top layer, one
// per press. An open layer holds one history entry, so there is something to go back from.
import { useEffect, useRef } from 'react'
import { sayLayer } from '../swipeBack'

const ENTRY = 'layer'
const stack: { id: number; close: () => void }[] = []
let last = 0
let pushed = false
let queued = false

const onEntry = () => !!(history.state as Record<string, unknown> | null)?.[ENTRY]

/** Later, not at once: one layer that closes as the next opens keeps the same entry. */
function sync() {
  sayLayer(stack.at(-1)?.id ?? 0)
  if (queued) return
  queued = true
  setTimeout(() => {
    queued = false
    if (stack.length && !pushed) {
      history.pushState({ [ENTRY]: true }, '')
      pushed = true
    } else if (!stack.length && pushed) {
      pushed = false
      if (onEntry()) history.back()
    }
  }, 0)
}
if (typeof window !== 'undefined') {
  window.addEventListener('popstate', () => {
    if (!pushed || onEntry()) return
    pushed = false
    stack.at(-1)?.close()
    sync()
  })
  // Android's own button (native/backButton) asks before it uses the history
  window.addEventListener('native-back', (e) => {
    const top = stack.at(-1)
    if (!top) return
    e.preventDefault()
    e.stopImmediatePropagation()
    top.close()
  }, { capture: true })
}

/** While `open`, the native back runs `close`. */
export function useBackLayer(open: boolean, close: () => void): void {
  const latest = useRef(close)
  useEffect(() => { latest.current = close })
  useEffect(() => {
    if (!open) return
    const layer = { id: ++last, close: () => latest.current() }
    stack.push(layer)
    sync()
    return () => { stack.splice(stack.indexOf(layer), 1); sync() }
  }, [open])
}
