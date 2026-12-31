// How one page comes after another: the new one slides in over the old, and the way back lets it slide out again, as the
// iPhone app's swipe does (./swipeBack). A browser that cannot do it, and who wants less motion, gets the page at once.
import { flushSync } from 'react-dom'
import { motionDuration } from './reducedMotion'
import { isSwiping } from './swipeBack'

let running: ViewTransition | null = null
let held = false

/** `show` changes the page. ⚠️ While pages slide, no touch arrives: see `holdSlides`. */
export function slide(way: 'on' | 'back', show: () => void): void {
  // the finger moved the page already
  if (held || isSwiping() || document.hidden || !motionDuration(1) || !('startViewTransition' in document)) return show()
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

/** While an alarm asks, every page stands there at once: also the one that is sliding, and one that something begun before
 *  the alarm opens now. */
export function holdSlides(hold: boolean): void {
  held = hold
  if (hold) running?.skipTransition()
}
