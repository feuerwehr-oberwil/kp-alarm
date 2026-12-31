import { useLayoutEffect } from 'react'
import { sayPage } from './swipeBack'

/** Android's back button and the iPhone's swipe do what the screen's own way back does, once no layer is open over it.
 *  `page` is the screen, `to` the one that `onBack` shows, null when it asks something first. */
export function useScreenBack(page: string, to: string | null, onBack?: () => void): void {
  const can = !!onBack
  useLayoutEffect(() => sayPage(page, to, can), [page, to, can])
  useLayoutEffect(() => {
    if (!onBack) return
    const back = (e: Event) => {
      e.preventDefault()
      e.stopImmediatePropagation()
      onBack()
    }
    window.addEventListener('native-back', back)
    return () => window.removeEventListener('native-back', back)
  }, [onBack])
}
