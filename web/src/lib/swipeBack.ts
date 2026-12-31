// The iPhone app's swipe from the left edge (ios · SwipeBack): the page under the finger moves away, and the one it goes
// back to lies under it. That one is gone from the DOM by then, so the app takes a picture of each page as it is left:
// the page says where it is before the next one is painted. Everywhere else nobody listens.

type Message = { page: string; to: string | null; back: boolean }
type App = { webkit?: { messageHandlers?: { swipeBack?: { postMessage(message: Message): void } } } }

const now = { page: '', to: null as string | null, back: false, layer: false }

function say() {
  // over an open layer the swipe closes it, and nothing slides
  const { page, to, back, layer } = now;
  (globalThis as App).webkit?.messageHandlers?.swipeBack?.postMessage({ page, to: layer ? null : to, back: back || layer })
}

/** `to`: the page that the way back shows; null when it asks something first. `back`: there is a way back. ⚠️ From a
 *  layout effect, before the page is painted. */
export function sayPage(page: string, to: string | null, back: boolean) {
  Object.assign(now, { page, to, back })
  say()
}

export function sayLayer(open: boolean) {
  now.layer = open
  say()
}

declare global {
  interface Window { swipeBack?: (page: string) => void }
}
/** The finger let go. Another page than the one it began on stays: an alarm can come under the finger. */
window.swipeBack = (page) => {
  if (page === now.page) window.dispatchEvent(new Event('native-back', { cancelable: true }))
}
