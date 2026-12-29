/* **Mobile modal scrolling**: `useMobileScrollLock` prevents background touch scrolling and edge chaining
   while `Sheet` / `Overlay` is open, without making portalled pickers inert. ⚠️ ONE decision per TOUCH, read
   off its whole travel since touchstart. So now: */

import { useEffect } from 'react'

/** Travel (px, either axis) after which a touch's axis is locked. Below it the touch is judged
 *  on both axes at once — the first touchmove is the one iOS keys its native pan on. */
export const AXIS_SLOP_PX = 6

/** What the lock reads off one element on the way up from where the touch started. */
export interface ScrollBox {
  overflowX: string
  overflowY: string
  /** scrollTop */
  top: number
  /** scrollWidth − clientWidth */
  maxX: number
  /** scrollHeight − clientHeight */
  maxY: number
}

export type TouchAxis = 'x' | 'y' | 'both'

/** The axis a touch moves along, from its total travel since touchstart (`dx`/`dy` = start minus
 *  now, i.e. positive scrolls content right/down). `null` while it has not moved. */
export function touchAxis(dx: number, dy: number): TouchAxis | null {
  const ax = Math.abs(dx), ay = Math.abs(dy)
  if (ax === 0 && ay === 0) return null
  return ax > ay ? 'x' : ay > ax ? 'y' : 'both'
}

/** May this touch pan natively? Pure — the hook below feeds it the DOM. */
export function touchMayScroll({ axis, dy, ignored, inModal, chain, anyWay = false }: {
  axis: TouchAxis
  /** total vertical travel since touchstart, start minus now */
  dy: number
  /** the touch started inside `[data-swipe-ignore]` */
  ignored: boolean
  /** the touch started inside the dialog or one of its portalled pickers */
  inModal: boolean
  /** the start target and its ancestors up to <body>, innermost first */
  chain: readonly ScrollBox[]
  /** vertically, room in EITHER direction will do — the dialog lock (the head of this file); without it the
   * vertical direction is judged */
  anyWay?: boolean
}): boolean {
  if (ignored) return true
  if (!inModal) return false
  const scrolls = (overflow: string) => /(auto|scroll)/.test(overflow)
  const x = () => chain.some((b) => scrolls(b.overflowX) && b.maxX > 0)
  // no vertical travel yet: room EITHER way will do — the direction is judged on the next move, and cancelling
  // this one would kill the pan
  const y = () => chain.some((b) => scrolls(b.overflowY) && b.maxY > 0
    && (anyWay || dy === 0 ? b.top > 0 || b.top < b.maxY : (dy < 0 && b.top > 0) || (dy > 0 && b.top < b.maxY)))
  return axis === 'x' ? x() : axis === 'y' ? y() : x() || y()
}

/** The pickers portal beside the dialog, so they share its scrolling allowance – and so does a ConfirmCard
 * (`alertdialog`) asked from inside the sheet: its body scrolls, and without it here a swipe in it read as the
 * background and was cancelled. */
const MODAL = '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]'
/** A touch that starts here owns its gesture and is never cancelled: a surface that says so, and
 *  a slider (the app's own, and a native range should one ever come back). */
const OWN_GESTURE = '[data-swipe-ignore], [role="slider"], input[type="range"]'

/** The start target and its ancestors up to <body> (or up to and including `until`), innermost
 *  first, as the lock reads them. */
function scrollChain(from: Element, until?: Element): ScrollBox[] {
  const chain: ScrollBox[] = []
  let node: Element | null = from
  while (node && node !== document.body) {
    const css = getComputedStyle(node)
    chain.push({
      overflowX: css.overflowX, overflowY: css.overflowY, top: node.scrollTop,
      maxX: node.scrollWidth - node.clientWidth, maxY: node.scrollHeight - node.clientHeight,
    })
    if (node === until) break
    node = node.parentElement
  }
  return chain
}

/** ONE touch, judged over its whole travel (the head of this file): `start` on touchstart with what the touch
 * started in, then `blocks` on every touchmove says whether that move must be cancelled. */
function touchGate({ anyWay = false }: { anyWay?: boolean } = {}) {
  let x0 = 0, y0 = 0, lastY = 0, target: Element | null = null, ignored = false, inModal = false
  let locked: 'x' | 'y' | null = null
  return {
    start(e: TouchEvent, where: { ignored: boolean; inModal: boolean }) {
      x0 = e.touches[0]?.clientX ?? 0
      y0 = lastY = e.touches[0]?.clientY ?? 0
      target = e.target instanceof Element ? e.target : null
      ignored = where.ignored
      inModal = where.inModal
      locked = null
    },
    blocks(e: TouchEvent): boolean {
      const touch = e.touches[0]
      if (!touch || e.touches.length !== 1 || ignored) return false
      const dx = x0 - touch.clientX, dy = y0 - touch.clientY
      const step = lastY - touch.clientY
      lastY = touch.clientY
      const axis = touchAxis(dx, dy)
      if (!locked && !axis) return false
      // a tie at the slop stays undecided — it locks on the first move that has a dominant axis
      if (!locked && axis !== 'both' && axis && Math.max(Math.abs(dx), Math.abs(dy)) >= AXIS_SLOP_PX) locked = axis
      // the AXIS comes from the whole travel; once it is locked, the vertical DIRECTION is this
      // move's own (a list that hit its end on the way up must still scroll back down in the
      // same touch), falling back to the total when the move has no vertical part
      const along = locked === 'y' && step !== 0 ? step : dy
      const chain = inModal && target ? scrollChain(target) : []
      return !touchMayScroll({ axis: locked ?? 'both', dy: along, ignored, inModal, chain, anyWay })
    },
  }
}

/** Trap touch scrolling in the open sheet and its portalled pickers, without making them inert:
 *  the backdrop never scrolls, a scroller in the sheet always may (the head of this file). */
export function useMobileScrollLock(open: boolean) {
  useEffect(() => {
    if (!open) return
    const gate = touchGate({ anyWay: true })
    const start = (e: TouchEvent) => {
      const target = e.target instanceof Element ? e.target : null
      gate.start(e, { ignored: !!target?.closest(OWN_GESTURE), inModal: !!target?.closest(MODAL) })
    }
    const move = (e: TouchEvent) => { if (gate.blocks(e) && e.cancelable) e.preventDefault() }
    document.addEventListener('touchstart', start, { passive: true })
    document.addEventListener('touchmove', move, { passive: false })
    return () => {
      document.removeEventListener('touchstart', start)
      document.removeEventListener('touchmove', move)
    }
  }, [open])
}
