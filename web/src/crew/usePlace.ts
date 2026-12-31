import { useCallback } from 'react'

const HOME = 'home'
/** scrollTop of the pages somebody left, by their name */
const places = new Map<string, number>()
/** So long after the way back a page may still get rows, like the tones that the phone tells. */
const FILLS_MS = 2_000
const TOUCHES = ['pointerdown', 'wheel', 'keydown'] as const

/** For the `ref` of what scrolls on a page: the way back shows it where it was left, the way forward from its start.
 *  Only the start page is left forwards, or a page on the way deeper; back on the start page the others begin anew. */
export function usePlace(page: string = HOME) {
  return useCallback((scroller: HTMLElement) => {
    const place = places.get(page) ?? 0
    scroller.scrollTop = place
    if (page === HOME) places.clear()
    // a row that comes late moves the page, or makes it long enough for its place only now
    const filling = new MutationObserver(() => { scroller.scrollTop = place })
    const done = () => { filling.disconnect() }
    if (place) filling.observe(scroller, { childList: true, subtree: true })
    const timer = setTimeout(done, FILLS_MS)
    // from the first touch on the member says where the page stands
    for (const touch of TOUCHES) scroller.addEventListener(touch, done, { once: true, passive: true })
    return () => { done(); clearTimeout(timer); places.set(page, scroller.scrollTop) }
  }, [page])
}
