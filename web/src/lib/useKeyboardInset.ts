import { type CSSProperties, type RefObject, useEffect, useRef, useState } from 'react'

const isTypingTarget = (el: Element | null) => el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement
/** The page's height with the keyboard away: iOS shrinks `innerHeight` while it is up, the root never. */
const fullViewHeight = () => Math.max(window.innerHeight, document.documentElement.clientHeight)

/** Stands a sheet on the keyboard; undefined without one. */
export function keyboardLift(inset: number): CSSProperties | undefined {
  return inset > 0 ? ({ marginBottom: `var(--keys, ${inset}px)`, '--kb-inset': `${inset}px` } as CSSProperties) : undefined
}

/** The keys take the lower half of `box`: the field somebody writes in stays in sight, with its label. */
export function useFieldInSight(box: RefObject<HTMLElement | null>, inset: number) {
  useEffect(() => {
    const field = document.activeElement
    if (inset > 0 && field && box.current?.contains(field)) (field.closest('label') ?? field).scrollIntoView({ block: 'nearest' })
  }, [box, inset])
}

/** Height (px) the on-screen keyboard currently occupies, via the VisualViewport API. 0 when no keyboard is
 * shown. Lets a bottom sheet lift its content above the iOS/Android keyboard instead of hiding behind it. ⚠️
 * It measures the KEYBOARD only — `full height - visualViewport.height` — and deliberately NOT
 * `visualViewport.offsetTop`. offsetTop is how far the visual viewport has been scrolled inside the layout
 * viewport, and iOS moves it continuously while it scrolls a focused field into view. */
/** px below which a viewport change is not a keyboard appearing or disappearing */
const MIN_STEP = 40

interface VirtualKeyboardLike extends EventTarget {
  overlaysContent: boolean
  boundingRect: DOMRectReadOnly
}

function virtualKeyboard(): VirtualKeyboardLike | undefined {
  return (navigator as Navigator & { virtualKeyboard?: VirtualKeyboardLike }).virtualKeyboard
}

/** The keyboard height RIGHT NOW — one reading, no subscription. VirtualKeyboard API first (the only truthful
 * source under `overlays-content`), visual viewport otherwise. ⚠️ The visual-viewport branch is a PROXY, not a
 * measurement — `full height - vv.height` is «something is covering or scaling the viewport», and on iOS (the
 * only platform that takes this branch) two things that are not a keyboard read exactly like one: */
export function keyboardInsetNow(): number {
  const vk = virtualKeyboard()
  if (vk) return Math.max(0, Math.round(vk.boundingRect?.height ?? 0))
  const vv = window.visualViewport
  if (!vv || !isTypingTarget(document.activeElement)) return 0
  return Math.max(0, Math.round(fullViewHeight() - vv.height * (vv.scale || 1)))
}

/** `enabled` lets a surface that stays MOUNTED while closed (the shared Sheet/Overlay, whose
 *  `open` is parent state) listen only while it is actually on screen; while disabled it reads 0. */
export function useKeyboardInset(enabled = true): number {
  const [inset, setInset] = useState(0)
  // the last value we COMMITTED, read inside the listener without re-subscribing it
  const committed = useRef(0)
  useEffect(() => {
    const vv = window.visualViewport
    const vk = virtualKeyboard()
    if (!enabled || (!vv && !vk)) return
    // idempotent, and only states what index.html's `interactive-widget=overlays-content`
    // already asked for — but the API only reports geometry once this flag is set from script
    if (vk) vk.overlaysContent = true
    let frame = 0
    const measure = () => {
      frame = 0
      // from the foot of the page to the top of the keys: iOS moves the page up under them, so it is less
      if (vv && !vk) {
        const page = document.documentElement.style
        page.setProperty('--keys', `${Math.max(0, Math.round(fullViewHeight() - vv.offsetTop - vv.height))}px`)
        // …and how far it moved: a dialog that hangs from the top goes along (parts.css · `.is-kb`)
        page.setProperty('--vv-pan', `${Math.max(0, Math.round(vv.offsetTop))}px`)
      }
      const kb = keyboardInsetNow()
      // treat anything below the step as «no change» — EXCEPT the way back to 0: iOS can close the keyboard in
      // stages (or land a hair off), and a swallowed final step left a dialog permanently squeezed to the top
      // half of the screen
      if (kb !== 0 && Math.abs(kb - committed.current) < MIN_STEP) return
      if (kb === committed.current) return
      committed.current = kb
      setInset(kb)
    }
    const update = () => { if (!frame) frame = requestAnimationFrame(measure) }
    // iOS does not always fire a visualViewport event for a dismissal (scroll-to-dismiss, the
    // accessory hide key inside a focus trap) — re-measure a beat after focus leaves any field,
    // once mid-animation and once after it has settled
    let late: ReturnType<typeof setTimeout>[] = []
    const onFocusOut = () => {
      late.forEach(clearTimeout)
      late = [setTimeout(update, 250), setTimeout(update, 700)]
    }
    vv?.addEventListener('resize', update)
    vv?.addEventListener('scroll', update)
    vk?.addEventListener('geometrychange', update)
    window.addEventListener('focusout', onFocusOut)
    // …and the mirror image: a field taking focus while the keyboard is ALREADY up (a sheet
    // opened out of another one, a field focused on mount) resizes no viewport, so the reading
    // that now passes the focus test above has to be asked for.
    window.addEventListener('focusin', update)
    update()
    return () => {
      if (frame) cancelAnimationFrame(frame)
      late.forEach(clearTimeout)
      vv?.removeEventListener('resize', update)
      vv?.removeEventListener('scroll', update)
      vk?.removeEventListener('geometrychange', update)
      window.removeEventListener('focusout', onFocusOut)
      window.removeEventListener('focusin', update)
      for (const name of ['--keys', '--vv-pan']) document.documentElement.style.removeProperty(name)
      // a sheet that closes with the keyboard up must not reopen lifted by a stale value
      committed.current = 0
      setInset(0)
    }
  }, [enabled])
  return inset
}
