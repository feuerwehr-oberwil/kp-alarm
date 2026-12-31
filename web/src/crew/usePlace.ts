import { useCallback } from 'react'

const HOME = 'home'
/** scrollTop of the pages somebody left, by their name */
const places = new Map<string, number>()

/** For the `ref` of what scrolls on a page: the way back shows it where it was left, the way forward from its start.
 *  Only the start page is left forwards, or a page on the way deeper; back on the start page the others begin anew. */
export function usePlace(page: string = HOME) {
  return useCallback((scroller: HTMLElement) => {
    scroller.scrollTop = places.get(page) ?? 0
    if (page === HOME) places.clear()
    return () => { places.set(page, scroller.scrollTop) }
  }, [page])
}
