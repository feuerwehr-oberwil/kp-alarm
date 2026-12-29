import { useLayoutEffect } from 'react'

/** Android's back button does what the screen's own way back does, once no layer is open over it. */
export function useScreenBack(onBack?: () => void): void {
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
