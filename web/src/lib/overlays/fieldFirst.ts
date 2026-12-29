/* «the (x) of the card is an enticing place to close the keyboard»). `Sheet` and `Overlay` carry it, so every
   modal sheet answers the same way; the sibling rule for a dropdown over a sheet is `popoverGuard`. */

import { useEffect, useRef, type FocusEvent as ReactFocusEvent, type MouseEvent as ReactMouseEvent } from 'react'
import { words } from '../../config/copy'

/** Input types that never raise the on-screen keyboard. */
const NO_KEYBOARD = new Set(['checkbox', 'radio', 'button', 'submit', 'reset', 'range', 'color', 'file', 'image', 'hidden'])

/** The frame's head ✕: its first button named «Schliessen» (see the ⚠️ on useFieldFirst). */
function headClose(frame: HTMLElement): Element | null {
  const name = words().close
  return Array.from(frame.querySelectorAll('button')).find((b) => b.getAttribute('aria-label') === name) ?? null
}

/** Does focusing `el` raise the on-screen keyboard? */
export function isTextField(el: Element | null): el is HTMLElement {
  if (el instanceof HTMLTextAreaElement) return !el.readOnly && !el.disabled
  if (el instanceof HTMLInputElement) return !NO_KEYBOARD.has(el.type) && !el.readOnly && !el.disabled
  return el instanceof HTMLElement && el.isContentEditable === true
}

/** Wires one sheet frame: spread `onFocusCapture` and `onClickCapture` on the popup, and ask `keyboardFirst`
 * before an `outside-press` closes it (true = the press only blurred the field, cancel the close). ⚠️ The
 * field is read at the press's `pointerdown`, not at its `click`: ⚠️ The sheet's ✕ is found by what it IS, not
 * by its class: the FIRST button in the frame named «Schliessen». */
export function useFieldFirst(open: boolean) {
  /** the popup frame, learnt from focus entering it */
  const frame = useRef<HTMLElement | null>(null)
  /** the field that held focus when the current press began, or null */
  const field = useRef<HTMLElement | null>(null)
  useEffect(() => {
    if (!open) return
    const onDown = (e: PointerEvent) => {
      const a = document.activeElement
      field.current = e.pointerType !== 'mouse' && isTextField(a) && !!frame.current?.contains(a) ? a : null
    }
    // a keyboard-activated ✕ (Enter, Space) is not the press that was recorded
    const onKey = () => { field.current = null }
    document.addEventListener('pointerdown', onDown, true)
    document.addEventListener('keydown', onKey, true)
    return () => {
      document.removeEventListener('pointerdown', onDown, true)
      document.removeEventListener('keydown', onKey, true)
      field.current = null
    }
  }, [open])

  /** Spend the recorded field: blur it if it still has focus. true = this press was the keyboard's. */
  const spend = () => {
    const f = field.current
    field.current = null
    if (!f) return false
    if (document.activeElement === f) f.blur()
    return true
  }

  return {
    keyboardFirst: (reason: string | undefined) => reason === 'outside-press' && spend(),
    onFocusCapture: (e: ReactFocusEvent<HTMLElement>) => { frame.current = e.currentTarget },
    onClickCapture: (e: ReactMouseEvent<HTMLElement>) => {
      const x = e.target instanceof Element ? e.target.closest('button') : null
      if (!x || x !== headClose(e.currentTarget)) return
      if (spend()) { e.preventDefault(); e.stopPropagation() }
    },
  }
}
