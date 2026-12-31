// The iPhone app's swipe from the left edge (ios · SwipeBack): the page under the finger moves away, and the one it goes
// back to lies under it. That one is gone from the DOM by then, so the app takes a picture of each page as it is left:
// the page says where it is before the next one is painted. Everywhere else nobody listens.

type Message = { page: string; layer: number; to: string | null; back: boolean }
type App = { webkit?: { messageHandlers?: { swipeBack?: { postMessage(message: Message): void } } } }

let swiping = false
/** The way back that runs now comes from the finger, which moved the page itself. */
export const isSwiping = () => swiping

const now = { page: '', to: null as string | null, back: false, layer: 0 }

function say() {
  // over an open layer the swipe closes it, and nothing slides
  const { page, to, back, layer } = now;
  (globalThis as App).webkit?.messageHandlers?.swipeBack?.postMessage({ page, layer, to: layer ? null : to, back: back || !!layer })
}

/** `to`: the page that the way back shows; null when it asks something first. `back`: there is a way back. ⚠️ From a
 *  layout effect, before the page is painted. */
export function sayPage(page: string, to: string | null, back: boolean) {
  Object.assign(now, { page, to, back })
  say()
}

/** `layer`: the number of the top one, 0 when none is open. */
export function sayLayer(layer: number) {
  now.layer = layer
  say()
}

declare global {
  interface Window { swipeBack?: (page: string, layer: number) => void }
}
/** The finger let go. Another page or layer than the one it began on stays: an alarm can come under the finger. */
window.swipeBack = (page, layer) => {
  if (page !== now.page || layer !== now.layer) return
  swiping = true
  window.dispatchEvent(new Event('native-back', { cancelable: true }))
  swiping = false
}
