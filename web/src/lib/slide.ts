// How one page comes after another: the new one slides in over the old, and the way back lets it slide out again, as the
// iPhone app's swipe does (./swipeBack). A browser that cannot do it, and who wants less motion, gets the page at once.
import { flushSync } from 'react-dom'
import { alarmAsks } from './alarmFirst'
import { motionDuration } from './reducedMotion'
import { isSwiping } from './swipeBack'

let running: ViewTransition | null = null

/** `show` changes the page. ⚠️ While pages slide, no touch arrives: never while an alarm asks. */
export function slide(way: 'on' | 'back', show: () => void): void {
  // the finger moved the page already
  if (alarmAsks() || isSwiping() || document.hidden || !motionDuration(1) || !('startViewTransition' in document)) return show()
  document.documentElement.dataset.slide = way
  const mine = running = document.startViewTransition(() => flushSync(show))
  // a slide that was cut short is no fault: the page stands there
  mine.ready.catch(() => undefined)
  void mine.finished.catch(() => undefined).then(() => {
    if (running !== mine) return
    running = null
    delete document.documentElement.dataset.slide
  })
}

/** The page stands there at once. */
export const endSlide = () => running?.skipTransition()
